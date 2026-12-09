"""Corridas da #104 contra MySQL real: a organização nunca fica sem admin (RF23)

O SQLite ignora o `FOR UPDATE`, então a invariante só se prova aqui. O teste determinístico
segura a transação de um admin aberta (SQL cru) e confere que a do outro espera; o `xfail`
repete o cenário com um repositório sem lock e mostra a organização ficando sem admin.
"""

import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Any

import pymysql
import pytest
from auth_test_data import user_columns
from sqlalchemy import delete, func, select

from auth_service.adapters.clock import SystemClock
from auth_service.adapters.repositories import (
    SqlAlchemyOrganizationRepository,
    SqlAlchemyRefreshTokenRepository,
    SqlAlchemyUserRepository,
)
from auth_service.domain.cnpj import parse_cnpj
from auth_service.domain.entities import RequestContext
from auth_service.domain.errors import (
    AlreadyMemberError,
    CnpjAlreadyRegisteredError,
    DomainError,
    ForbiddenError,
    InvalidCnpjError,
    LastAdminError,
    OrganizationNotFoundError,
)
from auth_service.domain.organization import MembershipEntity
from auth_service.models import (
    Organization,
    OrganizationMembership,
    RefreshToken,
    RevokeReason,
    Tenant,
    TenantKind,
    User,
    UserStatus,
)
from auth_service.use_cases.organizations import (
    AddMember,
    AddMemberCommand,
    ChangeMemberRole,
    ChangeMemberRoleCommand,
    CreateOrganization,
    CreateOrganizationCommand,
    LeaveOrganization,
    RemoveMember,
    RemoveMemberCommand,
)
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR, Role

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
CTX = RequestContext(actor_ip="203.0.113.7")
REPETITIONS = 20
WAIT_TIMEOUT_SECONDS = 10.0


def _cnpj(seed: int) -> str:
    """CNPJ válido e distinto por seed"""
    base = f"{seed:08d}0001"
    for suffix in range(100):
        try:
            return parse_cnpj(f"{base}{suffix:02d}").value
        except InvalidCnpjError:
            continue
    raise AssertionError(base)


class Harness:
    """Cada chamada abre a própria sessão, como duas requisições em paralelo"""

    def __init__(
        self,
        db: Database,
        repository: type[SqlAlchemyOrganizationRepository] = SqlAlchemyOrganizationRepository,
    ) -> None:
        self.db = db
        self.repository = repository
        self.audit = InMemoryAuditLogger()
        self.clock = SystemClock()

    async def user(self, email: str) -> int:
        async with self.db.session_factory() as session:
            user = User(
                **user_columns(email),
                status=UserStatus.ACTIVE,
                email_verified_at=self.clock.now(),
            )
            session.add(user)
            await session.commit()
            return user.id

    async def create(self, actor: int, cnpj: str) -> int:
        async with self.db.session_factory() as session:
            organization = await CreateOrganization(
                self.repository(session), self.audit, self.clock
            ).execute(CreateOrganizationCommand(actor, cnpj, "Escritório", None), CTX)
            return organization.id

    async def add(self, actor: int, org: int, email: str, role: Role = Role.MEMBER) -> None:
        async with self.db.session_factory() as session:
            await AddMember(
                self.repository(session),
                SqlAlchemyUserRepository(session),
                self.audit,
                self.clock,
            ).execute(AddMemberCommand(actor, org, email, role), CTX)

    async def remove(self, actor: int, org: int, target: int) -> None:
        async with self.db.session_factory() as session:
            await RemoveMember(
                self.repository(session),
                SqlAlchemyRefreshTokenRepository(session),
                self.audit,
                self.clock,
            ).execute(RemoveMemberCommand(actor, org, target), CTX)

    async def leave(self, actor: int, org: int) -> None:
        async with self.db.session_factory() as session:
            await LeaveOrganization(
                self.repository(session),
                SqlAlchemyRefreshTokenRepository(session),
                self.audit,
                self.clock,
            ).execute(actor_id=actor, organization_id=org, ctx=CTX)

    async def demote(self, actor: int, org: int, target: int) -> None:
        async with self.db.session_factory() as session:
            await ChangeMemberRole(self.repository(session), self.audit, self.clock).execute(
                ChangeMemberRoleCommand(actor, org, target, Role.MEMBER), CTX
            )

    async def reset_admins(self, org: int, *admins: int) -> None:
        async with self.db.session_factory() as session:
            await session.execute(
                delete(OrganizationMembership).where(OrganizationMembership.organization_id == org)
            )
            session.add_all(
                OrganizationMembership(organization_id=org, user_id=user_id, role=Role.ADMIN)
                for user_id in admins
            )
            await session.commit()

    async def roles(self, org: int) -> dict[int, Role]:
        async with self.db.session_factory() as session:
            rows = await session.execute(
                select(OrganizationMembership.user_id, OrganizationMembership.role).where(
                    OrganizationMembership.organization_id == org
                )
            )
            return {user_id: role for user_id, role in rows}

    async def admins(self, org: int) -> list[int]:
        return [user_id for user_id, role in (await self.roles(org)).items() if role is Role.ADMIN]


@pytest.fixture
async def db(auth_database_url: str) -> AsyncIterator[Database]:
    database = Database(auth_database_url)
    yield database
    await database.dispose()


async def _two_admins(harness: Harness) -> tuple[int, int, int]:
    x = await harness.user("x@example.com")
    y = await harness.user("y@example.com")
    org = await harness.create(x, _cnpj(1))
    await harness.add(x, org, "y@example.com", Role.ADMIN)
    return x, y, org


# --- corrida determinística ---


def _lock_waited_table() -> str | None:
    """Tabela em que alguma transação está esperando lock agora"""
    # A root do MySQL descartável do make db-test: o auth_svc não lê o performance_schema
    with (
        pymysql.connect(host=HOST, port=PORT, user="root", password="root") as conn,
        conn.cursor() as cur,
    ):
        cur.execute(
            "SELECT l.OBJECT_NAME FROM performance_schema.data_lock_waits w "
            "JOIN performance_schema.data_locks l "
            "ON l.ENGINE_LOCK_ID = w.REQUESTING_ENGINE_LOCK_ID "
            "WHERE l.OBJECT_SCHEMA = 'veriditi' LIMIT 1"
        )
        row = cur.fetchone()
    return None if row is None else str(row[0])


async def _wait_until_blocked(task: asyncio.Task[None]) -> str:
    deadline = time.monotonic() + WAIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if table := _lock_waited_table():
            return table
        assert not task.done(), f"terminou sem esperar lock: {task.exception()!r}"
        await asyncio.sleep(0.02)
    raise AssertionError("nenhum lock wait dentro do prazo")


async def _x_leaves_while_y_is_being_removed(
    harness: Harness,
) -> tuple[str, BaseException | None, list[int], int]:
    """A (SQL cru, como o auth_svc) remove Y sem commitar; B é o `leave` real de X"""
    x, y, org = await _two_admins(harness)
    conn = pymysql.connect(
        host=HOST, port=PORT, user="auth_svc", password=AUTH_PASSWORD, database="veriditi"
    )
    try:
        with conn.cursor() as cur:
            conn.begin()
            cur.execute(
                "SELECT tenant_id FROM organizations WHERE tenant_id = %s FOR UPDATE", (org,)
            )
            cur.execute(
                "SELECT user_id FROM organization_memberships WHERE organization_id = %s "
                "ORDER BY user_id FOR UPDATE",
                (org,),
            )
            cur.execute(
                "DELETE FROM organization_memberships WHERE organization_id = %s AND user_id = %s",
                (org, y),
            )
            task = asyncio.create_task(harness.leave(x, org))
            waited_on = await _wait_until_blocked(task)
            conn.commit()
    finally:
        conn.close()
    (outcome,) = await asyncio.wait_for(
        asyncio.gather(task, return_exceptions=True), WAIT_TIMEOUT_SECONDS
    )
    return waited_on, outcome, await harness.admins(org), x


async def test_second_admin_waits_for_the_lock_and_gets_last_admin(db: Database) -> None:
    waited_on, outcome, admins, x = await _x_leaves_while_y_is_being_removed(Harness(db))

    assert waited_on == "organizations"
    assert isinstance(outcome, LastAdminError), repr(outcome)
    assert admins == [x]


class _RepositoryWithoutLock(SqlAlchemyOrganizationRepository):
    """Só para provar que o lock é necessário: mesma leitura, sem `FOR UPDATE`"""

    async def lock_organization(self, organization_id: int) -> list[MembershipEntity] | None:
        rows = await self._session.execute(
            select(OrganizationMembership.user_id, OrganizationMembership.role).where(
                OrganizationMembership.organization_id == organization_id
            )
        )
        return [MembershipEntity(user_id=user_id, role=role) for user_id, role in rows]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="sem FOR UPDATE a invariante cai")
async def test_without_the_lock_the_organization_loses_every_admin(db: Database) -> None:
    harness = Harness(db, _RepositoryWithoutLock)

    _, outcome, admins, x = await _x_leaves_while_y_is_being_removed(harness)

    assert admins == [x], f"admins no fim: {admins}; saída do leave: {outcome!r}"


# --- rodadas concorrentes ---

Race = Callable[[Harness, int, int, int], tuple[Awaitable[None], Awaitable[None]]]


@pytest.mark.parametrize(
    ("race", "loser_error"),
    [
        # Quem perde já foi removido: para ele a organização não existe mais
        (
            lambda h, x, y, org: (h.remove(x, org, y), h.remove(y, org, x)),
            OrganizationNotFoundError,
        ),
        # Os dois saem: o segundo é o último admin
        (lambda h, x, y, org: (h.leave(x, org), h.leave(y, org)), LastAdminError),
        # Quem perde já foi rebaixado: não tem mais `members:manage`
        (lambda h, x, y, org: (h.demote(x, org, y), h.demote(y, org, x)), ForbiddenError),
    ],
    ids=["remocoes-cruzadas", "dois-leaves", "rebaixamentos-cruzados"],
)
async def test_concurrent_admins_never_leave_the_organization_without_admin(
    db: Database, race: Race, loser_error: type[DomainError]
) -> None:
    harness = Harness(db)
    x, y, org = await _two_admins(harness)

    for _ in range(REPETITIONS):
        await harness.reset_admins(org, x, y)

        results = await asyncio.gather(*race(harness, x, y, org), return_exceptions=True)

        # Um deadlock (503) ou um DBAPIError apareceria aqui no lugar do erro esperado
        losers = [r for r in results if r is not None]
        assert len(losers) == 1 and isinstance(losers[0], loser_error), results
        assert len(await harness.admins(org)) == 1


async def test_adding_the_same_person_twice_at_once(db: Database) -> None:
    harness = Harness(db)
    x, y, org = await _two_admins(harness)

    for _ in range(REPETITIONS):
        await harness.reset_admins(org, x)

        results = await asyncio.gather(
            harness.add(x, org, "y@example.com"),
            harness.add(x, org, "y@example.com"),
            return_exceptions=True,
        )

        losers = [r for r in results if r is not None]
        assert len(losers) == 1 and isinstance(losers[0], AlreadyMemberError), results
        assert await harness.roles(org) == {x: Role.ADMIN, y: Role.MEMBER}


async def test_same_cnpj_at_once_creates_one_organization(db: Database) -> None:
    harness = Harness(db)
    x = await harness.user("x@example.com")
    y = await harness.user("y@example.com")

    for round_ in range(REPETITIONS):
        cnpj = _cnpj(round_ + 1)

        results = await asyncio.gather(
            harness.create(x, cnpj), harness.create(y, cnpj), return_exceptions=True
        )

        winners = [r for r in results if isinstance(r, int)]
        losers = [r for r in results if not isinstance(r, int)]
        assert len(winners) == 1 and winners[0] >= ORG_TENANT_ID_FLOOR, results
        assert len(losers) == 1 and isinstance(losers[0], CnpjAlreadyRegisteredError), results

    async with db.session_factory() as session:
        orphans = await session.scalar(
            select(func.count())
            .select_from(Tenant)
            .outerjoin(Organization, Organization.tenant_id == Tenant.id)
            .where(Tenant.kind == TenantKind.LEGAL_ENTITY, Organization.tenant_id.is_(None))
        )
    assert orphans == 0


# --- o caminho completo como auth_svc ---


async def test_removal_revokes_the_session_as_the_runtime_user(db: Database) -> None:
    harness = Harness(db)
    x, y, org = await _two_admins(harness)
    async with db.session_factory() as session:
        token = RefreshToken(
            user_id=y,
            tenant_id=org,
            token_hash=uuid.uuid4().hex * 2,
            family_id=uuid.uuid4(),
            expires_at=harness.clock.now() + timedelta(days=7),
        )
        session.add(token)
        await session.commit()

    await harness.demote(x, org, y)
    async with db.session_factory() as session:
        members: list[Any] = await SqlAlchemyOrganizationRepository(session).members_with_users(org)
    # No ENUM do MySQL a ordem é a da declaração: admin antes de member
    assert [(m.user_id, m.role) for m in members] == [(x, Role.ADMIN), (y, Role.MEMBER)]
    await harness.remove(x, org, y)

    async with db.session_factory() as session:
        reason = await session.scalar(
            select(RefreshToken.revoke_reason).where(RefreshToken.id == token.id)
        )
    assert reason is RevokeReason.MEMBERSHIP_REMOVED
    assert await harness.roles(org) == {x: Role.ADMIN}
