"""QA da #102: forja de headers de tenant, entradas malformadas, papel `viewer` e matriz"""

from typing import Annotated, Any

import httpx
import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from veriditi_common.errors import install_error_handlers
from veriditi_common.security import (
    CurrentUser,
    CurrentUserDep,
    install_internal_auth,
    require_permission,
)
from veriditi_common.tenancy import (
    MAX_TENANT_ID,
    ORG_TENANT_ID_FLOOR,
    ROLE_PERMISSIONS,
    InvalidTenantContext,
    Permission,
    Role,
    build_tenant_context,
    has_permission,
    permissions_of,
)

TOKEN = "qa-internal-token-0123456789abcdef"
ORG = str(ORG_TENANT_ID_FLOOR + 7)
# Valor real que pode chegar por token antigo, issue antiga (#108/#109) ou forja: precisa de teste
# explícito, não de um sinônimo como "guest"
LEGACY_VIEWER = "viewer"


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    install_internal_auth(app, SecretStr(TOKEN))

    @app.get("/me")
    async def me(user: CurrentUserDep) -> dict[str, Any]:
        return {"id": user.id, "tenant_id": user.tenant_id, "role": user.role}

    @app.get("/view", dependencies=[Depends(require_permission(Permission.EVIDENCE_VIEW))])
    async def view() -> dict[str, str]:
        return {"ok": "1"}

    @app.get("/members")
    async def members(
        user: Annotated[CurrentUser, Depends(require_permission(Permission.MEMBERS_MANAGE))],
    ) -> dict[str, int]:
        return {"tenant_id": user.tenant_id}

    return app


async def _get(path: str, headers: list[tuple[str, str | bytes]]) -> httpx.Response:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as c:
        raw = [(k.encode(), v if isinstance(v, bytes) else v.encode()) for k, v in headers]
        return await c.get(path, headers=raw)


def _headers(
    tenant_id: str | bytes | None = None,
    role: str | bytes | None = None,
    *,
    token: str | None = TOKEN,
    user_id: str = "42",
) -> list[tuple[str, str | bytes]]:
    h: list[tuple[str, str | bytes]] = [("X-User-Id", user_id), ("X-User-Email", "a@x.com")]
    if token is not None:
        h.append(("X-Internal-Token", token))
    if tenant_id is not None:
        h.append(("X-Tenant-Id", tenant_id))
    if role is not None:
        h.append(("X-Tenant-Role", role))
    return h


# --- papel `viewer` (D-U1): nunca existe, nunca é aceito ---


def test_viewer_is_not_a_role() -> None:
    with pytest.raises(ValueError):
        Role(LEGACY_VIEWER)
    assert LEGACY_VIEWER not in {r.value for r in ROLE_PERMISSIONS}


@pytest.mark.parametrize("tenant_id", [ORG_TENANT_ID_FLOOR, ORG_TENANT_ID_FLOOR + 7, 42])
def test_build_rejects_viewer(tenant_id: int) -> None:
    with pytest.raises(InvalidTenantContext, match="^unknown_role$"):
        build_tenant_context(42, tenant_id, LEGACY_VIEWER)


@pytest.mark.parametrize("path", ["/me", "/view"])
async def test_viewer_header_is_401_even_on_read_only_permission(path: str) -> None:
    # Um viewer forjado não pode cair em 403 nem em 200 numa rota de leitura
    resp = await _get(path, _headers(ORG, LEGACY_VIEWER))

    assert resp.status_code == 401


# --- forja: sem token interno válido os headers de tenant não servem para nada ---


@pytest.mark.parametrize("token", [None, "", "errado", TOKEN + "x"])
async def test_tenant_headers_without_valid_token_are_401(token: str | None) -> None:
    resp = await _get("/members", _headers(ORG, "admin", token=token))

    assert resp.status_code == 401


async def test_personal_tenant_of_other_user_is_401_on_permission_route() -> None:
    resp = await _get("/members", _headers("43", "admin"))

    assert resp.status_code == 401


async def test_personal_tenant_with_member_is_401_not_403() -> None:
    resp = await _get("/members", _headers("42", "member"))

    assert resp.status_code == 401


# --- tenant_id e papel malformados ---


@pytest.mark.parametrize(
    "tenant_id",
    [
        " 42",
        "42 ",
        "4 2",
        "+42",
        "-42",
        "42.0",
        "4.2e1",
        "1e15",
        "0x2a",
        "42\t",
        "1_000_000_000_000_007",
        "١٢",  # dígitos arábico-índicos: int() aceitaria
        "４２",  # dígitos de largura total: int() aceitaria
        "9" * 19 + "9",
        str(MAX_TENANT_ID + 1),
        "0" + ORG,
    ],
)
async def test_malformed_tenant_id_is_401(tenant_id: str) -> None:
    resp = await _get("/me", _headers(tenant_id.encode(), "admin"))

    assert resp.status_code == 401


@pytest.mark.parametrize("role", ["admin ", " admin", "ADMIN", "member\t", "adm", "admin,member"])
async def test_malformed_role_is_401(role: str) -> None:
    resp = await _get("/me", _headers(ORG, role))

    assert resp.status_code == 401


@pytest.mark.parametrize(("tenant_id", "role"), [("", "admin"), (ORG, ""), ("", "member")])
async def test_partial_with_empty_value_is_401(tenant_id: str, role: str) -> None:
    resp = await _get("/me", _headers(tenant_id, role))

    assert resp.status_code == 401


async def test_max_bigint_org_tenant_is_accepted() -> None:
    resp = await _get("/me", _headers(str(MAX_TENANT_ID), "member"))

    assert resp.json() == {"id": 42, "tenant_id": MAX_TENANT_ID, "role": "member"}


@pytest.mark.parametrize("user_id", [str(ORG_TENANT_ID_FLOOR), "9223372036854775807"])
async def test_user_id_in_org_range_is_401_even_with_org_headers(user_id: str) -> None:
    resp = await _get("/me", _headers(ORG, "admin", user_id=user_id))

    assert resp.status_code == 401


async def test_duplicated_tenant_headers_never_escalate() -> None:
    # Duplicata não pode virar admin de org quando um dos valores é member
    resp = await _get("/members", _headers(ORG, "member") + [("X-Tenant-Role", "admin")])

    assert resp.status_code in (401, 403)


# --- matriz ---


@pytest.mark.parametrize("perm", [Permission.MEMBERS_MANAGE, Permission.CREDITS_PURCHASE])
def test_member_never_manages_members_nor_purchases(perm: Permission) -> None:
    assert not has_permission(Role.MEMBER, perm)
    assert perm not in permissions_of(Role.MEMBER)


def test_matrix_cannot_be_changed_at_runtime() -> None:
    with pytest.raises(TypeError):
        del ROLE_PERMISSIONS[Role.ADMIN]  # type: ignore[attr-defined]
    with pytest.raises(AttributeError):
        ROLE_PERMISSIONS[Role.MEMBER].add(Permission.MEMBERS_MANAGE)  # type: ignore[attr-defined]
    assert Permission.MEMBERS_MANAGE not in ROLE_PERMISSIONS[Role.MEMBER]


def test_every_permission_belongs_to_admin() -> None:
    assert permissions_of(Role.ADMIN) == frozenset(Permission)
    assert permissions_of(Role.MEMBER) < permissions_of(Role.ADMIN)
