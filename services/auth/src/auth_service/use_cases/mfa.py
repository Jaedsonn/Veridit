"""Casos de uso [S2-01]: MFA obrigatório com TOTP, código por e-mail e recuperação (RF04, #18)

O login com senha certa não emite sessão para quem precisa de MFA: devolve um `mfa_token`
(JWT de 5 min com `aud="mfa"`) cujo estado vive em `mfa_challenges`. Cada código errado
soma uma falha no desafio; na 5ª, o token deixa de valer. O sucesso consome o desafio
(uso único) e emite o par access/refresh.

Os segundos fatores são estratégias (`SecondFactor`): um fator novo é uma classe nova.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, NoReturn, Protocol

from auth_service.domain.entities import (
    MfaChallengeEntity,
    MfaEnabledResult,
    MfaRequiredResult,
    MfaSetupRequiredResult,
    RequestContext,
    TokenPairResult,
    TotpSetupResult,
    UserEntity,
)
from auth_service.domain.errors import (
    InvalidMfaCodeError,
    InvalidMfaTokenError,
    MfaAlreadyEnabledError,
    MfaLockedError,
    MfaSetupNotStartedError,
    UserNotFoundError,
)
from auth_service.domain.recovery_code import RecoveryCodeService
from auth_service.domain.verification_code import VerificationCodeService
from auth_service.models import MfaChallengePurpose, UserStatus, VerificationPurpose
from auth_service.ports import (
    Clock,
    MfaChallengeRepository,
    MfaRepository,
    OrganizationRepository,
    RefreshTokenRepository,
    SecretCipher,
    TokenIssuer,
    TotpGenerator,
    UserRepository,
    VerificationCodeRepository,
)
from auth_service.use_cases.personal_tenant import personal_tenant
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.notifications import NotificationRequest, NotificationTemplate, Notifier
from veriditi_common.tenancy import personal_context

METHOD_TOTP: Final = "totp"
METHOD_EMAIL: Final = "email"
METHOD_RECOVERY: Final = "recovery_code"


class SessionIssuer:
    """Emite o par access/refresh e audita o login; o fim comum do login com e sem MFA

    Desde a #103 a sessão nasce no tenant pessoal (reparado se faltar). Fica aqui, e não no
    `AuthenticateUser`, porque só este ponto grava `refresh_tokens`: o login sem MFA, o
    `VerifyMfa` e o primeiro TOTP pelo `mfa_token` passam por ele. Assim ninguém sem o 2º fator
    provoca escrita em `tenants`.
    """

    def __init__(
        self,
        refresh_tokens: RefreshTokenRepository,
        tokens: TokenIssuer,
        audit: AuditLogger,
        orgs: OrganizationRepository,
    ) -> None:
        self._refresh_tokens = refresh_tokens
        self._tokens = tokens
        self._audit = audit
        self._orgs = orgs

    async def issue(
        self,
        user: UserEntity,
        ctx: RequestContext,
        *,
        now: datetime,
        mfa_method: str | None = None,
    ) -> TokenPairResult:
        # Todo login abre na conta pessoal; trocar de tenant é o `SwitchContext` (#105)
        tenant_id = await personal_tenant(self._orgs, self._audit, user.id, now, ctx)
        family_id = uuid.uuid4()
        access_token = self._tokens.issue_access_token(
            user_id=user.id,
            email=user.email,
            now=now,
            tenant=personal_context(user.id),
            session_id=family_id,
        )
        raw_refresh, refresh_hash = self._tokens.generate_refresh_token()
        await self._refresh_tokens.create(
            user_id=user.id,
            tenant_id=tenant_id,
            token_hash=refresh_hash,
            family_id=family_id,
            expires_at=now + timedelta(days=self._tokens.refresh_ttl_days),
            created_ip=ctx.actor_ip,
            user_agent=ctx.user_agent,
            now=now,
        )
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.session.login_succeeded",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="session",
                resource_id=str(family_id),
                metadata={"mfa_method": mfa_method} if mfa_method else {},
            )
        )
        return TokenPairResult(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=self._tokens.access_ttl_seconds,
        )


class MfaGate:
    """Decide, depois da senha certa, se o login exige o 2º fator ou a configuração dele"""

    def __init__(
        self,
        mfa: MfaRepository,
        challenges: MfaChallengeRepository,
        tokens: TokenIssuer,
        *,
        enforced: bool,
        token_ttl_seconds: int,
    ) -> None:
        self._mfa = mfa
        self._challenges = challenges
        self._tokens = tokens
        self._enforced = enforced
        self._ttl = timedelta(seconds=token_ttl_seconds)

    async def challenge_for(
        self, user: UserEntity, ctx: RequestContext, *, now: datetime
    ) -> MfaRequiredResult | MfaSetupRequiredResult | None:
        """`None`: MFA não exigido (só com MFA_ENFORCED=false e sem TOTP ativo)"""
        mfa = await self._mfa.get(user.id)
        if mfa is not None and mfa.enabled:
            token = await self._open(user, MfaChallengePurpose.VERIFY, ctx, now)
            return MfaRequiredResult(
                mfa_token=token, methods=(METHOD_TOTP, METHOD_EMAIL, METHOD_RECOVERY)
            )
        if self._enforced:
            return MfaSetupRequiredResult(
                mfa_token=await self._open(user, MfaChallengePurpose.SETUP, ctx, now)
            )
        return None

    async def _open(
        self, user: UserEntity, purpose: MfaChallengePurpose, ctx: RequestContext, now: datetime
    ) -> str:
        challenge_id = uuid.uuid4()
        await self._challenges.create(
            challenge_id=challenge_id,
            user_id=user.id,
            purpose=purpose,
            expires_at=now + self._ttl,
            created_ip=ctx.actor_ip,
            now=now,
        )
        return self._tokens.issue_mfa_token(user_id=user.id, challenge_id=challenge_id, now=now)


@dataclass(frozen=True, slots=True)
class OpenChallenge:
    challenge: MfaChallengeEntity
    user: UserEntity


class ChallengeGuard:
    """Valida o `mfa_token` contra o estado do desafio e conta as falhas"""

    def __init__(
        self,
        users: UserRepository,
        challenges: MfaChallengeRepository,
        tokens: TokenIssuer,
        audit: AuditLogger,
        *,
        max_attempts: int,
    ) -> None:
        self._users = users
        self._challenges = challenges
        self._tokens = tokens
        self._audit = audit
        self._max_attempts = max_attempts

    async def open(
        self, mfa_token: str, purpose: MfaChallengePurpose, *, now: datetime
    ) -> OpenChallenge:
        user_id, challenge_id = self._tokens.decode_mfa_token(mfa_token, now=now)
        challenge = await self._challenges.get(challenge_id)
        if challenge is None or challenge.user_id != user_id or challenge.purpose != purpose:
            raise InvalidMfaTokenError()
        if challenge.consumed_at is not None:
            if challenge.failed_attempts >= self._max_attempts:
                raise MfaLockedError()
            raise InvalidMfaTokenError()
        if challenge.expires_at <= now:
            raise InvalidMfaTokenError()
        user = await self._users.get_by_id(user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise InvalidMfaTokenError()
        return OpenChallenge(challenge=challenge, user=user)

    async def active_user(self, user_id: int) -> UserEntity:
        """Dono da sessão (rotas `/me/mfa/*`): conta ativa ou 404"""
        user = await self._users.get_by_id(user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise UserNotFoundError()
        return user

    async def fail(
        self, opened: OpenChallenge, method: str, ctx: RequestContext, *, now: datetime
    ) -> NoReturn:
        """Registra a falha, audita e levanta o erro certo (código errado ou travado)"""
        updated = await self._challenges.register_failure(
            opened.challenge.id, max_attempts=self._max_attempts, now=now
        )
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.mfa.failed",
                outcome=AuditOutcome.FAILURE,
                actor_id=opened.user.id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="mfa_challenge",
                resource_id=str(opened.challenge.id),
                metadata={"method": method, "failed_attempts": updated.failed_attempts},
            )
        )
        if updated.consumed_at is not None:
            raise MfaLockedError()
        raise InvalidMfaCodeError(max(self._max_attempts - updated.failed_attempts, 0))

    async def consume(self, opened: OpenChallenge, *, now: datetime) -> None:
        # Duas chamadas com o mesmo token e código certo: só a primeira leva a sessão
        if not await self._challenges.consume(opened.challenge.id, now=now):
            raise InvalidMfaTokenError()


class SecondFactor(Protocol):
    """Estratégia de 2º fator: confere o código e o consome (uso único)"""

    method: str

    async def verify(self, user: UserEntity, code: str, *, now: datetime) -> bool: ...


class TotpFactor:
    method = METHOD_TOTP

    def __init__(self, mfa: MfaRepository, cipher: SecretCipher, totp: TotpGenerator) -> None:
        self._mfa = mfa
        self._cipher = cipher
        self._totp = totp

    async def verify(self, user: UserEntity, code: str, *, now: datetime) -> bool:
        mfa = await self._mfa.get(user.id)
        if mfa is None or not mfa.enabled:
            return False
        secret = self._cipher.decrypt(mfa.totp_secret_enc).decode()
        step = self._totp.matching_step(secret, code, now=now)
        if step is None:
            return False
        # Anti-replay: o mesmo passo (ou um anterior) não entra de novo
        return await self._mfa.advance_step(user.id, step=step, now=now)


class EmailCodeFactor:
    method = METHOD_EMAIL

    def __init__(self, codes: VerificationCodeRepository, code_service: VerificationCodeService):
        self._codes = codes
        self._code_service = code_service

    async def verify(self, user: UserEntity, code: str, *, now: datetime) -> bool:
        latest = await self._codes.get_latest_active(user.id, purpose=VerificationPurpose.MFA)
        if latest is None or latest.expires_at <= now:
            return False
        if not self._code_service.verify_code(code, latest.code_hash):
            return False
        return await self._codes.mark_consumed(latest.id, consumed_at=now)


class RecoveryCodeFactor:
    method = METHOD_RECOVERY

    def __init__(self, mfa: MfaRepository, recovery: RecoveryCodeService) -> None:
        self._mfa = mfa
        self._recovery = recovery

    async def verify(self, user: UserEntity, code: str, *, now: datetime) -> bool:
        if len(self._recovery.normalize(code)) != 8:
            return False
        return await self._mfa.consume_recovery_code(
            user.id, code_hash=self._recovery.hash(code), now=now
        )


class StartTotpSetup:
    """Gera o segredo do 1º acesso; repetir troca o segredo enquanto não confirmado"""

    def __init__(
        self,
        guard: ChallengeGuard,
        mfa: MfaRepository,
        cipher: SecretCipher,
        totp: TotpGenerator,
        clock: Clock,
        *,
        issuer: str,
    ) -> None:
        self._guard = guard
        self._mfa = mfa
        self._cipher = cipher
        self._totp = totp
        self._clock = clock
        self._issuer = issuer

    async def execute(self, mfa_token: str) -> TotpSetupResult:
        now = self._clock.now()
        opened = await self._guard.open(mfa_token, MfaChallengePurpose.SETUP, now=now)
        return await self._start(opened.user, now)

    async def execute_for_session(self, user_id: int) -> TotpSetupResult:
        """Quem já tem sessão sem MFA (entrou com MFA_ENFORCED=false) configura pelo `/me`"""
        return await self._start(await self._guard.active_user(user_id), self._clock.now())

    async def _start(self, user: UserEntity, now: datetime) -> TotpSetupResult:
        secret = self._totp.new_secret()
        saved = await self._mfa.save_pending_secret(
            user.id, secret_enc=self._cipher.encrypt(secret.encode()), now=now
        )
        if not saved:
            raise MfaAlreadyEnabledError()
        return TotpSetupResult(
            secret=secret,
            otpauth_uri=self._totp.provisioning_uri(
                secret, account=user.email, issuer=self._issuer
            ),
        )


class ConfirmTotpSetup:
    """Primeiro código certo ativa o TOTP, gera os códigos de recuperação e abre a sessão"""

    def __init__(
        self,
        guard: ChallengeGuard,
        mfa: MfaRepository,
        cipher: SecretCipher,
        totp: TotpGenerator,
        recovery: RecoveryCodeService,
        sessions: SessionIssuer,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        self._guard = guard
        self._mfa = mfa
        self._cipher = cipher
        self._totp = totp
        self._recovery = recovery
        self._sessions = sessions
        self._audit = audit
        self._clock = clock

    async def execute(self, mfa_token: str, code: str, ctx: RequestContext) -> MfaEnabledResult:
        now = self._clock.now()
        opened = await self._guard.open(mfa_token, MfaChallengePurpose.SETUP, now=now)
        user = opened.user
        secret = await self._pending_secret(user)
        step = self._totp.matching_step(secret, code, now=now)
        if step is None:
            await self._guard.fail(opened, METHOD_TOTP, ctx, now=now)

        await self._guard.consume(opened, now=now)
        recovery_codes = await self._activate(user, step, ctx, now)
        tokens = await self._sessions.issue(user, ctx, now=now, mfa_method=METHOD_TOTP)
        return MfaEnabledResult(tokens=tokens, recovery_codes=recovery_codes)

    async def execute_for_session(
        self, user_id: int, code: str, ctx: RequestContext
    ) -> tuple[str, ...]:
        """Ativa para quem já tem sessão; devolve só os códigos de recuperação"""
        now = self._clock.now()
        user = await self._guard.active_user(user_id)
        secret = await self._pending_secret(user)
        step = self._totp.matching_step(secret, code, now=now)
        if step is None:
            # Sem desafio para travar: quem chama já tem a sessão e acabou de receber o segredo
            await self._audit.record(
                AuditEvent(
                    occurred_at=now,
                    service="auth",
                    action="auth.mfa.failed",
                    outcome=AuditOutcome.FAILURE,
                    actor_id=user.id,
                    actor_ip=ctx.actor_ip_address,
                    request_id=ctx.request_uuid,
                    resource_type="user",
                    resource_id=str(user.id),
                    metadata={"method": METHOD_TOTP, "stage": "setup"},
                )
            )
            raise InvalidMfaCodeError(None)
        return await self._activate(user, step, ctx, now)

    async def _pending_secret(self, user: UserEntity) -> str:
        mfa = await self._mfa.get(user.id)
        if mfa is None:
            raise MfaSetupNotStartedError()
        if mfa.enabled:
            raise MfaAlreadyEnabledError()
        return self._cipher.decrypt(mfa.totp_secret_enc).decode()

    async def _activate(
        self, user: UserEntity, step: int, ctx: RequestContext, now: datetime
    ) -> tuple[str, ...]:
        recovery_codes = self._recovery.generate()
        enabled = await self._mfa.enable(
            user.id,
            last_step=step,
            recovery_code_hashes=[self._recovery.hash(c) for c in recovery_codes],
            now=now,
        )
        if not enabled:
            raise MfaAlreadyEnabledError()
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.mfa.enabled",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="user",
                resource_id=str(user.id),
                metadata={"method": METHOD_TOTP, "recovery_codes": len(recovery_codes)},
            )
        )
        return recovery_codes


class SendMfaEmailCode:
    """Código de 6 dígitos por e-mail como alternativa ao app (cooldown e limite por hora)"""

    def __init__(
        self,
        guard: ChallengeGuard,
        codes: VerificationCodeRepository,
        code_service: VerificationCodeService,
        notifier: Notifier,
        audit: AuditLogger,
        clock: Clock,
        *,
        cooldown_seconds: int,
        max_per_hour: int,
    ) -> None:
        self._guard = guard
        self._codes = codes
        self._code_service = code_service
        self._notifier = notifier
        self._audit = audit
        self._clock = clock
        self._cooldown_seconds = cooldown_seconds
        self._max_per_hour = max_per_hour

    async def execute(self, mfa_token: str, ctx: RequestContext) -> None:
        now = self._clock.now()
        opened = await self._guard.open(mfa_token, MfaChallengePurpose.VERIFY, now=now)
        user = opened.user

        latest = await self._codes.get_latest_for_user(user.id, purpose=VerificationPurpose.MFA)
        elapsed = (now - latest.created_at).total_seconds() if latest is not None else None
        if elapsed is not None and elapsed < self._cooldown_seconds:
            # O código anterior ainda vale; responde 202 sem mandar outro
            return
        sent_last_hour = await self._codes.count_created_since(
            user.id, since=now - timedelta(hours=1), purpose=VerificationPurpose.MFA
        )
        if sent_last_hour >= self._max_per_hour:
            return

        raw_code = self._code_service.generate_code()
        record = await self._codes.create_and_invalidate_previous(
            user_id=user.id,
            code_hash=self._code_service.hash_code(raw_code),
            expires_at=self._code_service.compute_expiry(now),
            now=now,
            purpose=VerificationPurpose.MFA,
        )
        await self._notifier.send(
            NotificationRequest(
                template=NotificationTemplate.MFA_CODE.value,
                to=user.email,
                data={
                    "name": user.name,
                    "code": raw_code,
                    "expires_in_minutes": self._code_service.ttl_minutes,
                },
                idempotency_key=f"mfa_code:{record.id}",
            )
        )
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.mfa.email_code_sent",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="mfa_challenge",
                resource_id=str(opened.challenge.id),
            )
        )


class VerifyMfa:
    """Segunda etapa do login: o fator escolhido confere e a sessão é emitida"""

    def __init__(
        self,
        guard: ChallengeGuard,
        factors: list[SecondFactor],
        sessions: SessionIssuer,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        self._guard = guard
        self._factors = {f.method: f for f in factors}
        self._sessions = sessions
        self._audit = audit
        self._clock = clock

    @property
    def methods(self) -> tuple[str, ...]:
        return tuple(self._factors)

    async def execute(
        self, mfa_token: str, method: str, code: str, ctx: RequestContext
    ) -> TokenPairResult:
        now = self._clock.now()
        opened = await self._guard.open(mfa_token, MfaChallengePurpose.VERIFY, now=now)
        factor = self._factors[method]
        if not await factor.verify(opened.user, code, now=now):
            await self._guard.fail(opened, method, ctx, now=now)

        await self._guard.consume(opened, now=now)
        user = opened.user
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.mfa.succeeded",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="mfa_challenge",
                resource_id=str(opened.challenge.id),
                metadata={"method": method},
            )
        )
        if method == METHOD_RECOVERY:
            await self._audit.record(
                AuditEvent(
                    occurred_at=now,
                    service="auth",
                    action="auth.mfa.recovery_code_used",
                    outcome=AuditOutcome.SUCCESS,
                    actor_id=user.id,
                    actor_ip=ctx.actor_ip_address,
                    request_id=ctx.request_uuid,
                    resource_type="user",
                    resource_id=str(user.id),
                )
            )
        return await self._sessions.issue(user, ctx, now=now, mfa_method=method)
