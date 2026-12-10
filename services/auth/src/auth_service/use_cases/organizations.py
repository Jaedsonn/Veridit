"""Casos de uso de organizações e membros (#104, RF23)

Toda mudança de membros segue a mesma ordem, numa transação só:

1. conta pessoal do próprio ator → `409 personal_organization`;
2. `lock_organization` (`FOR UPDATE`); organização inexistente ou ator fora dela → `404`;
3. permissão do ator, lida dos vínculos travados → `403`;
4. alvo → `404`; regra → `409`;
5. escrita (e revogação das sessões, na remoção) → **um** COMMIT.

A auditoria sai depois do COMMIT ou, na recusa, depois do ROLLBACK: nenhum lock fica preso
durante I/O. Ela nunca leva e-mail, CNPJ nem nome, só ids e papéis.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from pydantic import JsonValue

from auth_service.domain.entities import RequestContext
from auth_service.domain.errors import (
    AlreadyMemberError,
    CnpjAlreadyRegisteredError,
    DomainError,
    ForbiddenError,
    LastAdminError,
    MemberNotFoundError,
    OrganizationNotFoundError,
    PersonalOrganizationError,
    TransientConflictError,
    UserNotFoundError,
)
from auth_service.domain.organization import (
    MembershipEntity,
    MemberView,
    OrganizationEntity,
    ensure_admin_remains,
)
from auth_service.models import RevokeReason, UserStatus
from auth_service.ports import (
    Clock,
    OrganizationRepository,
    RefreshTokenRepository,
    UserRepository,
)
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.logging import get_logger
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR, Permission, Role, has_permission

log = get_logger(__name__)

ORGANIZATION_CREATED: Final = "auth.organization.created"
ACCESS_DENIED: Final = "auth.organization.access_denied"
MEMBER_ADDED: Final = "auth.membership.added"
ROLE_CHANGED: Final = "auth.membership.role_changed"
MEMBER_REMOVED: Final = "auth.membership.removed"
# Recusas que entram na trilha com a action da própria tentativa
_AUDITED_REFUSALS: Final = (ForbiddenError, LastAdminError, UserNotFoundError, AlreadyMemberError)


async def retry_once[T](unit: Callable[[], Awaitable[T]]) -> T:
    """Repete a unidade inteira (a partir do lock) uma vez; o segundo deadlock sobe como `503`"""
    try:
        return await unit()
    except TransientConflictError as exc:
        log.warning("transaction_retried", db_errno=exc.db_errno)
        return await unit()


def _ensure_not_own_personal(organization_id: int, actor_id: int) -> None:
    # Só o próprio: o tenant pessoal de outra pessoa responde 404, como o inexistente
    if organization_id == actor_id and organization_id < ORG_TENANT_ID_FLOOR:
        raise PersonalOrganizationError()


def _find(members: list[MembershipEntity], user_id: int) -> MembershipEntity | None:
    return next((m for m in members if m.user_id == user_id), None)


def _ensure_can_manage(actor: MembershipEntity) -> None:
    if not has_permission(actor.role, Permission.MEMBERS_MANAGE):
        raise ForbiddenError()


@dataclass(frozen=True, slots=True)
class CreateOrganizationCommand:
    actor_id: int
    cnpj: str
    legal_name: str
    trade_name: str | None


@dataclass(frozen=True, slots=True)
class AddMemberCommand:
    actor_id: int
    organization_id: int
    email: str
    role: Role


@dataclass(frozen=True, slots=True)
class ChangeMemberRoleCommand:
    actor_id: int
    organization_id: int
    user_id: int
    role: Role


@dataclass(frozen=True, slots=True)
class RemoveMemberCommand:
    actor_id: int
    organization_id: int
    user_id: int


@dataclass(frozen=True, slots=True)
class MemberList:
    members: list[MemberView]
    # D-U10: só quem gerencia membros vê os e-mails
    show_email: bool


class _AuditedUseCase:
    def __init__(self, orgs: OrganizationRepository, audit: AuditLogger, clock: Clock) -> None:
        self._orgs = orgs
        self._audit = audit
        self._clock = clock

    async def _record(
        self,
        action: str,
        outcome: AuditOutcome,
        *,
        actor_id: int,
        organization_id: int | None,
        metadata: dict[str, JsonValue],
        now: datetime,
        ctx: RequestContext,
        in_tenant: bool = True,
    ) -> None:
        # O tenant do evento é a organização, não o tenant ativo do ator (que pode ser o pessoal).
        # Sem organização (criação recusada) ou de quem não é membro (`in_tenant=False`), o id vem
        # da URL ou do corpo e qualquer um poderia gravar na trilha alheia: herda o tenant do ator
        tenant: dict[str, Any] = {}
        if in_tenant and organization_id is not None:
            tenant["tenant_id"] = organization_id
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action=action,
                outcome=outcome,
                actor_id=actor_id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="organization",
                resource_id=None if organization_id is None else str(organization_id),
                metadata=metadata,
                **tenant,
            )
        )


class CreateOrganization(_AuditedUseCase):
    """O criador vira `admin`; o CNPJ é declarado (D-U9) e único"""

    async def execute(
        self, cmd: CreateOrganizationCommand, ctx: RequestContext
    ) -> OrganizationEntity:
        now = self._clock.now()

        async def unit() -> OrganizationEntity:
            organization = await self._orgs.create_organization(
                cnpj=cmd.cnpj,
                legal_name=cmd.legal_name,
                trade_name=cmd.trade_name,
                created_by_user_id=cmd.actor_id,
                now=now,
            )
            await self._orgs.commit()
            return organization

        try:
            organization = await retry_once(unit)
        except CnpjAlreadyRegisteredError:
            await self._record(
                ORGANIZATION_CREATED,
                AuditOutcome.FAILURE,
                actor_id=cmd.actor_id,
                organization_id=None,
                metadata={"reason": "cnpj_taken"},
                now=now,
                ctx=ctx,
            )
            raise
        await self._record(
            ORGANIZATION_CREATED,
            AuditOutcome.SUCCESS,
            actor_id=cmd.actor_id,
            organization_id=organization.id,
            metadata={},
            now=now,
            ctx=ctx,
        )
        return organization


class ListMyOrganizations:
    """Só organizações (PJ); a conta pessoal não entra na lista"""

    def __init__(self, orgs: OrganizationRepository) -> None:
        self._orgs = orgs

    async def execute(self, user_id: int) -> list[tuple[OrganizationEntity, Role]]:
        return await self._orgs.list_for_user(user_id)


class ListMembers:
    def __init__(self, orgs: OrganizationRepository) -> None:
        self._orgs = orgs

    async def execute(self, *, actor_id: int, organization_id: int) -> MemberList:
        _ensure_not_own_personal(organization_id, actor_id)
        members = await self._orgs.members_with_users(organization_id)
        # Organização inexistente devolve lista vazia: mesma resposta de quem não é membro
        actor = next((m for m in members if m.user_id == actor_id), None)
        if actor is None:
            raise OrganizationNotFoundError()
        return MemberList(
            members=members, show_email=has_permission(actor.role, Permission.MEMBERS_MANAGE)
        )


class _MembershipMutation(_AuditedUseCase):
    async def _lock_as_member(
        self, organization_id: int, actor_id: int
    ) -> tuple[list[MembershipEntity], MembershipEntity]:
        """Vínculos travados e o do ator; o papel dele vem daqui, não de uma leitura anterior"""
        _ensure_not_own_personal(organization_id, actor_id)
        members = await self._orgs.lock_organization(organization_id)
        actor = None if members is None else _find(members, actor_id)
        if members is None or actor is None:
            raise OrganizationNotFoundError()
        return members, actor

    async def _run[T](
        self,
        unit: Callable[[], Awaitable[T]],
        *,
        action: str,
        actor_id: int,
        organization_id: int,
        refusal_metadata: dict[str, JsonValue],
        now: datetime,
        ctx: RequestContext,
    ) -> T:
        try:
            return await retry_once(unit)
        except DomainError as exc:
            # Solta os locks antes de auditar
            await self._orgs.rollback()
            metadata: dict[str, JsonValue]
            in_tenant = True
            if isinstance(exc, OrganizationNotFoundError):
                action, metadata = ACCESS_DENIED, {"reason": "not_member"}
                in_tenant = False
            elif isinstance(exc, _AUDITED_REFUSALS):
                metadata = {"reason": exc.code, **refusal_metadata}
            else:
                raise
            await self._record(
                action,
                AuditOutcome.FAILURE,
                actor_id=actor_id,
                organization_id=organization_id,
                metadata=metadata,
                now=now,
                ctx=ctx,
                in_tenant=in_tenant,
            )
            raise


class AddMember(_MembershipMutation):
    """Adiciona quem já tem conta ativa; convite por e-mail está fora do escopo"""

    def __init__(
        self,
        orgs: OrganizationRepository,
        users: UserRepository,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        super().__init__(orgs, audit, clock)
        self._users = users

    async def execute(self, cmd: AddMemberCommand, ctx: RequestContext) -> MemberView:
        now = self._clock.now()
        # Preenchido quando o alvo é conhecido, para a recusa `already_member`
        target: dict[str, JsonValue] = {}

        async def unit() -> MemberView:
            members, actor = await self._lock_as_member(cmd.organization_id, cmd.actor_id)
            _ensure_can_manage(actor)
            user = await self._users.get_by_email(cmd.email)
            # Pendente e bloqueada respondem como inexistente
            if user is None or user.status is not UserStatus.ACTIVE:
                raise UserNotFoundError()
            target["member_user_id"] = user.id
            if _find(members, user.id) is not None:
                raise AlreadyMemberError()
            await self._orgs.add_member(
                organization_id=cmd.organization_id,
                user_id=user.id,
                role=cmd.role,
                added_by_user_id=cmd.actor_id,
                now=now,
                commit=False,
            )
            await self._orgs.commit()
            return MemberView(
                user_id=user.id, name=user.name, email=user.email, role=cmd.role, added_at=now
            )

        member = await self._run(
            unit,
            action=MEMBER_ADDED,
            actor_id=cmd.actor_id,
            organization_id=cmd.organization_id,
            refusal_metadata=target,
            now=now,
            ctx=ctx,
        )
        await self._record(
            MEMBER_ADDED,
            AuditOutcome.SUCCESS,
            actor_id=cmd.actor_id,
            organization_id=cmd.organization_id,
            metadata={"member_user_id": member.user_id, "role": member.role.value},
            now=now,
            ctx=ctx,
        )
        return member


class ChangeMemberRole(_MembershipMutation):
    """Não revoga sessões: o refresh relê o papel do vínculo. Mesmo papel não escreve"""

    async def execute(self, cmd: ChangeMemberRoleCommand, ctx: RequestContext) -> MemberView:
        now = self._clock.now()

        async def unit() -> tuple[MemberView, Role]:
            members, actor = await self._lock_as_member(cmd.organization_id, cmd.actor_id)
            _ensure_can_manage(actor)
            target = _find(members, cmd.user_id)
            if target is None:
                raise MemberNotFoundError()
            changed = target.role is not cmd.role
            if changed:
                if target.role is Role.ADMIN:
                    ensure_admin_remains(members, demoting=cmd.user_id)
                await self._orgs.update_role(
                    cmd.organization_id, cmd.user_id, role=cmd.role, now=now
                )
            views = await self._orgs.members_with_users(cmd.organization_id)
            view = next(v for v in views if v.user_id == cmd.user_id)
            if changed:
                await self._orgs.commit()
            else:
                await self._orgs.rollback()
            return view, target.role

        member, previous = await self._run(
            unit,
            action=ROLE_CHANGED,
            actor_id=cmd.actor_id,
            organization_id=cmd.organization_id,
            refusal_metadata={"member_user_id": cmd.user_id},
            now=now,
            ctx=ctx,
        )
        if previous is not cmd.role:
            await self._record(
                ROLE_CHANGED,
                AuditOutcome.SUCCESS,
                actor_id=cmd.actor_id,
                organization_id=cmd.organization_id,
                metadata={
                    "member_user_id": cmd.user_id,
                    "from_role": previous.value,
                    "to_role": cmd.role.value,
                },
                now=now,
                ctx=ctx,
            )
        return member


class _Removal(_MembershipMutation):
    """Remover e sair são a mesma escrita; muda só quem pode pedir"""

    def __init__(
        self,
        orgs: OrganizationRepository,
        refresh_tokens: RefreshTokenRepository,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        super().__init__(orgs, audit, clock)
        self._refresh_tokens = refresh_tokens

    async def _remove(
        self, cmd: RemoveMemberCommand, ctx: RequestContext, *, requires_manage: bool
    ) -> None:
        now = self._clock.now()

        async def unit() -> int:
            members, actor = await self._lock_as_member(cmd.organization_id, cmd.actor_id)
            if requires_manage:
                _ensure_can_manage(actor)
            if _find(members, cmd.user_id) is None:
                raise MemberNotFoundError()
            ensure_admin_remains(members, removing=cmd.user_id)
            await self._orgs.remove_member(cmd.organization_id, cmd.user_id)
            # Mesma transação: o vínculo não some deixando a sessão do tenant viva
            revoked = await self._refresh_tokens.revoke_for_tenant_member(
                user_id=cmd.user_id,
                tenant_id=cmd.organization_id,
                reason=RevokeReason.MEMBERSHIP_REMOVED,
                revoked_at=now,
            )
            await self._orgs.commit()
            return revoked

        revoked = await self._run(
            unit,
            action=MEMBER_REMOVED,
            actor_id=cmd.actor_id,
            organization_id=cmd.organization_id,
            refusal_metadata={"member_user_id": cmd.user_id},
            now=now,
            ctx=ctx,
        )
        await self._record(
            MEMBER_REMOVED,
            AuditOutcome.SUCCESS,
            actor_id=cmd.actor_id,
            organization_id=cmd.organization_id,
            metadata={
                "member_user_id": cmd.user_id,
                "by": "self" if cmd.user_id == cmd.actor_id else "admin",
                "sessions_revoked": revoked,
            },
            now=now,
            ctx=ctx,
        )


class RemoveMember(_Removal):
    """Exige `members:manage`, também quando o admin remove a si mesmo"""

    async def execute(self, cmd: RemoveMemberCommand, ctx: RequestContext) -> None:
        await self._remove(cmd, ctx, requires_manage=True)


class LeaveOrganization(_Removal):
    """Qualquer membro sai; o último admin não"""

    async def execute(self, *, actor_id: int, organization_id: int, ctx: RequestContext) -> None:
        cmd = RemoveMemberCommand(
            actor_id=actor_id, organization_id=organization_id, user_id=actor_id
        )
        await self._remove(cmd, ctx, requires_manage=False)
