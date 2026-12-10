"""Adaptadores de repositório em SQLAlchemy assíncrono"""

import re
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Final

from sqlalchemy import Executable, Select, case, delete, func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from auth_service.domain.entities import (
    MfaChallengeEntity,
    PasswordResetTokenEntity,
    RefreshTokenEntity,
    UserEntity,
    UserMfaEntity,
    VerificationCodeEntity,
)
from auth_service.domain.errors import (
    AlreadyMemberError,
    AlreadyRegisteredError,
    CnpjAlreadyRegisteredError,
    CpfAlreadyRegisteredError,
    EmailAlreadyRegisteredError,
    OabActiveInUfError,
    OabAlreadyClaimedError,
    OabPrincipalExistsError,
    OabRegistrationConflictError,
    OabRegistrationNotFoundError,
    OabVerifiedElsewhereError,
    TransientConflictError,
    UserNotFoundError,
    VerificationCodeExpiredError,
)
from auth_service.domain.oab import Oab, OabRegistrationEntity
from auth_service.domain.organization import MembershipEntity, MemberView, OrganizationEntity
from auth_service.models import (
    EmailVerificationCode,
    MfaChallenge,
    MfaChallengePurpose,
    MfaRecoveryCode,
    OabPeriodSituation,
    OabPeriodSource,
    OabRegistration,
    OabRegistrationKind,
    OabSituation,
    OabSituationPeriod,
    OabUf,
    OabVerificationStatus,
    Organization,
    OrganizationMembership,
    PasswordResetToken,
    PersonTenant,
    RefreshToken,
    RevokeReason,
    Tenant,
    TenantKind,
    User,
    UserMfa,
    UserStatus,
    UserType,
    VerificationPurpose,
)
from veriditi_common.tenancy import Role

# Único lugar que traduz UNIQUE violado em erro de domínio por campo (a #61 muda só aqui)
_DUPLICATE_ERRORS: Final[dict[str, Callable[[str], AlreadyRegisteredError]]] = {
    "uq_users_email": EmailAlreadyRegisteredError,
    "uq_users_cpf_hmac": lambda _email: CpfAlreadyRegisteredError(),
}
# Idem para as inscrições na OAB (0009): nenhuma mensagem diz qual conta tem a outra
_REGISTRATION_ERRORS: Final[dict[str, Callable[[], OabRegistrationConflictError]]] = {
    "uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind": OabAlreadyClaimedError,
    "uq_oab_registrations_active_of_user_id_oab_uf": OabActiveInUfError,
    "uq_oab_registrations_principal_of_user_id": OabPrincipalExistsError,
    "uq_oab_registrations_oab_uf_verified_number_oab_kind": OabVerifiedElsewhereError,
}
# O MySQL (1062) nomeia a constraint; o SQLite dos testes lista as colunas
_MYSQL_DUPLICATE_KEY: Final = re.compile(r"for key '(?:[^'.]+\.)?([^']+)'")
_SQLITE_UNIQUE_COLUMNS: Final = re.compile(r"UNIQUE constraint failed: (.+)")
_SQLITE_UNIQUES: Final = {
    "users.email": "uq_users_email",
    "users.cpf_hmac": "uq_users_cpf_hmac",
    "oab_registrations.claim_user_id, oab_registrations.oab_uf, oab_registrations.oab_number, "
    "oab_registrations.oab_kind": "uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind",
    "oab_registrations.active_of_user_id, oab_registrations.oab_uf": (
        "uq_oab_registrations_active_of_user_id_oab_uf"
    ),
    "oab_registrations.principal_of_user_id": "uq_oab_registrations_principal_of_user_id",
    "oab_registrations.oab_uf, oab_registrations.verified_number, oab_registrations.oab_kind": (
        "uq_oab_registrations_oab_uf_verified_number_oab_kind"
    ),
    "organization_memberships.organization_id, organization_memberships.user_id": (
        "pk_organization_memberships"
    ),
    "organizations.cnpj": "uq_organizations_cnpj",
}
# No MySQL a PK aparece como `PRIMARY` (o InnoDB não guarda o nome `pk_*`)
_MEMBERSHIP_PK: Final = frozenset({"PRIMARY", "pk_organization_memberships"})
# Só deadlock: o InnoDB desfaz a vítima na hora. Repetir um 1205 seguraria a requisição mais 50 s
MYSQL_DEADLOCK: Final = 1213


def _violated_unique(exc: IntegrityError) -> str | None:
    message = str(exc.orig)
    if match := _MYSQL_DUPLICATE_KEY.search(message):
        return match.group(1)
    if match := _SQLITE_UNIQUE_COLUMNS.search(message):
        return _SQLITE_UNIQUES.get(match.group(1).strip())
    return None


def _is_deadlock(exc: OperationalError) -> bool:
    args: tuple[object, ...] = getattr(exc.orig, "args", ())
    return bool(args) and args[0] == MYSQL_DEADLOCK


@asynccontextmanager
async def _deadlock_as_transient(session: AsyncSession) -> AsyncIterator[None]:
    """Deadlock vira `TransientConflictError` com a transação desfeita; o resto sobe"""
    try:
        yield
    except OperationalError as exc:
        if not _is_deadlock(exc):
            raise
        await session.rollback()
        raise TransientConflictError(MYSQL_DEADLOCK) from None


def _to_oab(model: User) -> Oab | None:
    if model.oab_number is None or model.oab_uf is None or model.oab_kind is None:
        return None
    return Oab(number=model.oab_number, uf=model.oab_uf, kind=model.oab_kind)


def _to_user_entity(model: User) -> UserEntity:
    return UserEntity(
        id=model.id,
        email=model.email,
        name=model.name,
        password_hash=model.password_hash,
        status=model.status,
        email_verified_at=model.email_verified_at,
        created_at=model.created_at,
        updated_at=model.updated_at,
        user_type=model.user_type,
        cpf_enc=model.cpf_enc,
        cpf_hmac=model.cpf_hmac,
        oab=_to_oab(model),
    )


def _to_code_entity(model: EmailVerificationCode) -> VerificationCodeEntity:
    return VerificationCodeEntity(
        id=model.id,
        user_id=model.user_id,
        purpose=model.purpose,
        code_hash=model.code_hash,
        attempts=model.attempts,
        expires_at=model.expires_at,
        consumed_at=model.consumed_at,
        created_at=model.created_at,
    )


def _to_refresh_entity(model: RefreshToken) -> RefreshTokenEntity:
    return RefreshTokenEntity(
        id=model.id,
        user_id=model.user_id,
        tenant_id=model.tenant_id,
        token_hash=model.token_hash,
        family_id=model.family_id,
        expires_at=model.expires_at,
        revoked_at=model.revoked_at,
        revoke_reason=model.revoke_reason,
        created_ip=model.created_ip,
        user_agent=model.user_agent,
        created_at=model.created_at,
    )


def _to_reset_entity(model: PasswordResetToken) -> PasswordResetTokenEntity:
    return PasswordResetTokenEntity(
        id=model.id,
        user_id=model.user_id,
        token_hash=model.token_hash,
        expires_at=model.expires_at,
        consumed_at=model.consumed_at,
        requested_ip=model.requested_ip,
        created_at=model.created_at,
    )


class SqlAlchemyUserRepository:
    """Implementação SQLAlchemy de `UserRepository`"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        email: str,
        name: str,
        password_hash: str,
        user_type: UserType,
        cpf_enc: bytes,
        cpf_hmac: str,
        oab: Oab | None,
        now: datetime,
        commit: bool = True,
    ) -> UserEntity:
        user = User(
            email=email,
            name=name,
            password_hash=password_hash,
            status=UserStatus.PENDING_VERIFICATION,
            email_verified_at=None,
            user_type=user_type,
            cpf_enc=cpf_enc,
            cpf_hmac=cpf_hmac,
            oab_number=oab.number if oab else None,
            oab_uf=oab.uf if oab else None,
            oab_kind=oab.kind if oab else None,
            created_at=now,
            updated_at=now,
        )
        self._session.add(user)
        try:
            if commit:
                await self._session.commit()
                await self._session.refresh(user)
            else:
                await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            make_error = _DUPLICATE_ERRORS.get(_violated_unique(exc) or "")
            if make_error is None:
                raise
            # from None: a mensagem do driver repete o valor duplicado
            raise make_error(email) from None
        return _to_user_entity(user)

    async def get_by_id(self, user_id: int, *, for_update: bool = False) -> UserEntity | None:
        if not for_update:
            user = await self._session.get(User, user_id)
            return _to_user_entity(user) if user is not None else None
        # Leitura travada é leitura atual: populate_existing troca o que o mapa de identidade tinha
        stmt = select(User).where(User.id == user_id).with_for_update()
        user = await self._session.scalar(stmt.execution_options(populate_existing=True))
        return _to_user_entity(user) if user is not None else None

    async def get_by_email(
        self,
        email: str,
        *,
        for_update: bool = False,
    ) -> UserEntity | None:
        stmt = select(User).where(User.email == email)
        if for_update:
            stmt = stmt.with_for_update()
        user = await self._session.scalar(stmt)
        return _to_user_entity(user) if user is not None else None

    async def mark_email_verified(
        self,
        user_id: int,
        *,
        verified_at: datetime,
        commit: bool = True,
    ) -> UserEntity:
        stmt = (
            update(User)
            .where(
                User.id == user_id,
                User.status == UserStatus.PENDING_VERIFICATION,
            )
            .values(
                status=UserStatus.ACTIVE,
                email_verified_at=verified_at,
                updated_at=verified_at,
            )
        )
        result = await self._session.execute(stmt)
        if int(result.rowcount or 0) != 1:  # type: ignore[attr-defined]
            await self._session.rollback()
            raise VerificationCodeExpiredError()
        if commit:
            await self._session.commit()
        else:
            await self._session.flush()
        user = await self._session.get(User, user_id, populate_existing=True)
        if user is None:
            raise UserNotFoundError()
        return _to_user_entity(user)

    async def update_name(self, user_id: int, *, name: str, now: datetime) -> UserEntity:
        user = await self._session.get(User, user_id)
        if user is None:
            raise UserNotFoundError()
        user.name = name
        user.updated_at = now
        await self._session.commit()
        await self._session.refresh(user)
        return _to_user_entity(user)

    async def update_password_hash(
        self,
        user_id: int,
        *,
        password_hash: str,
        now: datetime,
        commit: bool = True,
    ) -> UserEntity:
        user = await self._session.get(User, user_id)
        if user is None:
            raise UserNotFoundError()
        user.password_hash = password_hash
        user.updated_at = now
        if commit:
            await self._session.commit()
            await self._session.refresh(user)
        else:
            await self._session.flush()
        return _to_user_entity(user)

    async def update_oab(
        self, user_id: int, *, oab: Oab, now: datetime, commit: bool = True
    ) -> UserEntity:
        user = await self._session.get(User, user_id)
        if user is None:
            raise UserNotFoundError()
        user.oab_number, user.oab_uf, user.oab_kind = oab.number, oab.uf, oab.kind
        user.updated_at = now
        if commit:
            await self._session.commit()
            await self._session.refresh(user)
        else:
            await self._session.flush()
        return _to_user_entity(user)


class SqlAlchemyVerificationCodeRepository:
    """Implementação SQLAlchemy de `VerificationCodeRepository`"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_and_invalidate_previous(
        self,
        *,
        user_id: int,
        code_hash: str,
        expires_at: datetime,
        now: datetime,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> VerificationCodeEntity:
        invalidate_stmt = (
            update(EmailVerificationCode)
            .where(
                EmailVerificationCode.user_id == user_id,
                EmailVerificationCode.purpose == purpose,
                EmailVerificationCode.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )
        await self._session.execute(invalidate_stmt)

        record = EmailVerificationCode(
            user_id=user_id,
            purpose=purpose,
            code_hash=code_hash,
            attempts=0,
            expires_at=expires_at,
            consumed_at=None,
            created_at=now,
        )
        self._session.add(record)
        await self._session.commit()
        await self._session.refresh(record)
        return _to_code_entity(record)

    async def get_latest_active(
        self,
        user_id: int,
        *,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> VerificationCodeEntity | None:
        stmt = (
            select(EmailVerificationCode)
            .where(
                EmailVerificationCode.user_id == user_id,
                EmailVerificationCode.purpose == purpose,
                EmailVerificationCode.consumed_at.is_(None),
            )
            .order_by(EmailVerificationCode.id.desc())
            .limit(1)
        )
        record = await self._session.scalar(stmt)
        return _to_code_entity(record) if record is not None else None

    async def get_latest_for_user(
        self,
        user_id: int,
        *,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> VerificationCodeEntity | None:
        stmt = (
            select(EmailVerificationCode)
            .where(
                EmailVerificationCode.user_id == user_id,
                EmailVerificationCode.purpose == purpose,
            )
            .order_by(EmailVerificationCode.id.desc())
            .limit(1)
        )
        record = await self._session.scalar(stmt)
        return _to_code_entity(record) if record is not None else None

    async def count_created_since(
        self,
        user_id: int,
        *,
        since: datetime,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> int:
        stmt = (
            select(func.count())
            .select_from(EmailVerificationCode)
            .where(
                EmailVerificationCode.user_id == user_id,
                EmailVerificationCode.purpose == purpose,
                EmailVerificationCode.created_at >= since,
            )
        )
        count = await self._session.scalar(stmt)
        return int(count or 0)

    async def increment_attempts(
        self,
        code_id: int,
        *,
        max_attempts: int,
        now: datetime,
    ) -> VerificationCodeEntity:
        next_attempts = EmailVerificationCode.attempts + 1
        stmt = (
            update(EmailVerificationCode)
            .where(
                EmailVerificationCode.id == code_id,
                EmailVerificationCode.consumed_at.is_(None),
                EmailVerificationCode.attempts < max_attempts,
                EmailVerificationCode.expires_at > now,
            )
            .values(
                attempts=next_attempts,
                consumed_at=case(
                    (next_attempts >= max_attempts, now),
                    else_=EmailVerificationCode.consumed_at,
                ),
            )
        )
        await self._session.execute(stmt)
        await self._session.commit()
        record = await self._session.get(
            EmailVerificationCode,
            code_id,
            populate_existing=True,
        )
        if record is None:
            raise ValueError(f"Código de verificação {code_id} não encontrado.")
        return _to_code_entity(record)

    async def mark_consumed(
        self,
        code_id: int,
        *,
        consumed_at: datetime,
        max_attempts: int | None = None,
        commit: bool = True,
    ) -> bool:
        conditions = [
            EmailVerificationCode.id == code_id,
            EmailVerificationCode.consumed_at.is_(None),
        ]
        if max_attempts is not None:
            conditions.append(EmailVerificationCode.attempts < max_attempts)
            conditions.append(EmailVerificationCode.expires_at > consumed_at)

        stmt = update(EmailVerificationCode).where(*conditions).values(consumed_at=consumed_at)
        result = await self._session.execute(stmt)
        consumed = int(result.rowcount or 0) == 1  # type: ignore[attr-defined]
        if commit:
            await self._session.commit()
        else:
            await self._session.flush()
        return consumed


class SqlAlchemyRefreshTokenRepository:
    """Implementação SQLAlchemy de `RefreshTokenRepository`"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        user_id: int,
        tenant_id: int,
        token_hash: str,
        family_id: uuid.UUID,
        expires_at: datetime,
        created_ip: str | None,
        user_agent: str | None,
        now: datetime,
    ) -> RefreshTokenEntity:
        record = RefreshToken(
            user_id=user_id,
            tenant_id=tenant_id,
            token_hash=token_hash,
            family_id=family_id,
            expires_at=expires_at,
            revoked_at=None,
            revoke_reason=None,
            created_ip=created_ip,
            user_agent=user_agent,
            created_at=now,
        )
        self._session.add(record)
        await self._session.commit()
        await self._session.refresh(record)
        return _to_refresh_entity(record)

    async def get_by_hash(self, token_hash: str) -> RefreshTokenEntity | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash.lower())
        record = await self._session.scalar(stmt)
        return _to_refresh_entity(record) if record is not None else None

    async def rotate_token(
        self,
        *,
        current_token_id: int,
        user_id: int,
        tenant_id: int,
        new_token_hash: str,
        family_id: uuid.UUID,
        expires_at: datetime,
        created_ip: str | None,
        user_agent: str | None,
        now: datetime,
    ) -> RefreshTokenEntity | None:
        revoke_stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.id == current_token_id,
                RefreshToken.tenant_id == tenant_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .values(revoked_at=now, revoke_reason=RevokeReason.ROTATED)
        )
        async with _deadlock_as_transient(self._session):
            result = await self._session.execute(revoke_stmt)
        if int(result.rowcount or 0) != 1:  # type: ignore[attr-defined]
            await self._session.rollback()
            return None

        successor = RefreshToken(
            user_id=user_id,
            tenant_id=tenant_id,
            token_hash=new_token_hash,
            family_id=family_id,
            expires_at=expires_at,
            revoked_at=None,
            revoke_reason=None,
            created_ip=created_ip,
            user_agent=user_agent,
            created_at=now,
        )
        self._session.add(successor)
        async with _deadlock_as_transient(self._session):
            await self._session.commit()
        await self._session.refresh(successor)
        return _to_refresh_entity(successor)

    async def switch_tenant(
        self, *, user_id: int, family_id: uuid.UUID, tenant_id: int, now: datetime
    ) -> bool:
        # ix_refresh_tokens_user_id_revoked_at: só as sessões vivas da pessoa são varridas.
        # Casa pela família, não pelo id do token, de propósito: se um refresh do mesmo cliente
        # rotaciona o token entre a validação e este UPDATE, a troca espera o lock e cai no
        # sucessor, que já sai com o contexto novo, em vez de um 401 que deslogaria a web.
        # Token já rotacionado antes da troca é recusado na validação (#105;
        # test_switch_during_a_rotation_reaches_the_successor)
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .values(tenant_id=tenant_id)
        )
        # rowcount = linhas casadas (CLIENT_FOUND_ROWS): repetir o mesmo tenant não vira 0
        async with _deadlock_as_transient(self._session):
            result = await self._session.execute(stmt)
        return int(result.rowcount or 0) > 0  # type: ignore[attr-defined]

    async def revoke(
        self,
        token_id: int,
        *,
        reason: RevokeReason,
        revoked_at: datetime,
    ) -> None:
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.id == token_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at, revoke_reason=reason)
        )
        async with _deadlock_as_transient(self._session):
            await self._session.execute(stmt)
            await self._session.commit()

    async def revoke_in_tenant(
        self, token_id: int, *, tenant_id: int, reason: RevokeReason, revoked_at: datetime
    ) -> bool:
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.id == token_id,
                RefreshToken.tenant_id == tenant_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at, revoke_reason=reason)
        )
        async with _deadlock_as_transient(self._session):
            result = await self._session.execute(stmt)
            await self._session.commit()
        return int(result.rowcount or 0) > 0  # type: ignore[attr-defined]

    async def revoke_all_for_user(
        self,
        user_id: int,
        *,
        reason: RevokeReason,
        revoked_at: datetime,
        exclude_token_hash: str | None = None,
        exclude_family_id: uuid.UUID | None = None,
    ) -> int:
        conditions = [
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        ]
        if exclude_token_hash:
            conditions.append(RefreshToken.token_hash != exclude_token_hash.lower())
        if exclude_family_id is not None:
            conditions.append(RefreshToken.family_id != exclude_family_id)

        stmt = (
            update(RefreshToken)
            .where(*conditions)
            .values(revoked_at=revoked_at, revoke_reason=reason)
        )
        result = await self._session.execute(stmt)
        await self._session.commit()
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def revoke_for_tenant_member(
        self,
        *,
        user_id: int,
        tenant_id: int,
        reason: RevokeReason,
        revoked_at: datetime,
    ) -> int:
        # ix_refresh_tokens_tenant_id_user_id (0010)
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.tenant_id == tenant_id,
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at, revoke_reason=reason)
        )
        async with _deadlock_as_transient(self._session):
            result = await self._session.execute(stmt)
        return int(result.rowcount or 0)  # type: ignore[attr-defined]


class SqlAlchemyPasswordResetTokenRepository:
    """Implementação SQLAlchemy de `PasswordResetTokenRepository`"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_and_invalidate_previous(
        self,
        *,
        user_id: int,
        token_hash: str,
        expires_at: datetime,
        requested_ip: str | None,
        now: datetime,
    ) -> PasswordResetTokenEntity:
        invalidate_stmt = (
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user_id,
                PasswordResetToken.consumed_at.is_(None),
            )
            .values(consumed_at=now)
        )
        await self._session.execute(invalidate_stmt)

        record = PasswordResetToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
            consumed_at=None,
            requested_ip=requested_ip,
            created_at=now,
        )
        self._session.add(record)
        await self._session.commit()
        await self._session.refresh(record)
        return _to_reset_entity(record)

    async def consume(
        self,
        token_hash: str,
        *,
        now: datetime,
        commit: bool = True,
    ) -> PasswordResetTokenEntity | None:
        # UPDATE condicional: duas requisições com o mesmo link não consomem as duas
        stmt = (
            update(PasswordResetToken)
            .where(
                PasswordResetToken.token_hash == token_hash.lower(),
                PasswordResetToken.consumed_at.is_(None),
                PasswordResetToken.expires_at > now,
            )
            .values(consumed_at=now)
        )
        result = await self._session.execute(stmt)
        if int(result.rowcount or 0) != 1:  # type: ignore[attr-defined]
            return None
        if commit:
            await self._session.commit()
        else:
            await self._session.flush()
        return await self.get_by_hash(token_hash)

    async def get_by_hash(
        self,
        token_hash: str,
        *,
        for_update: bool = False,
    ) -> PasswordResetTokenEntity | None:
        stmt = select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash.lower())
        if for_update:
            stmt = stmt.with_for_update()
        record = await self._session.scalar(stmt.execution_options(populate_existing=True))
        return _to_reset_entity(record) if record is not None else None


def _to_mfa_entity(model: UserMfa) -> UserMfaEntity:
    return UserMfaEntity(
        user_id=model.user_id,
        totp_secret_enc=model.totp_secret_enc,
        totp_last_step=model.totp_last_step,
        enabled_at=model.enabled_at,
    )


def _to_challenge_entity(model: MfaChallenge) -> MfaChallengeEntity:
    return MfaChallengeEntity(
        id=model.id,
        user_id=model.user_id,
        purpose=model.purpose,
        failed_attempts=model.failed_attempts,
        expires_at=model.expires_at,
        consumed_at=model.consumed_at,
        created_at=model.created_at,
    )


def _changed(result: object) -> bool:
    return int(getattr(result, "rowcount", 0) or 0) == 1


class SqlAlchemyMfaRepository:
    """Implementação SQLAlchemy de `MfaRepository` (`user_mfa` e `mfa_recovery_codes`)"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: int) -> UserMfaEntity | None:
        record = await self._session.get(UserMfa, user_id, populate_existing=True)
        return _to_mfa_entity(record) if record is not None else None

    async def save_pending_secret(self, user_id: int, *, secret_enc: bytes, now: datetime) -> bool:
        stmt = (
            update(UserMfa)
            .where(UserMfa.user_id == user_id, UserMfa.enabled_at.is_(None))
            .values(totp_secret_enc=secret_enc, updated_at=now)
        )
        if _changed(await self._session.execute(stmt)):
            await self._session.commit()
            return True
        if await self._session.get(UserMfa, user_id) is not None:
            # Já ativo: o segredo em uso não é trocado por um setup novo
            await self._session.rollback()
            return False
        self._session.add(
            UserMfa(user_id=user_id, totp_secret_enc=secret_enc, created_at=now, updated_at=now)
        )
        try:
            await self._session.commit()
        except IntegrityError:
            # Outro setup do mesmo usuário inseriu antes: troca o segredo dele
            await self._session.rollback()
            return await self.save_pending_secret(user_id, secret_enc=secret_enc, now=now)
        return True

    async def enable(
        self,
        user_id: int,
        *,
        last_step: int,
        recovery_code_hashes: list[str],
        now: datetime,
    ) -> bool:
        stmt = (
            update(UserMfa)
            .where(UserMfa.user_id == user_id, UserMfa.enabled_at.is_(None))
            .values(enabled_at=now, totp_last_step=last_step, updated_at=now)
        )
        if not _changed(await self._session.execute(stmt)):
            await self._session.rollback()
            return False
        self._session.add_all(
            MfaRecoveryCode(user_id=user_id, code_hash=code_hash, created_at=now)
            for code_hash in recovery_code_hashes
        )
        await self._session.commit()
        return True

    async def advance_step(self, user_id: int, *, step: int, now: datetime) -> bool:
        stmt = (
            update(UserMfa)
            .where(
                UserMfa.user_id == user_id,
                UserMfa.enabled_at.is_not(None),
                (UserMfa.totp_last_step.is_(None)) | (UserMfa.totp_last_step < step),
            )
            .values(totp_last_step=step, updated_at=now)
        )
        changed = _changed(await self._session.execute(stmt))
        await self._session.commit()
        return changed

    async def consume_recovery_code(self, user_id: int, *, code_hash: str, now: datetime) -> bool:
        stmt = (
            update(MfaRecoveryCode)
            .where(
                MfaRecoveryCode.user_id == user_id,
                MfaRecoveryCode.code_hash == code_hash,
                MfaRecoveryCode.used_at.is_(None),
            )
            .values(used_at=now)
        )
        changed = _changed(await self._session.execute(stmt))
        await self._session.commit()
        return changed


class SqlAlchemyMfaChallengeRepository:
    """Implementação SQLAlchemy de `MfaChallengeRepository`"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        challenge_id: uuid.UUID,
        user_id: int,
        purpose: MfaChallengePurpose,
        expires_at: datetime,
        created_ip: str | None,
        now: datetime,
    ) -> MfaChallengeEntity:
        record = MfaChallenge(
            id=challenge_id,
            user_id=user_id,
            purpose=purpose,
            failed_attempts=0,
            expires_at=expires_at,
            created_ip=created_ip,
            created_at=now,
        )
        self._session.add(record)
        await self._session.commit()
        return _to_challenge_entity(record)

    async def get(self, challenge_id: uuid.UUID) -> MfaChallengeEntity | None:
        record = await self._session.get(MfaChallenge, challenge_id, populate_existing=True)
        return _to_challenge_entity(record) if record is not None else None

    async def register_failure(
        self, challenge_id: uuid.UUID, *, max_attempts: int, now: datetime
    ) -> MfaChallengeEntity:
        next_attempts = MfaChallenge.failed_attempts + 1
        # consumed_at antes: o MySQL avalia o SET da esquerda para a direita e veria o
        # failed_attempts já somado; o SQLite usa sempre o valor antigo
        stmt = (
            update(MfaChallenge)
            .where(MfaChallenge.id == challenge_id, MfaChallenge.consumed_at.is_(None))
            .ordered_values(
                (
                    MfaChallenge.consumed_at,
                    case((next_attempts >= max_attempts, now), else_=MfaChallenge.consumed_at),
                ),
                (MfaChallenge.failed_attempts, next_attempts),
            )
        )
        await self._session.execute(stmt)
        await self._session.commit()
        record = await self._session.get(MfaChallenge, challenge_id, populate_existing=True)
        if record is None:
            raise ValueError(f"Desafio de MFA {challenge_id} não encontrado.")
        return _to_challenge_entity(record)

    async def consume(self, challenge_id: uuid.UUID, *, now: datetime) -> bool:
        stmt = (
            update(MfaChallenge)
            .where(
                MfaChallenge.id == challenge_id,
                MfaChallenge.consumed_at.is_(None),
                MfaChallenge.expires_at > now,
            )
            .values(consumed_at=now)
        )
        changed = _changed(await self._session.execute(stmt))
        await self._session.commit()
        return changed


def _registration_situation(
    model: OabRegistration, open_situation: OabPeriodSituation | None
) -> OabPeriodSituation:
    if open_situation is not None:
        return open_situation
    # Sem período aberto só por dado inconsistente: o cache da linha é o que resta
    if model.situation is OabSituation.ACTIVE:
        return OabPeriodSituation.ACTIVE
    return OabPeriodSituation.CANCELLED


def _to_registration_entity(
    model: OabRegistration, open_situation: OabPeriodSituation | None
) -> OabRegistrationEntity:
    return OabRegistrationEntity(
        id=model.id,
        user_id=model.user_id,
        uf=model.oab_uf,
        number=model.oab_number,
        kind=model.oab_kind,
        situation=_registration_situation(model, open_situation),
        status=model.status,
        inscribed_at=model.inscribed_at,
        verified_at=model.verified_at,
        ended_at=model.ended_at,
        created_at=model.created_at,
    )


class SqlAlchemyOabRegistrationRepository:
    """Implementação SQLAlchemy de `OabRegistrationRepository` (sem DELETE, §7)"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _with_open_period(self) -> Select[OabRegistration, OabPeriodSituation]:
        return select(OabRegistration, OabSituationPeriod.situation).outerjoin(
            OabSituationPeriod,
            OabSituationPeriod.open_of_registration_id == OabRegistration.id,
        )

    async def _conflict(self, exc: IntegrityError) -> OabRegistrationConflictError:
        await self._session.rollback()
        make_error = _REGISTRATION_ERRORS.get(_violated_unique(exc) or "")
        if make_error is None:
            raise exc
        return make_error()

    async def _finish(self, *, commit: bool) -> None:
        try:
            if commit:
                await self._session.commit()
            else:
                await self._session.flush()
        except IntegrityError as exc:
            raise await self._conflict(exc) from None

    async def _execute(self, stmt: Executable) -> int:
        """UPDATE que pode violar um UNIQUE (verificação, reativação): mesmo erro de domínio"""
        try:
            result = await self._session.execute(stmt)
        except IntegrityError as exc:
            raise await self._conflict(exc) from None
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def _load(self, registration_id: int) -> OabRegistrationEntity:
        found = await self.get(registration_id)
        if found is None:
            raise OabRegistrationNotFoundError()
        return found

    async def create(
        self,
        *,
        user_id: int,
        uf: OabUf,
        number: str,
        kind: OabRegistrationKind,
        now: datetime,
        status: OabVerificationStatus = OabVerificationStatus.PENDING,
        inscribed_at: date | None = None,
        source: OabPeriodSource = OabPeriodSource.MANUAL,
        commit: bool = True,
    ) -> OabRegistrationEntity:
        registration = OabRegistration(
            user_id=user_id,
            oab_uf=uf,
            oab_number=number,
            oab_kind=kind,
            inscribed_at=inscribed_at,
            situation=OabSituation.ACTIVE,
            status=status,
            verified_at=now if status is not OabVerificationStatus.PENDING else None,
            created_at=now,
            updated_at=now,
        )
        self._session.add(registration)
        await self._finish(commit=False)
        self._session.add(
            OabSituationPeriod(
                oab_registration_id=registration.id,
                situation=OabPeriodSituation.ACTIVE,
                valid_from=now,
                recorded_at=now,
                source=source,
            )
        )
        await self._finish(commit=commit)
        return _to_registration_entity(registration, OabPeriodSituation.ACTIVE)

    async def list_for_user(self, user_id: int) -> list[OabRegistrationEntity]:
        stmt = (
            self._with_open_period()
            .where(OabRegistration.user_id == user_id)
            .order_by(OabRegistration.id)
        )
        rows = await self._session.execute(stmt.execution_options(populate_existing=True))
        return [_to_registration_entity(model, situation) for model, situation in rows]

    async def get(
        self, registration_id: int, *, for_update: bool = False
    ) -> OabRegistrationEntity | None:
        if for_update:
            # Trava a inscrição antes de mexer nos períodos: duas revisões não abrem dois
            lock = select(OabRegistration.id).where(OabRegistration.id == registration_id)
            await self._session.execute(lock.with_for_update())
        stmt = self._with_open_period().where(OabRegistration.id == registration_id)
        row = (await self._session.execute(stmt.execution_options(populate_existing=True))).first()
        return _to_registration_entity(*row) if row is not None else None

    async def set_review(
        self,
        registration_id: int,
        *,
        status: OabVerificationStatus,
        inscribed_at: date | None,
        now: datetime,
        commit: bool = True,
    ) -> OabRegistrationEntity:
        values: dict[str, object] = {"status": status, "verified_at": now, "updated_at": now}
        if inscribed_at is not None:
            values["inscribed_at"] = inscribed_at
        stmt = update(OabRegistration).where(OabRegistration.id == registration_id).values(values)
        if await self._execute(stmt) != 1:
            await self._session.rollback()
            raise OabRegistrationNotFoundError()
        await self._finish(commit=commit)
        return await self._load(registration_id)

    async def change_situation(
        self,
        registration_id: int,
        *,
        situation: OabPeriodSituation,
        source: OabPeriodSource,
        now: datetime,
        commit: bool = True,
    ) -> OabRegistrationEntity:
        current = await self._load(registration_id)
        if current.situation is situation:
            await self._finish(commit=commit)
            return current
        # UPDATE explícito antes do INSERT: o período aberto precisa fechar primeiro (UNIQUE)
        await self._session.execute(
            update(OabSituationPeriod)
            .where(
                OabSituationPeriod.oab_registration_id == registration_id,
                OabSituationPeriod.valid_to.is_(None),
            )
            .values(valid_to=now)
        )
        self._session.add(
            OabSituationPeriod(
                oab_registration_id=registration_id,
                situation=situation,
                valid_from=now,
                recorded_at=now,
                source=source,
            )
        )
        active = situation is OabPeriodSituation.ACTIVE
        await self._execute(
            update(OabRegistration)
            .where(OabRegistration.id == registration_id)
            .values(
                situation=OabSituation.ACTIVE if active else OabSituation.INACTIVE,
                ended_at=None if active else now,
                updated_at=now,
            )
        )
        await self._finish(commit=commit)
        return await self._load(registration_id)


class SqlAlchemyOrganizationRepository:
    """Implementação SQLAlchemy de `OrganizationRepository` (#103, #104)"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_personal_tenant(
        self, *, user_id: int, now: datetime, commit: bool = False
    ) -> int:
        # id explícito = users.id (r2): nunca o AUTO_INCREMENT, que é a faixa das organizações
        self._session.add(
            Tenant(id=user_id, kind=TenantKind.PERSON, created_at=now, updated_at=now)
        )
        await self._session.flush()
        self._session.add(
            PersonTenant(tenant_id=user_id, kind=TenantKind.PERSON, user_id=user_id, created_at=now)
        )
        await self._session.flush()
        if commit:
            await self._session.commit()
        return user_id

    async def ensure_personal_tenant(self, *, user_id: int, now: datetime) -> tuple[int, bool]:
        existing = await self.personal_tenant_of(user_id)
        if existing is not None:
            return existing, False
        try:
            return await self.create_personal_tenant(user_id=user_id, now=now), True
        except IntegrityError:
            # Corrida com outro login: o tenant é determinístico (id = user_id), então já existe
            await self._session.rollback()
            created_by_other = await self.personal_tenant_of(user_id)
            if created_by_other is None:
                raise
            return created_by_other, False

    async def personal_tenant_of(self, user_id: int) -> int | None:
        stmt = select(PersonTenant.tenant_id).where(PersonTenant.user_id == user_id)
        return await self._session.scalar(stmt)

    async def add_member(
        self,
        *,
        organization_id: int,
        user_id: int,
        role: Role,
        added_by_user_id: int | None,
        now: datetime,
        commit: bool = True,
    ) -> None:
        self._session.add(
            OrganizationMembership(
                organization_id=organization_id,
                user_id=user_id,
                role=role,
                added_by_user_id=added_by_user_id,
                created_at=now,
                updated_at=now,
            )
        )
        try:
            async with _deadlock_as_transient(self._session):
                await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            if _violated_unique(exc) in _MEMBERSHIP_PK:
                raise AlreadyMemberError() from exc
            raise
        if commit:
            await self._session.commit()

    async def create_organization(
        self,
        *,
        cnpj: str,
        legal_name: str,
        trade_name: str | None,
        created_by_user_id: int,
        now: datetime,
    ) -> OrganizationEntity:
        # Todo tenant tem exatamente um subtipo (§5.14): os três INSERTs são uma transação só.
        # A #101 ainda não pede rotina por organização; se escolher particionar, é aqui que entra
        async with _deadlock_as_transient(self._session):
            # Sem id: o AUTO_INCREMENT começa em 10^15, a faixa das organizações (0010)
            tenant = Tenant(kind=TenantKind.LEGAL_ENTITY, created_at=now, updated_at=now)
            self._session.add(tenant)
            await self._session.flush()
            self._session.add(
                Organization(
                    tenant_id=tenant.id,
                    kind=TenantKind.LEGAL_ENTITY,
                    cnpj=cnpj,
                    legal_name=legal_name,
                    trade_name=trade_name,
                    created_by_user_id=created_by_user_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            try:
                await self._session.flush()
            except IntegrityError as exc:
                await self._session.rollback()
                if _violated_unique(exc) == "uq_organizations_cnpj":
                    # from None: a mensagem do driver repete o CNPJ
                    raise CnpjAlreadyRegisteredError() from None
                raise
            await self.add_member(
                organization_id=tenant.id,
                user_id=created_by_user_id,
                role=Role.ADMIN,
                added_by_user_id=created_by_user_id,
                now=now,
                commit=False,
            )
        return OrganizationEntity(
            id=tenant.id,
            cnpj=cnpj,
            legal_name=legal_name,
            trade_name=trade_name,
            created_at=now,
        )

    async def list_for_user(self, user_id: int) -> list[tuple[OrganizationEntity, Role]]:
        stmt = (
            select(Organization, OrganizationMembership.role)
            .join(
                OrganizationMembership,
                OrganizationMembership.organization_id == Organization.tenant_id,
            )
            .where(OrganizationMembership.user_id == user_id)
            .order_by(Organization.legal_name, Organization.tenant_id)
        )
        rows = await self._session.execute(stmt)
        return [
            (
                OrganizationEntity(
                    id=model.tenant_id,
                    cnpj=model.cnpj,
                    legal_name=model.legal_name,
                    trade_name=model.trade_name,
                    created_at=model.created_at,
                ),
                role,
            )
            for model, role in rows
        ]

    async def lock_organization(self, organization_id: int) -> list[MembershipEntity] | None:
        async with _deadlock_as_transient(self._session):
            # 1) A linha da organização é a raiz do agregado: um lock de registro único põe em
            # fila toda mudança de membros dela, sem depender de gap locks entre vizinhas
            root = await self._session.scalar(
                select(Organization.tenant_id)
                .where(Organization.tenant_id == organization_id)
                .with_for_update()
            )
            if root is None:
                return None
            # 2) Leitura travada: em REPEATABLE READ ela vê o último COMMIT, não o snapshot
            rows = await self._session.execute(
                select(OrganizationMembership.user_id, OrganizationMembership.role)
                .where(OrganizationMembership.organization_id == organization_id)
                .order_by(OrganizationMembership.user_id)
                .with_for_update()
            )
        return [MembershipEntity(user_id=user_id, role=role) for user_id, role in rows]

    async def lock_membership_shared(self, organization_id: int, user_id: int) -> Role | None:
        # Mesma ordem do lock_organization (raiz, depois vínculo): sem ciclo com as mutações
        async with _deadlock_as_transient(self._session):
            root = await self._session.scalar(
                select(Organization.tenant_id)
                .where(Organization.tenant_id == organization_id)
                .with_for_update(read=True)
            )
            if root is None:
                return None
            # Só a coluna, em leitura travada: vê o último COMMIT, não o snapshot
            return await self._session.scalar(
                select(OrganizationMembership.role)
                .where(
                    OrganizationMembership.organization_id == organization_id,
                    OrganizationMembership.user_id == user_id,
                )
                .with_for_update(read=True)
            )

    async def members_with_users(self, organization_id: int) -> list[MemberView]:
        stmt = (
            select(
                OrganizationMembership.user_id,
                User.name,
                User.email,
                OrganizationMembership.role,
                OrganizationMembership.created_at,
            )
            .join(User, User.id == OrganizationMembership.user_id)
            .where(OrganizationMembership.organization_id == organization_id)
            # No ENUM do MySQL e no texto do SQLite, `admin` vem antes de `member`
            .order_by(OrganizationMembership.role, User.name, OrganizationMembership.user_id)
        )
        rows = await self._session.execute(stmt)
        return [
            MemberView(user_id=user_id, name=name, email=email, role=role, added_at=added_at)
            for user_id, name, email, role, added_at in rows
        ]

    async def update_role(
        self, organization_id: int, user_id: int, *, role: Role, now: datetime
    ) -> None:
        async with _deadlock_as_transient(self._session):
            await self._session.execute(
                update(OrganizationMembership)
                .where(
                    OrganizationMembership.organization_id == organization_id,
                    OrganizationMembership.user_id == user_id,
                )
                .values(role=role, updated_at=now)
            )

    async def remove_member(self, organization_id: int, user_id: int) -> None:
        async with _deadlock_as_transient(self._session):
            await self._session.execute(
                delete(OrganizationMembership).where(
                    OrganizationMembership.organization_id == organization_id,
                    OrganizationMembership.user_id == user_id,
                )
            )

    async def commit(self) -> None:
        async with _deadlock_as_transient(self._session):
            await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()
