"""Composition Root do serviço de Autenticação

Monta os casos de uso injetando implementações concretas (`adapters`) nas portas
abstratas (`ports`). Os testes podem substituir qualquer dependência via
`app.state` ou `app.dependency_overrides` sem alterar uma única linha de regra de negócio.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from auth_service.adapters.clock import SystemClock
from auth_service.adapters.password_hasher import Argon2PasswordHasher
from auth_service.adapters.repositories import (
    SqlAlchemyMfaChallengeRepository,
    SqlAlchemyMfaRepository,
    SqlAlchemyOabRegistrationRepository,
    SqlAlchemyOrganizationRepository,
    SqlAlchemyPasswordResetTokenRepository,
    SqlAlchemyRefreshTokenRepository,
    SqlAlchemyUserRepository,
    SqlAlchemyVerificationCodeRepository,
)
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.config import Settings
from auth_service.domain.entities import RequestContext
from auth_service.domain.password_policy import PasswordPolicy
from auth_service.domain.recovery_code import RecoveryCodeService
from auth_service.domain.reset_token import ResetTokenService
from auth_service.domain.verification_code import VerificationCodeService
from auth_service.ports import (
    Clock,
    CpfProtector,
    MfaChallengeRepository,
    MfaRepository,
    OabRegistrationRepository,
    OrganizationRepository,
    PasswordHasher,
    PasswordResetTokenRepository,
    RefreshTokenRepository,
    SecretCipher,
    TokenIssuer,
    TotpGenerator,
    UserRepository,
    VerificationCodeRepository,
)
from auth_service.use_cases import (
    AddOabRegistration,
    AuthenticateUser,
    ChangePassword,
    GetProfile,
    ListOabRegistrations,
    LogoutUser,
    RefreshSession,
    RegisterUser,
    RequestPasswordReset,
    ResendVerificationCode,
    ResetPassword,
    SwitchContext,
    UpdateProfile,
    VerifyEmail,
)
from auth_service.use_cases.mfa import (
    ChallengeGuard,
    ConfirmTotpSetup,
    EmailCodeFactor,
    MfaGate,
    RecoveryCodeFactor,
    SecondFactor,
    SendMfaEmailCode,
    SessionIssuer,
    StartTotpSetup,
    TotpFactor,
    VerifyMfa,
)
from auth_service.use_cases.organizations import (
    AddMember,
    ChangeMemberRole,
    CreateOrganization,
    LeaveOrganization,
    ListMembers,
    ListMyOrganizations,
    RemoveMember,
)
from veriditi_common.audit import AuditLoggerDep, get_audit_logger
from veriditi_common.middleware import client_ip, current_request_id
from veriditi_common.notifications import NotifierDep, get_notifier
from veriditi_common.security import CurrentUserDep, get_current_user


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """O Database vive em app.state (criado no lifespan) para os testes poderem trocá-lo"""
    async for session in request.app.state.db.session():
        yield session


def get_clock(request: Request) -> Clock:
    clock: Clock | None = getattr(request.app.state, "clock", None)
    return clock if clock is not None else SystemClock()


def get_password_hasher(request: Request) -> PasswordHasher:
    hasher: PasswordHasher = request.app.state.password_hasher
    return hasher


def get_password_policy(request: Request) -> PasswordPolicy:
    policy: PasswordPolicy | None = getattr(request.app.state, "password_policy", None)
    return policy if policy is not None else PasswordPolicy()


def get_verification_code_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> VerificationCodeService:
    return VerificationCodeService(
        pepper=settings.pepper,
        ttl_minutes=settings.verification_code_ttl_minutes,
        max_attempts=settings.verification_max_attempts,
    )


def get_reset_token_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ResetTokenService:
    return ResetTokenService(ttl_minutes=settings.password_reset_ttl_minutes)


def get_token_issuer(request: Request) -> TokenIssuer:
    issuer: TokenIssuer = request.app.state.token_issuer
    return issuer


def get_cpf_protector(request: Request) -> CpfProtector:
    protector: CpfProtector = request.app.state.cpf_protector
    return protector


def get_secret_cipher(request: Request) -> SecretCipher:
    cipher: SecretCipher = request.app.state.secret_cipher
    return cipher


def get_totp(request: Request) -> TotpGenerator:
    totp: TotpGenerator = request.app.state.totp
    return totp


def get_recovery_code_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RecoveryCodeService:
    return RecoveryCodeService(pepper=settings.pepper)


def get_request_context(request: Request) -> RequestContext:
    raw_ua = request.headers.get("user-agent")
    user_agent = raw_ua.strip()[:255] if raw_ua and raw_ua.strip() else None
    return RequestContext(
        request_id=current_request_id(),
        actor_ip=client_ip(request),
        user_agent=user_agent,
    )


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
ClockDep = Annotated[Clock, Depends(get_clock)]
PasswordHasherDep = Annotated[PasswordHasher, Depends(get_password_hasher)]
PasswordPolicyDep = Annotated[PasswordPolicy, Depends(get_password_policy)]
CodeServiceDep = Annotated[VerificationCodeService, Depends(get_verification_code_service)]
ResetTokenServiceDep = Annotated[ResetTokenService, Depends(get_reset_token_service)]
TokenIssuerDep = Annotated[TokenIssuer, Depends(get_token_issuer)]
CpfProtectorDep = Annotated[CpfProtector, Depends(get_cpf_protector)]
RequestContextDep = Annotated[RequestContext, Depends(get_request_context)]
SecretCipherDep = Annotated[SecretCipher, Depends(get_secret_cipher)]
TotpDep = Annotated[TotpGenerator, Depends(get_totp)]
RecoveryCodeServiceDep = Annotated[RecoveryCodeService, Depends(get_recovery_code_service)]


def get_user_repository(session: SessionDep) -> UserRepository:
    return SqlAlchemyUserRepository(session)


def get_verification_code_repository(session: SessionDep) -> VerificationCodeRepository:
    return SqlAlchemyVerificationCodeRepository(session)


def get_refresh_token_repository(session: SessionDep) -> RefreshTokenRepository:
    return SqlAlchemyRefreshTokenRepository(session)


def get_password_reset_token_repository(session: SessionDep) -> PasswordResetTokenRepository:
    return SqlAlchemyPasswordResetTokenRepository(session)


def get_mfa_repository(session: SessionDep) -> MfaRepository:
    return SqlAlchemyMfaRepository(session)


def get_mfa_challenge_repository(session: SessionDep) -> MfaChallengeRepository:
    return SqlAlchemyMfaChallengeRepository(session)


def get_oab_registration_repository(session: SessionDep) -> OabRegistrationRepository:
    return SqlAlchemyOabRegistrationRepository(session)


def get_organization_repository(session: SessionDep) -> OrganizationRepository:
    return SqlAlchemyOrganizationRepository(session)


UserRepoDep = Annotated[UserRepository, Depends(get_user_repository)]
MfaRepoDep = Annotated[MfaRepository, Depends(get_mfa_repository)]
ChallengeRepoDep = Annotated[MfaChallengeRepository, Depends(get_mfa_challenge_repository)]
OabRepoDep = Annotated[OabRegistrationRepository, Depends(get_oab_registration_repository)]
OrgRepoDep = Annotated[OrganizationRepository, Depends(get_organization_repository)]
CodeRepoDep = Annotated[VerificationCodeRepository, Depends(get_verification_code_repository)]
RefreshRepoDep = Annotated[RefreshTokenRepository, Depends(get_refresh_token_repository)]
ResetRepoDep = Annotated[PasswordResetTokenRepository, Depends(get_password_reset_token_repository)]


def get_register_user_use_case(
    users: UserRepoDep,
    codes: CodeRepoDep,
    hasher: PasswordHasherDep,
    code_service: CodeServiceDep,
    password_policy: PasswordPolicyDep,
    notifier: NotifierDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    cpf_protector: CpfProtectorDep,
    oab_registrations: OabRepoDep,
    orgs: OrgRepoDep,
) -> RegisterUser:
    return RegisterUser(
        users=users,
        codes=codes,
        hasher=hasher,
        code_service=code_service,
        password_policy=password_policy,
        notifier=notifier,
        audit=audit,
        clock=clock,
        cpf_protector=cpf_protector,
        oab_registrations=oab_registrations,
        orgs=orgs,
    )


def get_verify_email_use_case(
    users: UserRepoDep,
    codes: CodeRepoDep,
    code_service: CodeServiceDep,
    notifier: NotifierDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> VerifyEmail:
    return VerifyEmail(
        users=users,
        codes=codes,
        code_service=code_service,
        notifier=notifier,
        audit=audit,
        clock=clock,
    )


def get_resend_code_use_case(
    users: UserRepoDep,
    codes: CodeRepoDep,
    code_service: CodeServiceDep,
    notifier: NotifierDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> ResendVerificationCode:
    return ResendVerificationCode(
        users=users,
        codes=codes,
        code_service=code_service,
        notifier=notifier,
        audit=audit,
        clock=clock,
        cooldown_seconds=settings.verification_resend_cooldown_seconds,
        max_resends_per_hour=settings.verification_max_resends_per_hour,
    )


def get_session_issuer(
    refresh_tokens: RefreshRepoDep, tokens: TokenIssuerDep, audit: AuditLoggerDep, orgs: OrgRepoDep
) -> SessionIssuer:
    return SessionIssuer(refresh_tokens=refresh_tokens, tokens=tokens, audit=audit, orgs=orgs)


def get_mfa_gate(
    mfa: MfaRepoDep, challenges: ChallengeRepoDep, tokens: TokenIssuerDep, settings: SettingsDep
) -> MfaGate:
    return MfaGate(
        mfa,
        challenges,
        tokens,
        enforced=settings.mfa_enforced,
        token_ttl_seconds=settings.mfa_token_ttl_seconds,
    )


def get_challenge_guard(
    users: UserRepoDep,
    challenges: ChallengeRepoDep,
    tokens: TokenIssuerDep,
    audit: AuditLoggerDep,
    settings: SettingsDep,
) -> ChallengeGuard:
    return ChallengeGuard(users, challenges, tokens, audit, max_attempts=settings.mfa_max_attempts)


SessionIssuerDep = Annotated[SessionIssuer, Depends(get_session_issuer)]
MfaGateDep = Annotated[MfaGate, Depends(get_mfa_gate)]
ChallengeGuardDep = Annotated[ChallengeGuard, Depends(get_challenge_guard)]


def get_authenticate_user_use_case(
    users: UserRepoDep,
    hasher: PasswordHasherDep,
    mfa_gate: MfaGateDep,
    sessions: SessionIssuerDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> AuthenticateUser:
    return AuthenticateUser(
        users=users,
        hasher=hasher,
        mfa_gate=mfa_gate,
        sessions=sessions,
        audit=audit,
        clock=clock,
    )


def get_start_totp_setup_use_case(
    guard: ChallengeGuardDep,
    mfa: MfaRepoDep,
    cipher: SecretCipherDep,
    totp: TotpDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> StartTotpSetup:
    return StartTotpSetup(guard, mfa, cipher, totp, clock, issuer=settings.totp_issuer)


def get_confirm_totp_setup_use_case(
    guard: ChallengeGuardDep,
    mfa: MfaRepoDep,
    cipher: SecretCipherDep,
    totp: TotpDep,
    recovery: RecoveryCodeServiceDep,
    sessions: SessionIssuerDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> ConfirmTotpSetup:
    return ConfirmTotpSetup(guard, mfa, cipher, totp, recovery, sessions, audit, clock)


def get_send_mfa_email_code_use_case(
    guard: ChallengeGuardDep,
    codes: CodeRepoDep,
    code_service: CodeServiceDep,
    notifier: NotifierDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> SendMfaEmailCode:
    return SendMfaEmailCode(
        guard,
        codes,
        code_service,
        notifier,
        audit,
        clock,
        cooldown_seconds=settings.verification_resend_cooldown_seconds,
        max_per_hour=settings.verification_max_resends_per_hour,
    )


def get_verify_mfa_use_case(
    guard: ChallengeGuardDep,
    mfa: MfaRepoDep,
    cipher: SecretCipherDep,
    totp: TotpDep,
    codes: CodeRepoDep,
    code_service: CodeServiceDep,
    recovery: RecoveryCodeServiceDep,
    sessions: SessionIssuerDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> VerifyMfa:
    factors: list[SecondFactor] = [
        TotpFactor(mfa, cipher, totp),
        EmailCodeFactor(codes, code_service),
        RecoveryCodeFactor(mfa, recovery),
    ]
    return VerifyMfa(guard, factors, sessions, audit, clock)


def get_refresh_session_use_case(
    users: UserRepoDep,
    refresh_tokens: RefreshRepoDep,
    tokens: TokenIssuerDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    orgs: OrgRepoDep,
) -> RefreshSession:
    return RefreshSession(
        users=users,
        refresh_tokens=refresh_tokens,
        tokens=tokens,
        audit=audit,
        clock=clock,
        orgs=orgs,
    )


def get_switch_context_use_case(
    users: UserRepoDep,
    refresh_tokens: RefreshRepoDep,
    orgs: OrgRepoDep,
    tokens: TokenIssuerDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> SwitchContext:
    return SwitchContext(
        users=users,
        refresh_tokens=refresh_tokens,
        orgs=orgs,
        tokens=tokens,
        audit=audit,
        clock=clock,
    )


def get_logout_user_use_case(
    refresh_tokens: RefreshRepoDep,
    tokens: TokenIssuerDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> LogoutUser:
    return LogoutUser(
        refresh_tokens=refresh_tokens,
        tokens=tokens,
        audit=audit,
        clock=clock,
    )


def get_profile_use_case(
    users: UserRepoDep,
    cpf_protector: CpfProtectorDep,
    mfa: MfaRepoDep,
    oab_registrations: OabRepoDep,
    orgs: OrgRepoDep,
) -> GetProfile:
    return GetProfile(
        users=users,
        cpf_protector=cpf_protector,
        mfa=mfa,
        oab_registrations=oab_registrations,
        orgs=orgs,
    )


def get_update_profile_use_case(
    users: UserRepoDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    cpf_protector: CpfProtectorDep,
    mfa: MfaRepoDep,
    oab_registrations: OabRepoDep,
    orgs: OrgRepoDep,
) -> UpdateProfile:
    return UpdateProfile(
        users=users,
        audit=audit,
        clock=clock,
        cpf_protector=cpf_protector,
        mfa=mfa,
        oab_registrations=oab_registrations,
        orgs=orgs,
    )


def get_list_oab_registrations_use_case(oab_registrations: OabRepoDep) -> ListOabRegistrations:
    return ListOabRegistrations(registrations=oab_registrations)


def get_add_oab_registration_use_case(
    users: UserRepoDep,
    oab_registrations: OabRepoDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> AddOabRegistration:
    return AddOabRegistration(
        users=users, registrations=oab_registrations, audit=audit, clock=clock
    )


def get_create_organization_use_case(
    orgs: OrgRepoDep, audit: AuditLoggerDep, clock: ClockDep
) -> CreateOrganization:
    return CreateOrganization(orgs=orgs, audit=audit, clock=clock)


def get_list_my_organizations_use_case(orgs: OrgRepoDep) -> ListMyOrganizations:
    return ListMyOrganizations(orgs=orgs)


def get_list_members_use_case(orgs: OrgRepoDep) -> ListMembers:
    return ListMembers(orgs=orgs)


def get_add_member_use_case(
    orgs: OrgRepoDep, users: UserRepoDep, audit: AuditLoggerDep, clock: ClockDep
) -> AddMember:
    return AddMember(orgs=orgs, users=users, audit=audit, clock=clock)


def get_change_member_role_use_case(
    orgs: OrgRepoDep, audit: AuditLoggerDep, clock: ClockDep
) -> ChangeMemberRole:
    return ChangeMemberRole(orgs=orgs, audit=audit, clock=clock)


def get_remove_member_use_case(
    orgs: OrgRepoDep, refresh_tokens: RefreshRepoDep, audit: AuditLoggerDep, clock: ClockDep
) -> RemoveMember:
    return RemoveMember(orgs=orgs, refresh_tokens=refresh_tokens, audit=audit, clock=clock)


def get_leave_organization_use_case(
    orgs: OrgRepoDep, refresh_tokens: RefreshRepoDep, audit: AuditLoggerDep, clock: ClockDep
) -> LeaveOrganization:
    return LeaveOrganization(orgs=orgs, refresh_tokens=refresh_tokens, audit=audit, clock=clock)


def get_change_password_use_case(
    users: UserRepoDep,
    refresh_tokens: RefreshRepoDep,
    hasher: PasswordHasherDep,
    password_policy: PasswordPolicyDep,
    tokens: TokenIssuerDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> ChangePassword:
    return ChangePassword(
        users=users,
        refresh_tokens=refresh_tokens,
        hasher=hasher,
        password_policy=password_policy,
        tokens=tokens,
        audit=audit,
        clock=clock,
    )


def get_request_password_reset_use_case(
    users: UserRepoDep,
    reset_tokens: ResetRepoDep,
    token_service: ResetTokenServiceDep,
    notifier: NotifierDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> RequestPasswordReset:
    return RequestPasswordReset(
        users=users,
        reset_tokens=reset_tokens,
        token_service=token_service,
        notifier=notifier,
        audit=audit,
        clock=clock,
    )


def get_reset_password_use_case(
    users: UserRepoDep,
    reset_tokens: ResetRepoDep,
    refresh_tokens: RefreshRepoDep,
    token_service: ResetTokenServiceDep,
    hasher: PasswordHasherDep,
    password_policy: PasswordPolicyDep,
    notifier: NotifierDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
) -> ResetPassword:
    return ResetPassword(
        users=users,
        reset_tokens=reset_tokens,
        refresh_tokens=refresh_tokens,
        token_service=token_service,
        hasher=hasher,
        password_policy=password_policy,
        notifier=notifier,
        audit=audit,
        clock=clock,
    )


__all__ = [
    "Argon2PasswordHasher",
    "AuditLoggerDep",
    "ClockDep",
    "CodeRepoDep",
    "CodeServiceDep",
    "CpfProtectorDep",
    "CurrentUserDep",
    "NotifierDep",
    "OabRepoDep",
    "PasswordHasherDep",
    "PasswordPolicyDep",
    "PyJwtTokenIssuer",
    "RefreshRepoDep",
    "RequestContextDep",
    "ResetRepoDep",
    "ResetTokenServiceDep",
    "SessionDep",
    "SettingsDep",
    "TokenIssuerDep",
    "UserRepoDep",
    "get_add_oab_registration_use_case",
    "get_audit_logger",
    "get_authenticate_user_use_case",
    "get_change_password_use_case",
    "get_clock",
    "get_cpf_protector",
    "get_current_user",
    "get_list_oab_registrations_use_case",
    "get_logout_user_use_case",
    "get_oab_registration_repository",
    "get_notifier",
    "get_profile_use_case",
    "get_refresh_session_use_case",
    "get_register_user_use_case",
    "get_request_context",
    "get_request_password_reset_use_case",
    "get_resend_code_use_case",
    "get_reset_password_use_case",
    "get_session",
    "get_switch_context_use_case",
    "get_update_profile_use_case",
    "get_verify_email_use_case",
]
