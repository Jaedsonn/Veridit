"""Testes da #104 [S2-45]: API de organizações e membros (RF23)

O SQLite ignora o `FOR UPDATE`: as corridas e o `AUTO_INCREMENT` ficam em
`tests/mysql/test_s2_104_organizations_mysql.py`.
"""

import json
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from auth_test_data import user_columns
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from auth_service.adapters.clock import FakeClock
from auth_service.adapters.repositories import (
    SqlAlchemyOrganizationRepository,
    SqlAlchemyRefreshTokenRepository,
)
from auth_service.config import Settings
from auth_service.domain.errors import LastAdminError, TransientConflictError
from auth_service.domain.organization import MembershipEntity, ensure_admin_remains
from auth_service.main import create_app
from auth_service.models import (
    Organization,
    OrganizationMembership,
    PersonTenant,
    RefreshToken,
    RevokeReason,
    Tenant,
    TenantKind,
    User,
    UserStatus,
)
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.tenancy import MAX_TENANT_ID, ORG_TENANT_ID_FLOOR, Role

from .conftest import gateway_headers

CNPJ = "11222333000181"
OTHER_CNPJ = "12ABC34501DE35"
LEGAL_NAME = "Almeida Advogados Associados"
NOT_FOUND = {"detail": {"code": "organization_not_found", "message": "Organização não encontrada."}}


# --- preparação ---


async def _user(
    db: Database, email: str, *, name: str = "Pessoa", status: UserStatus = UserStatus.ACTIVE
) -> int:
    async with db.session_factory() as session:
        verified = None if status is UserStatus.PENDING_VERIFICATION else FakeClock().now()
        user = User(**user_columns(email, name=name), status=status, email_verified_at=verified)
        session.add(user)
        await session.flush()
        session.add(Tenant(id=user.id, kind=TenantKind.PERSON))
        await session.flush()
        session.add(PersonTenant(tenant_id=user.id, user_id=user.id))
        await session.commit()
        return user.id


def _as(user_id: int) -> dict[str, str]:
    return gateway_headers(user_id, f"u{user_id}@example.com")


async def _create(
    client: AsyncClient, user_id: int, cnpj: str = CNPJ, legal_name: str = LEGAL_NAME
) -> int:
    res = await client.post(
        "/organizations", json={"cnpj": cnpj, "legal_name": legal_name}, headers=_as(user_id)
    )
    assert res.status_code == 201, res.text
    organization_id: int = res.json()["id"]
    return organization_id


async def _add(
    client: AsyncClient, actor: int, org: int, email: str, role: str = "member"
) -> Response:
    return await client.post(
        f"/organizations/{org}/members", json={"email": email, "role": role}, headers=_as(actor)
    )


class Team:
    """Organização com uma admin (Ana), um membro (Bruno) e uma pessoa de fora (Carla)"""

    def __init__(self, ana: int, bruno: int, carla: int, org: int) -> None:
        self.ana, self.bruno, self.carla, self.org = ana, bruno, carla, org

    @property
    def url(self) -> str:
        return f"/organizations/{self.org}"


@pytest.fixture
async def team(client: AsyncClient, db: Database) -> Team:
    ana = await _user(db, "ana@example.com", name="Ana")
    bruno = await _user(db, "bruno@example.com", name="Bruno")
    carla = await _user(db, "carla@example.com", name="Carla")
    org = await _create(client, ana)
    assert (await _add(client, ana, org, "bruno@example.com")).status_code == 201
    return Team(ana, bruno, carla, org)


async def _roles(db: Database, organization_id: int) -> dict[int, Role]:
    async with db.session_factory() as session:
        rows = await session.execute(
            select(OrganizationMembership.user_id, OrganizationMembership.role).where(
                OrganizationMembership.organization_id == organization_id
            )
        )
        return {user_id: role for user_id, role in rows}


async def _count(db: Database, model: type, *where: Any) -> int:
    async with db.session_factory() as session:
        return int(await session.scalar(select(func.count()).select_from(model).where(*where)) or 0)


def _events(audit: InMemoryAuditLogger) -> list[tuple[str, str, int | None, dict[str, Any]]]:
    return [(e.action, e.outcome.value, e.actor_id, dict(e.metadata)) for e in audit.events]


# --- regra pura ---


def test_ensure_admin_remains() -> None:
    admin = MembershipEntity(user_id=1, role=Role.ADMIN)
    member = MembershipEntity(user_id=2, role=Role.MEMBER)
    other = MembershipEntity(user_id=3, role=Role.ADMIN)

    ensure_admin_remains([admin, member], removing=2)
    ensure_admin_remains([admin, member, other], removing=1)
    ensure_admin_remains([admin, member, other], demoting=3)
    with pytest.raises(LastAdminError):
        ensure_admin_remains([admin, member], removing=1)
    with pytest.raises(LastAdminError):
        ensure_admin_remains([admin, member], demoting=1)


# --- criar e listar ---


async def test_create_makes_the_creator_admin(
    client: AsyncClient, db: Database, audit: InMemoryAuditLogger, fake_clock: FakeClock
) -> None:
    ana = await _user(db, "ana@example.com")

    res = await client.post(
        "/organizations",
        json={"cnpj": "12.abc.345/01de-35", "legal_name": f"  {LEGAL_NAME} ", "trade_name": "  "},
        headers=_as(ana),
    )

    assert res.status_code == 201
    body = res.json()
    created_at = body.pop("created_at")
    assert created_at.startswith(fake_clock.now().strftime("%Y-%m-%dT%H:%M:%S"))
    org = body["id"]
    assert org >= ORG_TENANT_ID_FLOOR
    assert body == {
        "id": org,
        "cnpj": OTHER_CNPJ,
        "legal_name": LEGAL_NAME,
        "trade_name": None,
        "role": "admin",
    }
    assert await _roles(db, org) == {ana: Role.ADMIN}
    assert await _count(db, Tenant, Tenant.id == org, Tenant.kind == TenantKind.LEGAL_ENTITY) == 1
    (event,) = audit.events
    assert (event.action, event.resource_type, event.resource_id, event.metadata) == (
        "auth.organization.created",
        "organization",
        str(org),
        {},
    )
    # O tenant do evento é a organização nova, não o tenant pessoal ativo de quem criou (#110)
    assert event.tenant_id == org


async def test_list_returns_only_my_organizations_with_my_role(
    client: AsyncClient, team: Team
) -> None:
    other = await _create(client, team.carla, OTHER_CNPJ, "Barros e Filhos")
    assert (await _add(client, team.carla, other, "ana@example.com")).status_code == 201

    ana = (await client.get("/organizations", headers=_as(team.ana))).json()
    bruno = (await client.get("/organizations", headers=_as(team.bruno))).json()

    # Por razão social; a conta pessoal não aparece
    assert [(o["id"], o["role"]) for o in ana] == [(team.org, "admin"), (other, "member")]
    assert [(o["id"], o["role"]) for o in bruno] == [(team.org, "member")]
    assert ana[0]["cnpj"] == CNPJ


async def test_list_is_empty_without_organizations(client: AsyncClient, db: Database) -> None:
    ana = await _user(db, "ana@example.com")

    res = await client.get("/organizations", headers=_as(ana))

    assert (res.status_code, res.json()) == (200, [])


async def test_duplicate_cnpj_is_409_and_leaves_no_orphan_tenant(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    tenants = await _count(db, Tenant)
    audit.events.clear()

    res = await client.post(
        "/organizations",
        json={"cnpj": "11.222.333/0001-81", "legal_name": "Cópia"},
        headers=_as(team.carla),
    )

    assert res.status_code == 409
    assert res.json() == {
        "detail": {"code": "cnpj_already_registered", "message": "Este CNPJ já está cadastrado."}
    }
    assert await _count(db, Tenant) == tenants
    assert _events(audit) == [
        ("auth.organization.created", "failure", team.carla, {"reason": "cnpj_taken"})
    ]
    # Sem organização: herda o tenant ativo do ator (o pessoal)
    assert [e.tenant_id for e in audit.events] == [team.carla]


async def test_invalid_cnpj_is_422(client: AsyncClient, db: Database) -> None:
    ana = await _user(db, "ana@example.com")

    res = await client.post(
        "/organizations",
        json={"cnpj": "11222333000180", "legal_name": "X"},
        headers=_as(ana),
    )

    assert res.status_code == 422
    assert res.json() == {
        "detail": [{"type": "invalid_cnpj", "loc": ["body", "cnpj"], "msg": "CNPJ inválido."}]
    }


@pytest.mark.parametrize(
    "body",
    [
        {"legal_name": "X"},
        {"cnpj": CNPJ},
        {"cnpj": CNPJ, "legal_name": "   "},
        {"cnpj": CNPJ, "legal_name": "x" * 151},
        {"cnpj": CNPJ, "legal_name": "X", "trade_name": "y" * 121},
        {"cnpj": CNPJ, "legal_name": "X", "role": "admin"},
    ],
)
async def test_create_validation(client: AsyncClient, db: Database, body: dict[str, str]) -> None:
    ana = await _user(db, "ana@example.com")

    res = await client.post("/organizations", json=body, headers=_as(ana))

    assert res.status_code == 422
    assert await _count(db, Organization) == 0


async def test_failed_creator_membership_leaves_nothing_behind(
    client: AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    ana = await _user(db, "ana@example.com")
    tenants = await _count(db, Tenant)

    async def boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("falha no vínculo")

    monkeypatch.setattr(SqlAlchemyOrganizationRepository, "add_member", boom)

    res = await client.post(
        "/organizations", json={"cnpj": CNPJ, "legal_name": "X"}, headers=_as(ana)
    )

    assert res.status_code == 500
    assert await _count(db, Tenant) == tenants
    assert await _count(db, Organization) == 0


# --- membros: leitura ---


async def test_admin_sees_emails(client: AsyncClient, team: Team) -> None:
    res = await client.get(f"{team.url}/members", headers=_as(team.ana))

    assert res.status_code == 200
    body = res.json()
    assert [sorted(m) for m in body] == [["added_at", "email", "name", "role", "user_id"]] * 2
    assert [(m["user_id"], m["name"], m["email"], m["role"]) for m in body] == [
        (team.ana, "Ana", "ana@example.com", "admin"),
        (team.bruno, "Bruno", "bruno@example.com", "member"),
    ]


async def test_member_does_not_get_the_email_key(client: AsyncClient, team: Team) -> None:
    res = await client.get(f"{team.url}/members", headers=_as(team.bruno))

    assert res.status_code == 200
    assert [sorted(m) for m in res.json()] == [["added_at", "name", "role", "user_id"]] * 2
    assert "@" not in res.text


async def test_members_are_ordered_by_role_then_name(
    client: AsyncClient, db: Database, team: Team
) -> None:
    abel = await _user(db, "abel@example.com", name="Abel")
    zeca = await _user(db, "zeca@example.com", name="Zeca")
    assert (await _add(client, team.ana, team.org, "abel@example.com")).status_code == 201
    assert (await _add(client, team.ana, team.org, "zeca@example.com", "admin")).status_code == 201

    res = await client.get(f"{team.url}/members", headers=_as(team.ana))

    assert [m["user_id"] for m in res.json()] == [team.ana, zeca, abel, team.bruno]


# --- 404 de quem não é membro e conta pessoal ---


def _every_operation(org: int, target: int) -> Iterator[tuple[str, str, dict[str, str] | None]]:
    base = f"/organizations/{org}"
    yield "GET", f"{base}/members", None
    yield "POST", f"{base}/members", {"email": "bruno@example.com", "role": "member"}
    yield "PATCH", f"{base}/members/{target}", {"role": "member"}
    yield "DELETE", f"{base}/members/{target}", None
    yield "POST", f"{base}/leave", None


async def test_outsider_gets_the_same_404_as_a_missing_organization(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    audit.events.clear()
    missing = team.org + 999
    existing = _every_operation(team.org, team.ana)
    absent = _every_operation(missing, team.ana)
    # Também o tenant pessoal de outra pessoa
    personal = _every_operation(team.ana, team.ana)

    for first, second, third in zip(existing, absent, personal, strict=True):
        responses = [
            await client.request(method, url, json=body, headers=_as(team.carla))
            for method, url, body in (first, second, third)
        ]
        assert [r.status_code for r in responses] == [404, 404, 404], first
        assert responses[0].json() == NOT_FOUND
        assert responses[0].content == responses[1].content == responses[2].content

    assert await _roles(db, team.org) == {team.ana: Role.ADMIN, team.bruno: Role.MEMBER}
    # 4 mutações x 3 alvos; os GETs não são auditados
    assert (
        _events(audit)
        == [("auth.organization.access_denied", "failure", team.carla, {"reason": "not_member"})]
        * 12
    )
    # Quem não é membro não grava na trilha da organização alheia: herda o tenant pessoal dele
    assert {e.tenant_id for e in audit.events} == {team.carla}


async def test_own_personal_tenant_is_409(
    client: AsyncClient, team: Team, audit: InMemoryAuditLogger
) -> None:
    audit.events.clear()
    for method, url, body in _every_operation(team.ana, team.bruno):
        res = await client.request(method, url, json=body, headers=_as(team.ana))
        assert res.status_code == 409, url
        assert res.json() == {
            "detail": {
                "code": "personal_organization",
                "message": "A conta pessoal não aceita membros.",
            }
        }
    assert audit.events == []


@pytest.mark.parametrize("bad", ["0", "-1", str(MAX_TENANT_ID + 1), "abc"])
async def test_path_ids_out_of_range_are_422(client: AsyncClient, team: Team, bad: str) -> None:
    for url in (f"/organizations/{bad}/members/1", f"{team.url}/members/{bad}"):
        assert (await client.delete(url, headers=_as(team.ana))).status_code == 422


async def test_routes_require_the_internal_token(client: AsyncClient, team: Team) -> None:
    headers = {k: v for k, v in _as(team.ana).items() if k != "X-Internal-Token"}

    for method, url, body in _every_operation(team.org, team.bruno):
        res = await client.request(method, url, json=body, headers=headers)
        assert res.status_code == 401, url
    assert (await client.get("/organizations", headers=headers)).status_code == 401
    assert (await client.post("/organizations", json={}, headers=headers)).status_code == 401


# --- adicionar ---


async def test_admin_adds_an_active_user(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    audit.events.clear()

    res = await _add(client, team.ana, team.org, "  CARLA@example.com ", "admin")

    assert res.status_code == 201
    body = res.json()
    assert body.pop("added_at")
    assert body == {
        "user_id": team.carla,
        "name": "Carla",
        "email": "carla@example.com",
        "role": "admin",
    }
    assert (await _roles(db, team.org))[team.carla] is Role.ADMIN
    async with db.session_factory() as session:
        row = await session.get(OrganizationMembership, (team.org, team.carla))
        assert row is not None and row.added_by_user_id == team.ana
    assert _events(audit) == [
        (
            "auth.membership.added",
            "success",
            team.ana,
            {"member_user_id": team.carla, "role": "admin"},
        )
    ]


async def test_adding_twice_is_409(
    client: AsyncClient, team: Team, audit: InMemoryAuditLogger
) -> None:
    audit.events.clear()

    res = await _add(client, team.ana, team.org, "bruno@example.com")

    assert res.status_code == 409
    assert res.json() == {
        "detail": {"code": "already_member", "message": "Esta pessoa já é membro da organização."}
    }
    assert _events(audit) == [
        (
            "auth.membership.added",
            "failure",
            team.ana,
            {"reason": "already_member", "member_user_id": team.bruno},
        )
    ]


@pytest.mark.parametrize("status", [None, UserStatus.PENDING_VERIFICATION, UserStatus.BLOCKED])
async def test_unknown_pending_and_blocked_are_user_not_found(
    client: AsyncClient,
    db: Database,
    team: Team,
    audit: InMemoryAuditLogger,
    status: UserStatus | None,
) -> None:
    if status is not None:
        await _user(db, "davi@example.com", status=status)
    audit.events.clear()

    res = await _add(client, team.ana, team.org, "davi@example.com")

    assert res.status_code == 404
    assert res.json() == {
        "detail": {"code": "user_not_found", "message": "Usuário não encontrado."}
    }
    assert len(await _roles(db, team.org)) == 2
    assert _events(audit) == [
        ("auth.membership.added", "failure", team.ana, {"reason": "user_not_found"})
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"email": "carla@example.com", "role": "viewer"},
        {"email": "carla@example.com"},
        {"email": "não é e-mail", "role": "member"},
        {"email": "carla@example.com", "role": "member", "added_by_user_id": 1},
    ],
)
async def test_add_validation(client: AsyncClient, team: Team, body: dict[str, Any]) -> None:
    res = await client.post(f"{team.url}/members", json=body, headers=_as(team.ana))

    assert res.status_code == 422


async def test_member_cannot_manage(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    audit.events.clear()
    forbidden = {
        "detail": {
            "code": "forbidden",
            "message": "Você não tem permissão para gerenciar os membros desta organização.",
        }
    }

    responses = [
        await _add(client, team.bruno, team.org, "carla@example.com"),
        await client.patch(
            f"{team.url}/members/{team.ana}", json={"role": "member"}, headers=_as(team.bruno)
        ),
        await client.delete(f"{team.url}/members/{team.ana}", headers=_as(team.bruno)),
        # Nem a si mesmo: para sair existe o /leave
        await client.delete(f"{team.url}/members/{team.bruno}", headers=_as(team.bruno)),
    ]

    assert [(r.status_code, r.json()) for r in responses] == [(403, forbidden)] * 4
    assert await _roles(db, team.org) == {team.ana: Role.ADMIN, team.bruno: Role.MEMBER}
    assert [(a, o, m) for a, o, _, m in _events(audit)] == [
        ("auth.membership.added", "failure", {"reason": "forbidden"}),
        (
            "auth.membership.role_changed",
            "failure",
            {"reason": "forbidden", "member_user_id": team.ana},
        ),
        (
            "auth.membership.removed",
            "failure",
            {"reason": "forbidden", "member_user_id": team.ana},
        ),
        (
            "auth.membership.removed",
            "failure",
            {"reason": "forbidden", "member_user_id": team.bruno},
        ),
    ]


# --- trocar papel ---


async def test_change_role(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    audit.events.clear()

    res = await client.patch(
        f"{team.url}/members/{team.bruno}", json={"role": "admin"}, headers=_as(team.ana)
    )

    assert res.status_code == 200
    body = res.json()
    assert (body["user_id"], body["role"], body["email"]) == (
        team.bruno,
        "admin",
        "bruno@example.com",
    )
    assert (await _roles(db, team.org))[team.bruno] is Role.ADMIN
    assert _events(audit) == [
        (
            "auth.membership.role_changed",
            "success",
            team.ana,
            {"member_user_id": team.bruno, "from_role": "member", "to_role": "admin"},
        )
    ]


async def test_same_role_is_idempotent(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    audit.events.clear()

    # Inclusive o único admin "virando" admin: nada muda
    for target, role in ((team.bruno, "member"), (team.ana, "admin")):
        res = await client.patch(
            f"{team.url}/members/{target}", json={"role": role}, headers=_as(team.ana)
        )
        assert (res.status_code, res.json()["role"]) == (200, role)

    assert audit.events == []


async def test_admin_can_demote_itself_when_another_admin_remains(
    client: AsyncClient, db: Database, team: Team
) -> None:
    await client.patch(
        f"{team.url}/members/{team.bruno}", json={"role": "admin"}, headers=_as(team.ana)
    )

    res = await client.patch(
        f"{team.url}/members/{team.ana}", json={"role": "member"}, headers=_as(team.ana)
    )

    assert res.status_code == 200
    assert await _roles(db, team.org) == {team.ana: Role.MEMBER, team.bruno: Role.ADMIN}


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
async def test_unknown_target_is_member_not_found(
    client: AsyncClient, team: Team, audit: InMemoryAuditLogger, method: str
) -> None:
    audit.events.clear()

    res = await client.request(
        method,
        f"{team.url}/members/{team.carla}",
        json={"role": "admin"} if method == "PATCH" else None,
        headers=_as(team.ana),
    )

    assert res.status_code == 404
    assert res.json() == {
        "detail": {"code": "member_not_found", "message": "Membro não encontrado."}
    }
    assert audit.events == []


@pytest.mark.parametrize(
    ("method", "path", "body", "action"),
    [
        ("DELETE", "members/{ana}", None, "auth.membership.removed"),
        ("PATCH", "members/{ana}", {"role": "member"}, "auth.membership.role_changed"),
        ("POST", "leave", None, "auth.membership.removed"),
    ],
)
async def test_last_admin_is_409(
    client: AsyncClient,
    db: Database,
    team: Team,
    audit: InMemoryAuditLogger,
    method: str,
    path: str,
    body: dict[str, str] | None,
    action: str,
) -> None:
    audit.events.clear()

    res = await client.request(
        method, f"{team.url}/{path.format(ana=team.ana)}", json=body, headers=_as(team.ana)
    )

    assert res.status_code == 409
    assert res.json() == {
        "detail": {
            "code": "last_admin",
            "message": "A organização precisa de ao menos um administrador.",
        }
    }
    assert (await _roles(db, team.org))[team.ana] is Role.ADMIN
    assert _events(audit) == [
        (action, "failure", team.ana, {"reason": "last_admin", "member_user_id": team.ana})
    ]


async def test_blocked_admin_still_counts_as_admin(
    client: AsyncClient, db: Database, team: Team
) -> None:
    await client.patch(
        f"{team.url}/members/{team.bruno}", json={"role": "admin"}, headers=_as(team.ana)
    )
    async with db.session_factory() as session:
        user = await session.get(User, team.bruno)
        assert user is not None
        user.status = UserStatus.BLOCKED
        await session.commit()

    res = await client.post(f"{team.url}/leave", headers=_as(team.ana))

    assert res.status_code == 204


# --- remover e sair ---


async def _session_of(db: Database, user_id: int, tenant_id: int, clock: FakeClock) -> int:
    async with db.session_factory() as session:
        token = RefreshToken(
            user_id=user_id,
            tenant_id=tenant_id,
            token_hash=uuid.uuid4().hex * 2,
            family_id=uuid.uuid4(),
            expires_at=clock.now() + timedelta(days=7),
        )
        session.add(token)
        await session.commit()
        return token.id


async def _revocations(db: Database) -> dict[int, RevokeReason | None]:
    async with db.session_factory() as session:
        rows = await session.execute(select(RefreshToken.id, RefreshToken.revoke_reason))
        return {token_id: reason for token_id, reason in rows}


async def test_removal_revokes_only_the_target_sessions_of_the_organization(
    client: AsyncClient,
    db: Database,
    team: Team,
    audit: InMemoryAuditLogger,
    fake_clock: FakeClock,
) -> None:
    target = await _session_of(db, team.bruno, team.org, fake_clock)
    personal = await _session_of(db, team.bruno, team.bruno, fake_clock)
    other_member = await _session_of(db, team.ana, team.org, fake_clock)
    audit.events.clear()

    res = await client.delete(f"{team.url}/members/{team.bruno}", headers=_as(team.ana))

    assert (res.status_code, res.content) == (204, b"")
    assert await _roles(db, team.org) == {team.ana: Role.ADMIN}
    assert await _revocations(db) == {
        target: RevokeReason.MEMBERSHIP_REMOVED,
        personal: None,
        other_member: None,
    }
    assert _events(audit) == [
        (
            "auth.membership.removed",
            "success",
            team.ana,
            {"member_user_id": team.bruno, "by": "admin", "sessions_revoked": 1},
        )
    ]


async def test_member_leaves(
    client: AsyncClient,
    db: Database,
    team: Team,
    audit: InMemoryAuditLogger,
    fake_clock: FakeClock,
) -> None:
    token = await _session_of(db, team.bruno, team.org, fake_clock)
    audit.events.clear()

    res = await client.post(f"{team.url}/leave", headers=_as(team.bruno))

    assert res.status_code == 204
    assert await _roles(db, team.org) == {team.ana: Role.ADMIN}
    assert await _revocations(db) == {token: RevokeReason.MEMBERSHIP_REMOVED}
    assert _events(audit) == [
        (
            "auth.membership.removed",
            "success",
            team.bruno,
            {"member_user_id": team.bruno, "by": "self", "sessions_revoked": 1},
        )
    ]
    # Quem saiu passa a ser de fora
    assert (await client.get(f"{team.url}/members", headers=_as(team.bruno))).json() == NOT_FOUND


async def test_admin_removes_itself_when_another_admin_remains(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    await client.patch(
        f"{team.url}/members/{team.bruno}", json={"role": "admin"}, headers=_as(team.ana)
    )

    res = await client.delete(f"{team.url}/members/{team.ana}", headers=_as(team.ana))

    assert res.status_code == 204
    assert await _roles(db, team.org) == {team.bruno: Role.ADMIN}
    assert audit.events[-1].metadata["by"] == "self"


async def test_failed_revocation_keeps_the_membership(
    client: AsyncClient,
    db: Database,
    team: Team,
    audit: InMemoryAuditLogger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(*_args: Any, **_kwargs: Any) -> int:
        raise RuntimeError("falha na revogação")

    monkeypatch.setattr(SqlAlchemyRefreshTokenRepository, "revoke_for_tenant_member", boom)
    audit.events.clear()

    res = await client.delete(f"{team.url}/members/{team.bruno}", headers=_as(team.ana))

    assert res.status_code == 500
    assert await _roles(db, team.org) == {team.ana: Role.ADMIN, team.bruno: Role.MEMBER}
    assert audit.events == []


# --- deadlock ---


def _fail_lock(monkeypatch: pytest.MonkeyPatch, times: int) -> list[int]:
    original = SqlAlchemyOrganizationRepository.lock_organization
    calls: list[int] = []

    async def flaky(
        self: SqlAlchemyOrganizationRepository, organization_id: int
    ) -> list[MembershipEntity] | None:
        calls.append(organization_id)
        if len(calls) <= times:
            raise TransientConflictError(1213)
        return await original(self, organization_id)

    monkeypatch.setattr(SqlAlchemyOrganizationRepository, "lock_organization", flaky)
    return calls


async def test_one_deadlock_is_retried(
    client: AsyncClient, db: Database, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _fail_lock(monkeypatch, times=1)

    res = await client.delete(f"{team.url}/members/{team.bruno}", headers=_as(team.ana))

    assert (res.status_code, len(calls)) == (204, 2)
    assert await _roles(db, team.org) == {team.ana: Role.ADMIN}


async def test_persistent_deadlock_is_503(
    client: AsyncClient,
    db: Database,
    team: Team,
    audit: InMemoryAuditLogger,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _fail_lock(monkeypatch, times=2)
    audit.events.clear()

    res = await client.delete(f"{team.url}/members/{team.bruno}", headers=_as(team.ana))

    assert (res.status_code, len(calls)) == (503, 2)
    assert res.headers["Retry-After"] == "1"
    assert res.json()["detail"]["code"] == "try_again"
    assert len(await _roles(db, team.org)) == 2
    assert audit.events == []


def _fail_commit(monkeypatch: pytest.MonkeyPatch, errno: int) -> list[int]:
    """Só o primeiro COMMIT falha, como o driver do MySQL falharia"""
    original = AsyncSession.commit
    calls: list[int] = []

    async def commit(self: AsyncSession) -> None:
        calls.append(errno)
        if len(calls) == 1:
            raise OperationalError("COMMIT", {}, Exception(errno, "erro simulado"))
        await original(self)

    monkeypatch.setattr(AsyncSession, "commit", commit)
    return calls


@pytest.mark.parametrize(
    ("errno", "status", "commits"),
    # 1213 repete a unidade inteira; 1205 (lock wait) não se repete
    [(1213, 201, 2), (1205, 500, 1)],
)
async def test_only_deadlock_is_retried_by_the_adapter(
    client: AsyncClient,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
    errno: int,
    status: int,
    commits: int,
) -> None:
    ana = await _user(db, "ana@example.com")
    calls = _fail_commit(monkeypatch, errno)

    res = await client.post(
        "/organizations", json={"cnpj": CNPJ, "legal_name": "X"}, headers=_as(ana)
    )
    monkeypatch.undo()

    assert (res.status_code, len(calls)) == (status, commits)
    assert await _count(db, Organization) == (1 if status == 201 else 0)


# --- contrato e auditoria ---


def test_openapi_declares_the_seven_operations(settings: Settings) -> None:
    paths = create_app(settings=settings).openapi()["paths"]

    declared = sorted(
        f"{method.upper()} {path}"
        for path, operations in paths.items()
        if path.startswith("/organizations")
        for method in operations
    )

    assert declared == [
        "DELETE /organizations/{organization_id}/members/{member_user_id}",
        "GET /organizations",
        "GET /organizations/{organization_id}/members",
        "PATCH /organizations/{organization_id}/members/{member_user_id}",
        "POST /organizations",
        "POST /organizations/{organization_id}/leave",
        "POST /organizations/{organization_id}/members",
    ]


async def test_audit_never_carries_email_cnpj_or_name(
    client: AsyncClient, db: Database, team: Team, audit: InMemoryAuditLogger
) -> None:
    url = f"{team.url}/members"
    # Percorre sucessos e recusas de todas as ações
    await client.post(
        "/organizations", json={"cnpj": CNPJ, "legal_name": LEGAL_NAME}, headers=_as(team.carla)
    )
    await _add(client, team.carla, team.org, "carla@example.com")
    await _add(client, team.ana, team.org, "ninguem@example.com")
    await _add(client, team.ana, team.org, "bruno@example.com")
    await _add(client, team.bruno, team.org, "carla@example.com")
    await client.post(f"{team.url}/leave", headers=_as(team.ana))
    await _add(client, team.ana, team.org, "carla@example.com")
    await client.patch(f"{url}/{team.carla}", json={"role": "admin"}, headers=_as(team.ana))
    await client.delete(f"{url}/{team.carla}", headers=_as(team.ana))
    await client.post(f"{team.url}/leave", headers=_as(team.bruno))

    assert {(e.action, e.outcome.value) for e in audit.events} == {
        ("auth.organization.created", "success"),
        ("auth.organization.created", "failure"),
        ("auth.organization.access_denied", "failure"),
        ("auth.membership.added", "success"),
        ("auth.membership.added", "failure"),
        ("auth.membership.role_changed", "success"),
        ("auth.membership.removed", "success"),
        ("auth.membership.removed", "failure"),
    }
    assert {e.service for e in audit.events} == {"auth"}
    dumped = json.dumps([e.model_dump(mode="json") for e in audit.events], ensure_ascii=False)
    for secret in ("@", CNPJ, "11.222.333", LEGAL_NAME, "Ana", "Bruno", "Carla"):
        assert secret not in dumped, secret
