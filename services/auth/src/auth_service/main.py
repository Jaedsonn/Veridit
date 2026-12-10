"""App factory e mapeamento centralizado de exceções de domínio para HTTP"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from auth_service.adapters.clock import SystemClock
from auth_service.adapters.cpf_protector import AesGcmCpfProtector
from auth_service.adapters.password_hasher import Argon2PasswordHasher
from auth_service.adapters.secret_cipher import FernetSecretCipher
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.adapters.totp import PyOtpTotp
from auth_service.api.auth import router as auth_router
from auth_service.api.mfa import router as mfa_router
from auth_service.api.mfa import session_router as mfa_session_router
from auth_service.api.organizations import router as organizations_router
from auth_service.api.profile import router as profile_router
from auth_service.config import Settings, get_settings
from auth_service.dependencies import get_session
from auth_service.domain.errors import (
    AccountBlockedError,
    AlreadyMemberError,
    AlreadyRegisteredError,
    CnpjAlreadyRegisteredError,
    DomainError,
    EmailNotVerifiedError,
    ForbiddenError,
    InvalidCredentialsError,
    InvalidCurrentPasswordError,
    InvalidFieldError,
    InvalidMfaCodeError,
    InvalidMfaTokenError,
    InvalidRefreshTokenError,
    InvalidResetTokenError,
    InvalidVerificationCodeError,
    LastAdminError,
    MemberNotFoundError,
    MfaAlreadyEnabledError,
    MfaLockedError,
    MfaSetupNotStartedError,
    NotAMemberError,
    OabRegistrationConflictError,
    OrganizationNotFoundError,
    PersonalOrganizationError,
    RefreshTokenReuseDetectedError,
    TransientConflictError,
    UserNotFoundError,
    VerificationCodeExpiredError,
    VerificationCodeTooManyAttemptsError,
    WeakPasswordError,
)
from auth_service.domain.password_policy import PasswordPolicy
from auth_service.models import OUTBOX
from auth_service.ports import (
    Clock,
    CpfProtector,
    PasswordHasher,
    SecretCipher,
    TokenIssuer,
    TotpGenerator,
)
from veriditi_common.audit import AuditLogger, HttpAuditLogger
from veriditi_common.db import Database
from veriditi_common.errors import install_error_handlers
from veriditi_common.health import build_health_router
from veriditi_common.logging import configure_logging
from veriditi_common.middleware import RequestContextMiddleware
from veriditi_common.notifications import HttpNotifier, Notifier
from veriditi_common.outbox import compose_events
from veriditi_common.security import install_internal_auth


def _register_exception_handlers(app: FastAPI) -> None:
    """Converte erros de domínio puros em respostas HTTP padronizadas"""

    # Um só ponto para o 409 por campo: a #61 troca aqui pela resposta uniforme
    @app.exception_handler(AlreadyRegisteredError)
    async def handle_already_registered(
        _request: Request, exc: AlreadyRegisteredError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": {"code": exc.code, "message": exc.message, "field": exc.field}},
        )

    # 409 das inscrições na OAB (#64): só o código, nunca a outra conta
    @app.exception_handler(OabRegistrationConflictError)
    async def handle_oab_conflict(
        _request: Request, exc: OabRegistrationConflictError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(InvalidFieldError)
    async def handle_invalid_field(_request: Request, exc: InvalidFieldError) -> JSONResponse:
        field = exc.field or "body"
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": [
                    {"loc": ["body", *field.split(".")], "msg": exc.message, "type": exc.code}
                ]
            },
        )

    @app.exception_handler(WeakPasswordError)
    async def handle_validation_domain_error(
        _request: Request, exc: WeakPasswordError
    ) -> JSONResponse:
        field = exc.field or "password"
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": [
                    {
                        "loc": ["body", field],
                        "msg": exc.message,
                        "type": "value_error",
                    }
                ]
            },
        )

    @app.exception_handler(InvalidVerificationCodeError)
    async def handle_invalid_code(
        _request: Request, exc: InvalidVerificationCodeError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={
                "detail": {
                    "code": exc.code,
                    "message": exc.message,
                    "attempts_remaining": exc.attempts_remaining,
                }
            },
        )

    @app.exception_handler(InvalidMfaCodeError)
    async def handle_invalid_mfa_code(_request: Request, exc: InvalidMfaCodeError) -> JSONResponse:
        detail: dict[str, object] = {"code": exc.code, "message": exc.message}
        if exc.attempts_remaining is not None:
            detail["attempts_remaining"] = exc.attempts_remaining
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": detail})

    @app.exception_handler(MfaAlreadyEnabledError)
    @app.exception_handler(AlreadyMemberError)
    @app.exception_handler(LastAdminError)
    @app.exception_handler(PersonalOrganizationError)
    @app.exception_handler(CnpjAlreadyRegisteredError)
    async def handle_conflict(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(MfaSetupNotStartedError)
    @app.exception_handler(VerificationCodeExpiredError)
    @app.exception_handler(VerificationCodeTooManyAttemptsError)
    @app.exception_handler(InvalidCurrentPasswordError)
    @app.exception_handler(InvalidResetTokenError)
    async def handle_bad_request_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(InvalidCredentialsError)
    @app.exception_handler(InvalidMfaTokenError)
    @app.exception_handler(MfaLockedError)
    @app.exception_handler(InvalidRefreshTokenError)
    @app.exception_handler(RefreshTokenReuseDetectedError)
    async def handle_unauthorized_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(EmailNotVerifiedError)
    @app.exception_handler(AccountBlockedError)
    async def handle_forbidden_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={
                "code": exc.code,
                "detail": {"code": exc.code, "message": exc.message},
            },
        )

    @app.exception_handler(UserNotFoundError)
    @app.exception_handler(OrganizationNotFoundError)
    @app.exception_handler(MemberNotFoundError)
    async def handle_not_found(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(ForbiddenError)
    @app.exception_handler(NotAMemberError)
    async def handle_forbidden_membership(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(TransientConflictError)
    async def handle_try_again(_request: Request, exc: TransientConflictError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": {"code": exc.code, "message": exc.message}},
            headers={"Retry-After": "1"},
        )


def _build_cpf_protector(settings: Settings) -> CpfProtector:
    encryption_key, hmac_key = settings.resolved_cpf_keys()
    return AesGcmCpfProtector(encryption_key=encryption_key, hmac_key=hmac_key)


def create_app(
    settings: Settings | None = None,
    db: Database | None = None,
    audit_logger: AuditLogger | None = None,
    notifier: Notifier | None = None,
    *,
    clock: Clock | None = None,
    password_hasher: PasswordHasher | None = None,
    token_issuer: TokenIssuer | None = None,
    cpf_protector: CpfProtector | None = None,
    secret_cipher: SecretCipher | None = None,
    totp: TotpGenerator | None = None,
) -> FastAPI:
    """App factory do serviço de Autenticação (`auth-service`)"""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.service_name, level=resolved_settings.log_level)

    # Fail-fast: valida segredos obrigatórios antes de aceitar tráfego
    token = resolved_settings.internal_token
    _ = resolved_settings.pepper
    resolved_token_issuer = token_issuer or PyJwtTokenIssuer(
        private_key_pem=resolved_settings.resolved_jwt_private_key(),
        public_key_pem=resolved_settings.resolved_jwt_public_key(),
        issuer=resolved_settings.jwt_issuer,
        audience=resolved_settings.jwt_audience,
        access_ttl_seconds=resolved_settings.access_token_ttl_seconds,
        refresh_ttl_days=resolved_settings.refresh_token_ttl_days,
        mfa_audience=resolved_settings.mfa_audience,
        mfa_ttl_seconds=resolved_settings.mfa_token_ttl_seconds,
    )
    resolved_cpf_protector = cpf_protector or _build_cpf_protector(resolved_settings)
    resolved_secret_cipher = secret_cipher or FernetSecretCipher(
        resolved_settings.resolved_mfa_key()
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = resolved_settings
        app.state.db = db or Database(resolved_settings.database_url, echo=resolved_settings.debug)
        app.state.clock = clock or SystemClock()
        app.state.password_policy = PasswordPolicy()
        app.state.password_hasher = password_hasher or Argon2PasswordHasher()
        app.state.token_issuer = resolved_token_issuer
        app.state.cpf_protector = resolved_cpf_protector
        app.state.secret_cipher = resolved_secret_cipher
        app.state.totp = totp or PyOtpTotp()

        app.state.http = httpx.AsyncClient()
        events = compose_events(
            transport=resolved_settings.events_transport,
            redis_url=resolved_settings.redis_url,
            db=app.state.db,
            table=OUTBOX,
            service="auth",
            http_audit=HttpAuditLogger(app.state.http, resolved_settings.monitoring_url, token),
            http_notifier=HttpNotifier(app.state.http, resolved_settings.notification_url, token),
            injected_audit=audit_logger,
            injected_notifier=notifier,
        )
        app.state.audit_logger = events.audit
        app.state.notifier = events.notifier
        try:
            yield
        finally:
            await events.stop()
            await app.state.http.aclose()
            await app.state.db.dispose()

    app = FastAPI(title=f"{resolved_settings.service_name} service", lifespan=lifespan)
    install_error_handlers(app)
    install_internal_auth(app, token)
    _register_exception_handlers(app)
    app.include_router(build_health_router(get_session))
    app.include_router(auth_router)
    app.include_router(mfa_router)
    app.include_router(mfa_session_router)
    app.include_router(profile_router)
    app.include_router(organizations_router)
    # Último add_middleware para envolver toda a pilha e drenar tarefas adiadas no finally
    app.add_middleware(RequestContextMiddleware)
    return app
