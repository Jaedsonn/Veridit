"""QA #106: gateway real ligado ao auth real (ASGI), sem mock no meio

Os testes do Dev mockam o auth no gateway e montam à mão os headers no auth: aqui se prova que
o que um injeta é o que o outro aceita, e o que o prefixo de /api/organizations alcança
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from auth_test_data import user_columns
from fastapi import FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from auth_service.adapters.clock import FakeClock
from auth_service.adapters.cpf_protector import AesGcmCpfProtector
from auth_service.adapters.password_hasher import Argon2PasswordHasher
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.config import Settings
from auth_service.main import create_app
from auth_service.models import (
    OrganizationMembership,
    PersonTenant,
    Tenant,
    TenantKind,
    User,
    UserStatus,
)
from gateway_service.config import Settings as GatewaySettings
from gateway_service.main import create_app as create_gateway
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier
from veriditi_common.security import get_current_user
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR, personal_context

from .conftest import TOKEN, gateway_headers

ORGANIZATION = {"cnpj": "11222333000181", "legal_name": "Almeida Advogados"}


@pytest.fixture
def auth_app(
    settings: Settings,
    db: Database,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
    notifier: InMemoryNotifier,
    password_hasher: Argon2PasswordHasher,
    token_issuer: PyJwtTokenIssuer,
    cpf_protector: AesGcmCpfProtector,
) -> FastAPI:
    return create_app(
        settings=settings,
        db=db,
        audit_logger=audit,
        notifier=notifier,
        clock=fake_clock,
        password_hasher=password_hasher,
        token_issuer=token_issuer,
        cpf_protector=cpf_protector,
    )


@pytest.fixture
async def edge(
    auth_app: FastAPI, settings: Settings, reset_logging: None
) -> AsyncIterator[AsyncClient]:
    gateway_settings = GatewaySettings(
        _env_file=None,  # type: ignore[call-arg]
        auth_url="http://auth.test",
        payment_url="http://payment.test",
        monitoring_url="http://monitoring.test",
        storage_url="http://storage.test",
        capture_url="http://capture.test",
        internal_api_token=TOKEN,  # type: ignore[arg-type]
        jwt_public_key=settings.resolved_jwt_public_key(),
        jwt_issuer=settings.jwt_issuer,
        jwt_audience=settings.jwt_audience,
        web_url="http://web.test",
    )
    async with (
        auth_app.router.lifespan_context(auth_app),
        AsyncClient(transport=ASGITransport(app=auth_app)) as upstream,
    ):
        gateway = create_gateway(gateway_settings, upstream)
        async with (
            gateway.router.lifespan_context(gateway),
            AsyncClient(transport=ASGITransport(app=gateway), base_url="http://gw.test") as ac,
        ):
            yield ac


async def _user(db: Database, email: str) -> int:
    async with db.session_factory() as session:
        user = User(
            **user_columns(email, name="Pessoa"),
            status=UserStatus.ACTIVE,
            email_verified_at=FakeClock().now(),
        )
        session.add(user)
        await session.flush()
        session.add(Tenant(id=user.id, kind=TenantKind.PERSON))
        await session.flush()
        session.add(PersonTenant(tenant_id=user.id, user_id=user.id))
        await session.commit()
        return user.id


def _bearer(issuer: PyJwtTokenIssuer, user_id: int, email: str) -> dict[str, str]:
    token = issuer.issue_access_token(
        user_id=user_id, email=email, now=datetime.now(UTC), tenant=personal_context(user_id)
    )
    return {"Authorization": f"Bearer {token}"}


async def test_every_organization_operation_works_through_the_gateway(
    edge: AsyncClient, db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    ana = await _user(db, "ana@example.com")
    bruno = await _user(db, "bruno@example.com")
    as_ana = _bearer(token_issuer, ana, "ana@example.com")
    as_bruno = _bearer(token_issuer, bruno, "bruno@example.com")
    invite = {"email": "bruno@example.com", "role": "member"}

    created = await edge.post("/api/organizations", headers=as_ana, json=ORGANIZATION)
    assert created.status_code == 201, created.text
    organization = f"/api/organizations/{created.json()['id']}"
    members = f"{organization}/members"
    responses = [
        await edge.post(members, headers=as_ana, json=invite),
        await edge.get("/api/organizations", headers=as_ana),
        await edge.get(members, headers=as_bruno),
        await edge.patch(f"{members}/{bruno}", headers=as_ana, json={"role": "admin"}),
        await edge.post(f"{organization}/leave", headers=as_bruno),
        await edge.post(members, headers=as_ana, json=invite),
        await edge.delete(f"{members}/{bruno}", headers=as_ana),
    ]

    assert [r.status_code for r in responses] == [201, 200, 200, 200, 204, 201, 204]


async def test_forged_headers_do_not_change_the_actor(
    edge: AsyncClient, db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    ana = await _user(db, "ana@example.com")
    carla = await _user(db, "carla@example.com")
    created = await edge.post(
        "/api/organizations",
        headers=_bearer(token_issuer, ana, "ana@example.com"),
        json=ORGANIZATION,
    )
    org = created.json()["id"]
    forged = {
        **_bearer(token_issuer, carla, "carla@example.com"),
        "X-User-Id": str(ana),
        "X-Tenant-Id": str(org),
        "X-Tenant-Role": "admin",
        "Connection": "X-User-Id, X-Tenant-Id, X-Tenant-Role",
    }

    resp = await edge.post(
        f"/api/organizations/{org}/members",
        headers=forged,
        json={"email": "carla@example.com", "role": "admin"},
    )

    assert resp.status_code == 404
    async with db.session_factory() as session:
        rows = await session.scalars(select(OrganizationMembership.user_id))
        assert list(rows) == [ana]


@pytest.mark.parametrize(
    "path",
    [
        "/api/organizations/openapi.json",
        "/api/organizations/docs",
        "/api/organizations/health/live",
        "/api/organizations/me",
        "/api/organizations/auth/login",
        "/api/organizations/.../me",
        "/api/organizations/..../internal",
        "/api/organizations/1/members/2/extra",
    ],
)
async def test_prefix_suffix_never_reaches_other_auth_routes(
    edge: AsyncClient, db: Database, token_issuer: PyJwtTokenIssuer, path: str
) -> None:
    ana = await _user(db, "ana@example.com")

    resp = await edge.get(path, headers=_bearer(token_issuer, ana, "ana@example.com"))

    assert resp.status_code == 404, resp.text


def _calls(dependant: Any) -> set[Any]:
    found = {dependant.call}
    for child in dependant.dependencies:
        found |= _calls(child)
    return found


def _api_routes(routes: Any) -> list[APIRoute]:
    """Desce nos routers incluídos, em qualquer versão do FastAPI"""
    found: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append(route)
        elif inner := getattr(route, "original_router", None):
            found += _api_routes(inner.routes)
    return found


def test_every_route_under_organizations_requires_the_current_user(auth_app: FastAPI) -> None:
    exposed = [r for r in _api_routes(auth_app.routes) if r.path.startswith("/organizations")]

    operations = sorted(f"{m} {r.path}" for r in exposed for m in r.methods)

    # Rota nova sob o prefixo já nasce na internet: esta lista força a revisão
    assert operations == [
        "DELETE /organizations/{organization_id}/members/{member_user_id}",
        "GET /organizations",
        "GET /organizations/{organization_id}/members",
        "PATCH /organizations/{organization_id}/members/{member_user_id}",
        "POST /organizations",
        "POST /organizations/{organization_id}/leave",
        "POST /organizations/{organization_id}/members",
    ]
    assert all(get_current_user in _calls(r.dependant) for r in exposed)


@pytest.mark.parametrize(
    "missing", [("X-Tenant-Id", "X-Tenant-Role"), ("X-Tenant-Id",), ("X-Tenant-Role",)]
)
async def test_organization_write_without_tenant_headers_has_no_effect(
    client: AsyncClient, db: Database, missing: tuple[str, ...]
) -> None:
    ana = await _user(db, "ana@example.com")
    headers = {k: v for k, v in gateway_headers(ana).items() if k not in missing}

    resp = await client.post("/organizations", headers=headers, json=ORGANIZATION)

    assert resp.status_code == 401
    async with db.session_factory() as session:
        ids = await session.scalars(select(Tenant.id).where(Tenant.id >= ORG_TENANT_ID_FLOOR))
        assert list(ids) == []
