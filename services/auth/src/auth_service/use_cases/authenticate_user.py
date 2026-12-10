"""Casos de uso [S1-09]: Login, rotação de refresh token com detecção de reuso e logout (RF03)

A sessão pertence a um tenant (#103, #105): o `SessionIssuer` (`use_cases/mfa.py`) a abre na conta
pessoal, o `SwitchContext` troca o tenant gravado no refresh token vivo e o `RefreshSession` o
preserva, relendo o papel do vínculo. O access token leva `tid` e `trole`.

Refresh e troca de contexto travam na ordem **organização → vínculo → refresh_tokens**, a mesma
das mutações de membros (`use_cases/organizations.py`): o lock é compartilhado (`FOR SHARE`), então
dois refreshes não se bloqueiam, e uma remoção concorrente vem inteira antes ou depois.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import JsonValue

from auth_service.domain.entities import (
    AccessTokenResult,
    AuthenticatedResult,
    LoginResult,
    RefreshTokenEntity,
    RequestContext,
    TokenPairResult,
)
from auth_service.domain.errors import (
    AccountBlockedError,
    EmailNotVerifiedError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    NotAMemberError,
    RefreshTokenReuseDetectedError,
    TransientConflictError,
)
from auth_service.models import RevokeReason, UserStatus
from auth_service.ports import (
    Clock,
    OrganizationRepository,
    PasswordHasher,
    RefreshTokenRepository,
    TokenIssuer,
    UserRepository,
)
from auth_service.use_cases.mfa import MfaGate, SessionIssuer
from auth_service.use_cases.organizations import retry_once
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.tenancy import TenantContext, personal_context


def _parse_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class LoginCommand:
    email: str
    password: str


@dataclass(frozen=True, slots=True)
class RefreshCommand:
    refresh_token: str


@dataclass(frozen=True, slots=True)
class LogoutCommand:
    refresh_token: str


@dataclass(frozen=True, slots=True)
class SwitchContextCommand:
    user_id: int
    # `sid` do access token = `family_id` do refresh token
    session_id: str | None
    # Tenant do access token atual: só vai para a auditoria
    from_tenant_id: int
    organization_id: int
    # Prova de que quem pede tem a sessão inteira, e não só o access token (#105, R1)
    refresh_token: str = field(repr=False)


async def _locked_context(
    orgs: OrganizationRepository, user_id: int, tenant_id: int
) -> TenantContext | None:
    """Contexto da pessoa no tenant, com o vínculo travado até o fim da transação

    `None` se ela não é membro. Na conta pessoal o dono é `admin` sem linha de vínculo (§5.14).
    """
    if tenant_id == user_id:
        return personal_context(user_id)
    role = await orgs.lock_membership_shared(tenant_id, user_id)
    return None if role is None else TenantContext(tenant_id=tenant_id, role=role)


class AuthenticateUser:
    """Autentica credenciais e verifica o status da conta (#9); o MFA decide o resto (#18)

    Senha certa de quem precisa de MFA devolve o desafio (`MfaRequiredResult` ou
    `MfaSetupRequiredResult`) sem sessão; os demais recebem o par de tokens na hora.
    """

    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasher,
        mfa_gate: MfaGate,
        sessions: SessionIssuer,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        self._users = users
        self._hasher = hasher
        self._mfa_gate = mfa_gate
        self._sessions = sessions
        self._audit = audit
        self._clock = clock

    async def execute(self, cmd: LoginCommand, ctx: RequestContext) -> LoginResult:
        normalized_email = cmd.email.strip().lower()
        now = self._clock.now()

        user = await self._users.get_by_email(normalized_email)
        if user is None:
            # Sempre executa Argon2id verify para evitar ataque de tempo (enumeração de e-mail)
            self._hasher.verify_dummy(cmd.password)
            await self._audit.record(
                AuditEvent(
                    occurred_at=now,
                    service="auth",
                    action="auth.session.login_failed",
                    outcome=AuditOutcome.FAILURE,
                    actor_id=None,
                    actor_ip=ctx.actor_ip_address,
                    request_id=ctx.request_uuid,
                    resource_type="session",
                    metadata={"reason": "user_not_found"},
                )
            )
            raise InvalidCredentialsError()

        if not self._hasher.verify(cmd.password, user.password_hash):
            await self._audit.record(
                AuditEvent(
                    occurred_at=now,
                    service="auth",
                    action="auth.session.login_failed",
                    outcome=AuditOutcome.FAILURE,
                    actor_id=user.id,
                    actor_ip=ctx.actor_ip_address,
                    request_id=ctx.request_uuid,
                    resource_type="user",
                    resource_id=str(user.id),
                    metadata={"reason": "invalid_password"},
                )
            )
            raise InvalidCredentialsError()

        if user.status == UserStatus.PENDING_VERIFICATION:
            await self._audit.record(
                AuditEvent(
                    occurred_at=now,
                    service="auth",
                    action="auth.session.login_failed",
                    outcome=AuditOutcome.FAILURE,
                    actor_id=user.id,
                    actor_ip=ctx.actor_ip_address,
                    request_id=ctx.request_uuid,
                    resource_type="user",
                    resource_id=str(user.id),
                    metadata={"reason": "email_not_verified"},
                )
            )
            raise EmailNotVerifiedError()

        if user.status == UserStatus.BLOCKED:
            await self._audit.record(
                AuditEvent(
                    occurred_at=now,
                    service="auth",
                    action="auth.session.login_failed",
                    outcome=AuditOutcome.FAILURE,
                    actor_id=user.id,
                    actor_ip=ctx.actor_ip_address,
                    request_id=ctx.request_uuid,
                    resource_type="user",
                    resource_id=str(user.id),
                    metadata={"reason": "account_blocked"},
                )
            )
            raise AccountBlockedError()

        challenge = await self._mfa_gate.challenge_for(user, ctx, now=now)
        if challenge is not None:
            return challenge

        tokens = await self._sessions.issue(user, ctx, now=now)
        return AuthenticatedResult(tokens=tokens, user=user)


class RefreshSession:
    """Rotaciona refresh tokens atomicamente e revoga todas as sessões em caso de reuso (#9)

    O sucessor fica no tenant da sessão, com o papel lido do vínculo travado (#105). Quem foi
    removido da organização recebe `401`: o token já está revogado (`membership_removed`).
    """

    def __init__(
        self,
        users: UserRepository,
        refresh_tokens: RefreshTokenRepository,
        tokens: TokenIssuer,
        audit: AuditLogger,
        clock: Clock,
        orgs: OrganizationRepository,
    ) -> None:
        self._users = users
        self._refresh_tokens = refresh_tokens
        self._orgs = orgs
        self._tokens = tokens
        self._audit = audit
        self._clock = clock

    async def _handle_reuse_detected(self, stored: RefreshTokenEntity, ctx: RequestContext) -> None:
        revoked_count = await self._refresh_tokens.revoke_all_for_user(
            stored.user_id,
            reason=RevokeReason.REUSE_DETECTED,
            revoked_at=self._clock.now(),
        )
        await self._audit.record(
            AuditEvent(
                occurred_at=self._clock.now(),
                service="auth",
                action="auth.session.refresh_reuse_detected",
                outcome=AuditOutcome.FAILURE,
                actor_id=stored.user_id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="session",
                resource_id=str(stored.family_id),
                metadata={
                    "family_id": str(stored.family_id),
                    "revoked_sessions": revoked_count,
                },
            )
        )
        raise RefreshTokenReuseDetectedError()

    async def execute(self, cmd: RefreshCommand, ctx: RequestContext) -> TokenPairResult:
        now = self._clock.now()
        raw_token = cmd.refresh_token.strip()
        if not raw_token:
            raise InvalidRefreshTokenError()
        token_hash = self._tokens.hash_refresh_token(raw_token)

        # A segunda volta só acontece se a rotação não escreveu: ela relê a linha numa transação
        # nova e decide pelo estado atual (outro refresh, logout, remoção ou troca de contexto)
        for _ in range(2):
            pair = await retry_once(lambda: self._rotate(token_hash, now, ctx))
            if pair is not None:
                return pair
        await self._live_token(token_hash, now, ctx)
        raise TransientConflictError()

    async def _live_token(
        self, token_hash: str, now: datetime, ctx: RequestContext
    ) -> RefreshTokenEntity:
        """Só `rotated` e `reuse_detected` são reuso; os outros motivos são um `401` simples"""
        stored = await self._refresh_tokens.get_by_hash(token_hash)
        if stored is None:
            raise InvalidRefreshTokenError()
        if stored.revoked_at is not None:
            if stored.revoke_reason in (RevokeReason.ROTATED, RevokeReason.REUSE_DETECTED):
                await self._handle_reuse_detected(stored, ctx)
            raise InvalidRefreshTokenError()
        if stored.expires_at <= now:
            raise InvalidRefreshTokenError()
        return stored

    async def _rotate(
        self, token_hash: str, now: datetime, ctx: RequestContext
    ) -> TokenPairResult | None:
        """Uma transação: lê o token, trava o vínculo e rotaciona; `None` = nada foi escrito"""
        stored = await self._live_token(token_hash, now, ctx)
        user = await self._users.get_by_id(stored.user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidRefreshTokenError()

        tenant = await _locked_context(self._orgs, user.id, stored.tenant_id)
        if tenant is None:
            # Token vivo sem vínculo: só se revoga se ainda está no tenant lido. Se a sessão já
            # voltou à conta pessoal, nada é escrito e a releitura decide
            revoked = await self._refresh_tokens.revoke_in_tenant(
                stored.id,
                tenant_id=stored.tenant_id,
                reason=RevokeReason.MEMBERSHIP_REMOVED,
                revoked_at=now,
            )
            if not revoked:
                return None
            raise InvalidRefreshTokenError()

        new_raw_refresh, new_refresh_hash = self._tokens.generate_refresh_token()
        # Rotação condicional e inserção do sucessor na mesma transação: evita múltiplos sucessores
        rotated = await self._refresh_tokens.rotate_token(
            current_token_id=stored.id,
            user_id=user.id,
            tenant_id=tenant.tenant_id,
            new_token_hash=new_refresh_hash,
            family_id=stored.family_id,
            expires_at=now + timedelta(days=self._tokens.refresh_ttl_days),
            created_ip=ctx.actor_ip,
            user_agent=ctx.user_agent,
            now=now,
        )
        if rotated is None:
            return None

        access_token = self._tokens.issue_access_token(
            user_id=user.id,
            email=user.email,
            now=now,
            tenant=tenant,
            session_id=stored.family_id,
        )
        return TokenPairResult(
            access_token=access_token,
            refresh_token=new_raw_refresh,
            expires_in=self._tokens.access_ttl_seconds,
        )


class SwitchContext:
    """Troca o tenant ativo da sessão entre a conta pessoal e uma organização (#105, RF24)

    Exige o refresh token da sessão no corpo, para o access token não se renovar sozinho. Grava o
    tenant nesse token vivo (sem rotacioná-lo) e devolve um access token novo.
    Inexistente, conta pessoal alheia e organização de que a pessoa não é membro respondem igual.
    """

    ACTION = "auth.session.context_switched"

    def __init__(
        self,
        users: UserRepository,
        refresh_tokens: RefreshTokenRepository,
        orgs: OrganizationRepository,
        tokens: TokenIssuer,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        self._users = users
        self._refresh_tokens = refresh_tokens
        self._orgs = orgs
        self._tokens = tokens
        self._audit = audit
        self._clock = clock

    async def execute(self, cmd: SwitchContextCommand, ctx: RequestContext) -> AccessTokenResult:
        now = self._clock.now()
        family_id = _parse_uuid(cmd.session_id)
        if family_id is None:
            raise InvalidRefreshTokenError()
        user = await self._users.get_by_id(cmd.user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidRefreshTokenError()
        token_id = await self._ensure_own_live_session(cmd.refresh_token, user.id, family_id, now)

        async def unit() -> TenantContext | None:
            tenant = await _locked_context(self._orgs, user.id, cmd.organization_id)
            if tenant is None:
                raise NotAMemberError()
            switched = await self._refresh_tokens.switch_tenant(
                token_id=token_id,
                user_id=user.id,
                family_id=family_id,
                tenant_id=tenant.tenant_id,
                now=now,
            )
            if not switched:
                await self._orgs.rollback()
                return None
            await self._orgs.commit()
            return tenant

        try:
            tenant = await retry_once(unit)
        except NotAMemberError:
            # Solta os locks antes de auditar
            await self._orgs.rollback()
            await self._record(
                AuditOutcome.FAILURE, cmd, family_id, {"reason": "not_a_member"}, now, ctx
            )
            raise
        if tenant is None:
            raise InvalidRefreshTokenError()

        await self._record(
            AuditOutcome.SUCCESS,
            cmd,
            family_id,
            {"from_tenant_id": cmd.from_tenant_id, "to_tenant_id": tenant.tenant_id},
            now,
            ctx,
            tenant_id=tenant.tenant_id,
        )
        return AccessTokenResult(
            access_token=self._tokens.issue_access_token(
                user_id=user.id,
                email=user.email,
                now=now,
                tenant=tenant,
                session_id=family_id,
            ),
            expires_in=self._tokens.access_ttl_seconds,
        )

    async def _ensure_own_live_session(
        self, raw_token: str, user_id: int, family_id: uuid.UUID, now: datetime
    ) -> int:
        """O refresh token é da pessoa, da mesma sessão (`sid`), está vivo e no prazo; devolve o id

        Qualquer falha dá o mesmo `401`; o token não é rotacionado nem conta como reuso.
        """
        raw = raw_token.strip()
        stored = (
            await self._refresh_tokens.get_by_hash(self._tokens.hash_refresh_token(raw))
            if raw
            else None
        )
        if (
            stored is None
            or stored.user_id != user_id
            or stored.family_id != family_id
            or stored.revoked_at is not None
            or stored.expires_at <= now
        ):
            raise InvalidRefreshTokenError()
        return stored.id

    async def _record(
        self,
        outcome: AuditOutcome,
        cmd: SwitchContextCommand,
        family_id: uuid.UUID,
        metadata: dict[str, JsonValue],
        now: datetime,
        ctx: RequestContext,
        tenant_id: int | None = None,
    ) -> None:
        # Sucesso: o tenant de destino. Recusa: o id veio do corpo e a pessoa não é membro, então
        # não grava na trilha dele (nenhum valor aqui = herda o tenant ativo do ator)
        tenant: dict[str, Any] = {} if tenant_id is None else {"tenant_id": tenant_id}
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action=self.ACTION,
                outcome=outcome,
                actor_id=cmd.user_id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="session",
                resource_id=str(family_id),
                metadata=metadata,
                **tenant,
            )
        )


class LogoutUser:
    """Revoga o refresh token informado e registra evento de auditoria (#9, REQ 04)"""

    def __init__(
        self,
        refresh_tokens: RefreshTokenRepository,
        tokens: TokenIssuer,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        self._refresh_tokens = refresh_tokens
        self._tokens = tokens
        self._audit = audit
        self._clock = clock

    async def execute(self, cmd: LogoutCommand, ctx: RequestContext) -> None:
        now = self._clock.now()
        raw_token = cmd.refresh_token.strip()
        stored = None
        if raw_token:
            token_hash = self._tokens.hash_refresh_token(raw_token)
            stored = await self._refresh_tokens.get_by_hash(token_hash)
            if stored is not None and stored.revoked_at is None:
                await self._refresh_tokens.revoke(
                    stored.id,
                    reason=RevokeReason.LOGOUT,
                    revoked_at=now,
                )

        # Atribui actor_id somente a partir do refresh token persistido (nunca de header público)
        actor_id = stored.user_id if stored is not None else None
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.session.logout",
                outcome=AuditOutcome.SUCCESS,
                actor_id=actor_id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="session",
                resource_id=str(stored.family_id) if stored else None,
            )
        )
