"""Autenticação das chamadas internas: token compartilhado e usuário injetado pelo gateway"""

import hmac
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Final, TypeGuard

from fastapi import APIRouter, Depends, FastAPI, Header, Request
from pydantic import SecretStr

from veriditi_common.errors import ForbiddenError, UnauthorizedError
from veriditi_common.logging import get_logger
from veriditi_common.tenancy import (
    InvalidTenantContext,
    Permission,
    Role,
    TenantContext,
    build_tenant_context,
    has_permission,
)

INTERNAL_TOKEN_HEADER: Final = "X-Internal-Token"
USER_ID_HEADER: Final = "X-User-Id"
USER_EMAIL_HEADER: Final = "X-User-Email"
SESSION_ID_HEADER: Final = "X-Session-Id"
TENANT_ID_HEADER: Final = "X-Tenant-Id"
TENANT_ROLE_HEADER: Final = "X-Tenant-Role"
# O gateway (#11) remove estes headers do cliente e injeta os próprios
INTERNAL_HEADERS: Final[frozenset[str]] = frozenset(
    h.lower()
    for h in (
        INTERNAL_TOKEN_HEADER,
        USER_ID_HEADER,
        USER_EMAIL_HEADER,
        SESSION_ID_HEADER,
        TENANT_ID_HEADER,
        TENANT_ROLE_HEADER,
    )
)

_USER_ID: Final = re.compile(r"[1-9][0-9]{0,18}")
_MAX_BIGINT: Final = 2**63 - 1
_MAX_EMAIL_LENGTH: Final = 255

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CurrentUser:
    id: int
    email: str
    session_id: str | None
    tenant_id: int
    role: Role

    @property
    def tenant(self) -> TenantContext:
        return TenantContext(tenant_id=self.tenant_id, role=self.role)


def install_internal_auth(app: FastAPI, token: SecretStr) -> None:
    if not token.get_secret_value():
        raise ValueError("Token interno vazio")
    app.state.internal_api_token = token


async def require_internal_token(
    request: Request,
    x_internal_token: Annotated[str | None, Header(alias=INTERNAL_TOKEN_HEADER)] = None,
) -> None:
    """Fail closed: sem install_internal_auth a rota responde 500, nunca libera"""
    expected: SecretStr | None = getattr(request.app.state, "internal_api_token", None)
    if expected is None:
        raise RuntimeError("install_internal_auth não foi chamado no create_app")
    if not x_internal_token:
        log.warning("internal_token_rejected", reason="missing")
        raise UnauthorizedError()
    # Em bytes: compare_digest com str não ASCII levanta TypeError (500)
    if not hmac.compare_digest(x_internal_token.encode(), expected.get_secret_value().encode()):
        log.warning("internal_token_rejected", reason="invalid")
        raise UnauthorizedError()


async def get_current_user(
    _token: Annotated[None, Depends(require_internal_token)],
    user_id: Annotated[str | None, Header(alias=USER_ID_HEADER)] = None,
    email: Annotated[str | None, Header(alias=USER_EMAIL_HEADER)] = None,
    session_id: Annotated[str | None, Header(alias=SESSION_ID_HEADER)] = None,
    tenant_id: Annotated[str | None, Header(alias=TENANT_ID_HEADER)] = None,
    tenant_role: Annotated[str | None, Header(alias=TENANT_ROLE_HEADER)] = None,
) -> CurrentUser:
    """Só confia nos headers de usuário e de tenant quando o token prova que vieram do gateway"""
    if not _is_bigint_id(user_id):
        raise UnauthorizedError()
    if not email or len(email) > _MAX_EMAIL_LENGTH:
        raise UnauthorizedError()
    sid: str | None = None
    if session_id:
        try:
            sid = str(uuid.UUID(session_id))
        except ValueError:
            raise UnauthorizedError() from None
    tenant = _tenant_context(int(user_id), tenant_id, tenant_role)
    return CurrentUser(
        id=int(user_id), email=email, session_id=sid, tenant_id=tenant.tenant_id, role=tenant.role
    )


def _is_bigint_id(value: str | None) -> TypeGuard[str]:
    return value is not None and bool(_USER_ID.fullmatch(value)) and int(value) <= _MAX_BIGINT


def _tenant_context(user_id: int, tenant_id: str | None, role: str | None) -> TenantContext:
    """Os dois ausentes = o gateway não injetou (token sem `tid`): contexto pessoal"""
    if not tenant_id and not role:
        try:
            return build_tenant_context(user_id, user_id, Role.ADMIN)
        except InvalidTenantContext as exc:
            log.warning("tenant_context_rejected", reason=str(exc))
            raise UnauthorizedError() from None
    if not tenant_id or not role:
        log.warning("tenant_context_rejected", reason="partial_headers")
        raise UnauthorizedError()
    if not _is_bigint_id(tenant_id):
        log.warning("tenant_context_rejected", reason="malformed_tenant_id")
        raise UnauthorizedError()
    try:
        return build_tenant_context(user_id, int(tenant_id), role)
    except InvalidTenantContext as exc:
        log.warning("tenant_context_rejected", reason=str(exc))
        raise UnauthorizedError() from None


def require_permission(permission: Permission | str) -> Callable[..., Awaitable[CurrentUser]]:
    """Dependência: token interno → usuário/tenant (401) → permissão (403). Nunca checa papel"""
    required = Permission(permission)  # nome errado falha na importação, não na requisição

    async def dependency(user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
        if not has_permission(user.role, required):
            raise ForbiddenError()
        return user

    return dependency


InternalTokenDep = Annotated[None, Depends(require_internal_token)]
CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


def internal_router(prefix: str = "/internal", *, tags: list[str] | None = None) -> APIRouter:
    """Exige o token em toda rota de API (@router.get/post); add_route e mount ficam de fora"""
    return APIRouter(
        prefix=prefix,
        tags=list(tags or ["internal"]),
        dependencies=[Depends(require_internal_token)],
    )
