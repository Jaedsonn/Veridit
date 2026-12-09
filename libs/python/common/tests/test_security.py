import json
from collections.abc import Callable
from typing import Annotated, Any

import httpx
import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from veriditi_common import security
from veriditi_common.errors import install_error_handlers
from veriditi_common.middleware import RequestContextMiddleware
from veriditi_common.security import (
    INTERNAL_HEADERS,
    CurrentUser,
    CurrentUserDep,
    InternalTokenDep,
    install_internal_auth,
    internal_router,
    require_permission,
)
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR, Permission, Role

JsonLogs = Callable[[], list[dict[str, Any]]]
TOKEN = "test-internal-token-0123456789"
SID = "3f2b8c1e-8a4e-4a39-9a2b-1f1e0c9d7a55"
UNAUTHORIZED = {"detail": {"code": "unauthorized", "message": "Não autenticado."}}
FORBIDDEN = {"detail": {"code": "forbidden", "message": "Acesso negado."}}
ORG = str(ORG_TENANT_ID_FLOOR + 7)


def _app(*, install: bool = True) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    if install:
        install_internal_auth(app, SecretStr(TOKEN))

    @app.get("/internal")
    async def internal(_: InternalTokenDep) -> dict[str, str]:
        return {"ok": "1"}

    @app.get("/me")
    async def me(user: CurrentUserDep) -> dict[str, Any]:
        return {
            "id": user.id,
            "email": user.email,
            "session_id": user.session_id,
            "tenant_id": user.tenant_id,
            "role": user.role,
        }

    @app.get("/members")
    async def members(
        user: Annotated[CurrentUser, Depends(require_permission(Permission.MEMBERS_MANAGE))],
    ) -> dict[str, int]:
        return {"tenant_id": user.tenant_id}

    @app.get("/evidence", dependencies=[Depends(require_permission(Permission.EVIDENCE_CREATE))])
    async def evidence() -> dict[str, str]:
        return {"ok": "1"}

    @app.get("/purchase", dependencies=[Depends(require_permission("credits:purchase"))])
    async def purchase() -> dict[str, str]:
        return {"ok": "1"}

    app.add_middleware(RequestContextMiddleware)
    return app


async def _get(
    path: str, headers: dict[str, str | bytes] | None = None, *, app: FastAPI | None = None
) -> httpx.Response:
    async with AsyncClient(transport=ASGITransport(app=app or _app()), base_url="http://t") as c:
        return await c.get(path, headers=headers)


def _user_headers(**overrides: str | None) -> dict[str, str | bytes]:
    headers: dict[str, str | None] = {
        "X-Internal-Token": TOKEN,
        "X-User-Id": "42",
        "X-User-Email": "a@x.com",
        "X-Session-Id": SID,
        "X-Tenant-Id": "42",
        "X-Tenant-Role": "admin",
    }
    headers.update(overrides)
    return {k: v for k, v in headers.items() if v is not None}


async def test_missing_token_is_401() -> None:
    resp = await _get("/internal")

    assert resp.status_code == 401
    assert resp.json() == UNAUTHORIZED


async def test_wrong_token_of_same_length_is_401() -> None:
    resp = await _get("/internal", {"X-Internal-Token": "x" * len(TOKEN)})

    assert resp.status_code == 401


async def test_non_ascii_token_is_401_not_500() -> None:
    resp = await _get("/internal", {"X-Internal-Token": "tökén-ñão-ascii".encode()})

    assert resp.status_code == 401


async def test_right_token_passes() -> None:
    resp = await _get("/internal", {"X-Internal-Token": TOKEN})

    assert resp.status_code == 200


async def test_uses_compare_digest_over_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[object, object]] = []

    def spy(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return a == b

    monkeypatch.setattr(security.hmac, "compare_digest", spy)

    await _get("/internal", {"X-Internal-Token": TOKEN})

    assert calls == [(TOKEN.encode(), TOKEN.encode())]


async def test_fails_closed_without_install() -> None:
    resp = await _get("/internal", {"X-Internal-Token": TOKEN}, app=_app(install=False))

    assert resp.status_code == 500


def test_install_rejects_empty_token() -> None:
    with pytest.raises(ValueError):
        install_internal_auth(FastAPI(), SecretStr(""))


async def test_rejection_log_does_not_contain_the_token(json_logs: JsonLogs) -> None:
    await _get("/internal", {"X-Internal-Token": "valor-enviado-errado"})
    await _get("/internal")

    rejected = [e for e in json_logs() if e["event"] == "internal_token_rejected"]
    assert [e["reason"] for e in rejected] == ["invalid", "missing"]
    assert "valor-enviado-errado" not in json.dumps(json_logs())


async def test_current_user_from_gateway_headers() -> None:
    resp = await _get("/me", _user_headers(**{"X-Session-Id": SID.upper()}))

    assert CurrentUser(**resp.json()) == CurrentUser(42, "a@x.com", SID, 42, Role.ADMIN)


async def test_session_id_is_optional() -> None:
    resp = await _get("/me", _user_headers(**{"X-Session-Id": None}))

    assert resp.json()["session_id"] is None


async def test_user_headers_without_token_are_rejected() -> None:
    resp = await _get("/me", _user_headers(**{"X-Internal-Token": None}))

    assert resp.status_code == 401


@pytest.mark.parametrize("user_id", [None, "0", "-1", "abc", "9223372036854775808", "42\n"])
async def test_invalid_user_id_is_401(user_id: str | None) -> None:
    resp = await _get("/me", _user_headers(**{"X-User-Id": user_id}))

    assert resp.status_code == 401
    assert resp.json() == UNAUTHORIZED


async def test_largest_personal_user_id_is_accepted() -> None:
    # Desvio da #102: user_id >= 10^15 cairia na faixa de organizações; ver test abaixo
    largest = str(ORG_TENANT_ID_FLOOR - 1)

    resp = await _get("/me", _user_headers(**{"X-User-Id": largest, "X-Tenant-Id": largest}))

    assert resp.json()["id"] == ORG_TENANT_ID_FLOOR - 1


@pytest.mark.parametrize("email", [None, "a" * 250 + "@x.com"])
async def test_invalid_email_is_401(email: str | None) -> None:
    resp = await _get("/me", _user_headers(**{"X-User-Email": email}))

    assert resp.status_code == 401


async def test_invalid_session_id_is_401() -> None:
    resp = await _get("/me", _user_headers(**{"X-Session-Id": "nao-e-uuid"}))

    assert resp.status_code == 401


def test_internal_headers() -> None:
    expected = {
        "x-internal-token",
        "x-user-id",
        "x-user-email",
        "x-session-id",
        "x-tenant-id",
        "x-tenant-role",
    }

    assert expected == INTERNAL_HEADERS


async def test_internal_router_requires_token_on_every_route() -> None:
    app = FastAPI()
    install_error_handlers(app)
    install_internal_auth(app, SecretStr(TOKEN))
    router = internal_router()

    @router.post("/events", status_code=202)
    async def events() -> dict[str, str]:
        return {"ok": "1"}

    app.include_router(router)
    app.add_middleware(RequestContextMiddleware)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        denied = await client.post("/internal/events")
        allowed = await client.post("/internal/events", headers={"X-Internal-Token": TOKEN})

    assert denied.status_code == 401
    assert denied.json() == UNAUTHORIZED
    assert allowed.status_code == 202


def _tenant(
    tenant_id: str | None, role: str | None, **overrides: str | None
) -> dict[str, str | bytes]:
    return _user_headers(**{"X-Tenant-Id": tenant_id, "X-Tenant-Role": role}, **overrides)


async def test_without_tenant_headers_is_401(json_logs: JsonLogs) -> None:
    resp = await _get("/me", _tenant(None, None))

    assert resp.status_code == 401
    assert resp.json() == UNAUTHORIZED
    rejected = [e for e in json_logs() if e["event"] == "tenant_context_rejected"]
    assert [e["reason"] for e in rejected] == ["missing_headers"]


async def test_organization_context_from_headers() -> None:
    resp = await _get("/me", _tenant(ORG, "member"))

    assert resp.json()["tenant_id"] == int(ORG)
    assert resp.json()["role"] == "member"


async def test_current_user_exposes_tenant_context() -> None:
    user = CurrentUser(42, "a@x.com", None, int(ORG), Role.MEMBER)

    assert user.tenant.tenant_id == int(ORG)
    assert not user.tenant.is_personal
    assert user.tenant.can(Permission.EVIDENCE_VIEW)


@pytest.mark.parametrize(
    ("tenant_id", "role"),
    [
        (ORG, None),
        (None, "admin"),
        ("042", "admin"),
        ("abc", "admin"),
        ("0", "admin"),
        ("9223372036854775808", "member"),
        (ORG, "guest"),
        (ORG, "Admin"),
        ("43", "admin"),
        ("42", "member"),
    ],
)
async def test_invalid_tenant_headers_are_401(tenant_id: str | None, role: str | None) -> None:
    resp = await _get("/me", _tenant(tenant_id, role))

    assert resp.status_code == 401
    assert resp.json() == UNAUTHORIZED


@pytest.mark.parametrize("user_id", [ORG, "9223372036854775807"])
async def test_user_id_in_org_range_is_401_as_its_own_tenant(user_id: str) -> None:
    resp = await _get("/me", _tenant(user_id, "admin", **{"X-User-Id": user_id}))

    assert resp.status_code == 401


async def test_tenant_rejection_logs_only_the_reason(json_logs: JsonLogs) -> None:
    await _get("/me", _tenant("43", "admin"))

    rejected = [e for e in json_logs() if e["event"] == "tenant_context_rejected"]
    assert [e["reason"] for e in rejected] == ["personal_tenant_of_other_user"]
    assert '"43"' not in json.dumps(rejected)


async def test_member_without_permission_is_403() -> None:
    resp = await _get("/members", _tenant(ORG, "member"))

    assert resp.status_code == 403
    assert resp.json() == FORBIDDEN


async def test_member_with_permission_passes() -> None:
    resp = await _get("/evidence", _tenant(ORG, "member"))

    assert resp.status_code == 200


async def test_org_admin_can_manage_members() -> None:
    resp = await _get("/members", _tenant(ORG, "admin"))

    assert resp.json() == {"tenant_id": int(ORG)}


async def test_personal_admin_can_purchase() -> None:
    resp = await _get("/purchase", _user_headers())

    assert resp.status_code == 200


async def test_permission_requires_internal_token_first() -> None:
    resp = await _get("/evidence", _tenant(ORG, "admin", **{"X-Internal-Token": None}))

    assert resp.status_code == 401


async def test_invalid_tenant_with_permission_is_401_not_403() -> None:
    resp = await _get("/members", _tenant(ORG, "guest"))

    assert resp.status_code == 401


def test_require_permission_rejects_unknown_name_at_construction() -> None:
    with pytest.raises(ValueError):
        require_permission("nao:existe")
