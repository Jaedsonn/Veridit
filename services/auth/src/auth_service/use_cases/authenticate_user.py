"""Casos de uso [S1-09]: Login, rotação de refresh token com detecção de reuso e logout (RF03)

Desde a #103 a sessão pertence a um tenant: quem grava o tenant pessoal no refresh token é o
`SessionIssuer` (`use_cases/mfa.py`), fim comum do login com e sem MFA, e a rotação o preserva.
Usuário sem tenant pessoal (cadastro na janela do deploy) é reparado na emissão da sessão e no
refresh, com auditoria `auth.tenant.personal_repaired`. As claims `tid`/`trole` no JWT e a troca
de tenant são da #105.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from auth_service.domain.entities import (
    AuthenticatedResult,
    LoginResult,
    RequestContext,
    TokenPairResult,
)
from auth_service.domain.errors import (
    AccountBlockedError,
    EmailNotVerifiedError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    RefreshTokenReuseDetectedError,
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
from auth_service.use_cases.personal_tenant import personal_tenant
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome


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
    """Rotaciona refresh tokens atomicamente e revoga todas as sessões em caso de reuso (#9)"""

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

    async def _handle_reuse_detected(
        self,
        *,
        user_id: int,
        family_id: uuid.UUID,
        now: object,
        ctx: RequestContext,
    ) -> None:
        revoked_count = await self._refresh_tokens.revoke_all_for_user(
            user_id,
            reason=RevokeReason.REUSE_DETECTED,
            revoked_at=self._clock.now(),
        )
        await self._audit.record(
            AuditEvent(
                occurred_at=self._clock.now(),
                service="auth",
                action="auth.session.refresh_reuse_detected",
                outcome=AuditOutcome.FAILURE,
                actor_id=user_id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="session",
                resource_id=str(family_id),
                metadata={
                    "family_id": str(family_id),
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
        stored = await self._refresh_tokens.get_by_hash(token_hash)
        if stored is None:
            raise InvalidRefreshTokenError()

        if stored.revoked_at is not None:
            if stored.revoke_reason in (RevokeReason.ROTATED, RevokeReason.REUSE_DETECTED):
                await self._handle_reuse_detected(
                    user_id=stored.user_id,
                    family_id=stored.family_id,
                    now=now,
                    ctx=ctx,
                )
            raise InvalidRefreshTokenError()

        if stored.expires_at <= now:
            raise InvalidRefreshTokenError()

        user = await self._users.get_by_id(stored.user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidRefreshTokenError()

        # O sucessor fica no tenant da sessão. Token sem tenant só existe se foi emitido entre a
        # 0010 e o deploy deste código: vai para a conta pessoal, nunca para uma organização (a
        # #105 remove este fallback junto com o NOT NULL)
        tenant_id = stored.tenant_id
        if tenant_id is None:
            tenant_id = await personal_tenant(self._orgs, self._audit, user.id, now, ctx)

        new_raw_refresh, new_refresh_hash = self._tokens.generate_refresh_token()
        expires_at = now + timedelta(days=self._tokens.refresh_ttl_days)

        # Rotação condicional e inserção do sucessor na mesma transação: evita múltiplos sucessores
        rotated = await self._refresh_tokens.rotate_token(
            current_token_id=stored.id,
            user_id=user.id,
            tenant_id=tenant_id,
            new_token_hash=new_refresh_hash,
            family_id=stored.family_id,
            expires_at=expires_at,
            created_ip=ctx.actor_ip,
            user_agent=ctx.user_agent,
            now=now,
        )
        if rotated is None:
            # Outro request concorrente já consumiu/rotacionou este token -> reuso detectado!
            await self._handle_reuse_detected(
                user_id=stored.user_id,
                family_id=stored.family_id,
                now=now,
                ctx=ctx,
            )

        access_token = self._tokens.issue_access_token(
            user_id=user.id,
            email=user.email,
            now=now,
            session_id=stored.family_id,
        )

        return TokenPairResult(
            access_token=access_token,
            refresh_token=new_raw_refresh,
            expires_in=self._tokens.access_ttl_seconds,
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
