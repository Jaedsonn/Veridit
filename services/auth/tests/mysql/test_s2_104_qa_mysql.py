"""QA adversarial da #104 contra MySQL real: corridas misturadas, locks, deadlock e refresh"""

import asyncio
import itertools
import time
import uuid
from collections.abc import Awaitable
from datetime import timedelta
from typing import Any

import pymysql
import pytest
from sqlalchemy import select

from auth_service.adapters.repositories import (
    SqlAlchemyOrganizationRepository,
    SqlAlchemyRefreshTokenRepository,
    SqlAlchemyUserRepository,
)
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.domain.errors import (
    CnpjAlreadyRegisteredError,
    DomainError,
    InvalidRefreshTokenError,
    OrganizationNotFoundError,
    TransientConflictError,
)
from auth_service.models import OrganizationMembership, RefreshToken, RevokeReason
from auth_service.use_cases.authenticate_user import RefreshCommand, RefreshSession
from veriditi_common.db import Database
from veriditi_common.tenancy import Role

from .test_s2_104_organizations_mysql import (
    AUTH_PASSWORD,
    CTX,
    HOST,
    PORT,
    Harness,
    _cnpj,
    _two_admins,
    _wait_until_blocked,
    db,
)

__all__ = ["db"]
pytestmark = pytest.mark.mysql

OPS = ("leave", "demote_self", "remove_self", "demote_other", "remove_other")


def _op(h: Harness, name: str, me: int, other: int, org: int) -> Awaitable[None]:
    return {
        "leave": lambda: h.leave(me, org),
        "demote_self": lambda: h.demote(me, org, me),
        "remove_self": lambda: h.remove(me, org, me),
        "demote_other": lambda: h.demote(me, org, other),
        "remove_other": lambda: h.remove(me, org, other),
    }[name]()


def _unexpected(results: list[Any]) -> list[Any]:
    return [
        r
        for r in results
        if r is not None
        and (not isinstance(r, DomainError) or isinstance(r, TransientConflictError))
    ]


async def test_every_pair_of_admin_operations_keeps_an_admin(db: Database) -> None:
    h = Harness(db)
    x, y, org = await _two_admins(h)

    for first, second in itertools.product(OPS, OPS):
        for _ in range(4):
            await h.reset_admins(org, x, y)
            results = await asyncio.gather(
                _op(h, first, x, y, org), _op(h, second, y, x, org), return_exceptions=True
            )
            assert not _unexpected(results), (first, second, results)
            assert await h.admins(org), (first, second, results)


async def test_five_admins_acting_at_once_keep_one(db: Database) -> None:
    h = Harness(db)
    x, _, org = await _two_admins(h)
    admins = [x] + [await h.user(f"a{i}@example.com") for i in range(4)]

    for round_ in range(25):
        await h.reset_admins(org, *admins)
        calls = [
            _op(h, OPS[(round_ + i) % len(OPS)], me, admins[(i + 1) % 5], org)
            for i, me in enumerate(admins)
        ]
        results = await asyncio.gather(*calls, return_exceptions=True)
        assert not _unexpected(results), results
        assert await h.admins(org), results

        await h.reset_admins(org, *admins)
        results = await asyncio.gather(*(h.leave(me, org) for me in admins), return_exceptions=True)
        assert not _unexpected(results), results
        assert len(await h.admins(org)) == 1 and results.count(None) == 4, results


async def test_admin_being_removed_cannot_leave_a_late_write(db: Database) -> None:
    """Quem perde o vínculo antes do próprio lock não adiciona ninguém"""
    h = Harness(db)
    x, y, org = await _two_admins(h)
    z = await h.user("z@example.com")

    for _ in range(20):
        await h.reset_admins(org, x, y)
        removal, addition = await asyncio.gather(
            h.remove(y, org, x), h.add(x, org, "z@example.com"), return_exceptions=True
        )
        assert removal is None
        roles = await h.roles(org)
        if addition is None:
            assert z in roles
        else:
            assert isinstance(addition, OrganizationNotFoundError), addition
            assert z not in roles


def _raw(user: str = "auth_svc", password: str = AUTH_PASSWORD) -> pymysql.Connection:
    return pymysql.connect(host=HOST, port=PORT, user=user, password=password, database="veriditi")


async def _add_while_organization_is_locked(db: Database, writer: int, locked: int) -> None:
    """Trava a organização `locked` (SQL cru) e tenta adicionar alguém na `writer`"""
    h = Harness(db)
    owners = [await h.user(f"o{i}@example.com") for i in range(3)]
    orgs = [await h.create(owner, _cnpj(i + 1)) for i, owner in enumerate(owners)]
    await h.user("t@example.com")
    conn = _raw()
    try:
        with conn.cursor() as cur:
            conn.begin()
            cur.execute(
                "SELECT tenant_id FROM organizations WHERE tenant_id=%s FOR UPDATE",
                (orgs[locked],),
            )
            cur.execute(
                "SELECT user_id FROM organization_memberships WHERE organization_id=%s "
                "ORDER BY user_id FOR UPDATE",
                (orgs[locked],),
            )
            task = asyncio.create_task(h.add(owners[writer], orgs[writer], "t@example.com"))
            done, _ = await asyncio.wait({task}, timeout=3)
            conn.rollback()
            await asyncio.wait_for(task, 10)
            assert done, f"adição na organização {writer} esperou o lock da {locked}"
    finally:
        conn.close()


@pytest.mark.parametrize(("writer", "locked"), [(2, 1), (0, 2), (1, 0)])
async def test_lock_does_not_reach_these_organizations(
    db: Database, writer: int, locked: int
) -> None:
    await _add_while_organization_is_locked(db, writer, locked)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="gap lock dos vínculos: adicionar em N espera enquanto N+1 está travada",
)
async def test_lock_does_not_reach_the_previous_organization(db: Database) -> None:
    await _add_while_organization_is_locked(db, 0, 1)


async def test_neighbors_appending_and_prepending_at_once(db: Database) -> None:
    """Pior caso do gap lock: N insere no fim e N+1 no começo, no mesmo intervalo da PK"""
    h = Harness(db)
    low = [await h.user(f"low{i}@example.com") for i in range(4)]
    owners = [await h.user(f"o{i}@example.com") for i in range(8)]
    orgs = [await h.create(owner, _cnpj(i + 1)) for i, owner in enumerate(owners)]
    for i in range(4):
        await h.user(f"high{i}@example.com")
    unavailable = total = 0

    for _ in range(25):
        for owner, org in zip(owners, orgs, strict=True):
            await h.reset_admins(org, owner)
        results = await asyncio.gather(
            *(
                h.add(owner, org, f"{'high' if i % 2 == 0 else 'low'}{i // 2}@example.com")
                for i, (owner, org) in enumerate(zip(owners, orgs, strict=True))
            ),
            return_exceptions=True,
        )
        total += len(results)
        unavailable += sum(isinstance(r, TransientConflictError) for r in results)
        assert all(r is None or isinstance(r, TransientConflictError) for r in results), results
    assert len(low) == 4
    print(f"\nvizinhas append/prepend: adições={total} 503={unavailable}")
    assert unavailable <= total * 0.05


async def test_probing_missing_ids_does_not_starve_organization_creation(db: Database) -> None:
    """A sonda toma gap lock no fim do índice (onde nascem as organizações) até o ROLLBACK"""
    h = Harness(db)
    prober = await h.user("p@example.com")
    creator = await h.user("c@example.com")
    stop = asyncio.Event()
    probes = 0

    async def probe() -> None:
        nonlocal probes
        while not stop.is_set():
            with pytest.raises(OrganizationNotFoundError):
                await h.leave(prober, 2**62)
            probes += 1

    probers = [asyncio.create_task(probe()) for _ in range(12)]
    await asyncio.sleep(0.5)
    latencies: list[float] = []
    try:
        for i in range(25):
            started = time.monotonic()
            await asyncio.wait_for(h.create(creator, _cnpj(i + 1)), 15)
            latencies.append(time.monotonic() - started)
    finally:
        stop.set()
        await asyncio.gather(*probers)

    # Sem limiar de tempo (oscila sob carga): o teto de 15 s do wait_for já acusa a inanição
    print(f"\nsondas={probes} criação max={max(latencies):.3f}s média={sum(latencies) / 25:.3f}s")


async def test_concurrent_additions_across_neighbor_organizations(db: Database) -> None:
    """Organizações vizinhas na PK: o gap lock pode dar deadlock; o retry tem de absorver"""
    h = Harness(db)
    targets = [await h.user(f"t{i}@example.com") for i in range(8)]
    owners = [await h.user(f"o{i}@example.com") for i in range(8)]
    orgs = [await h.create(owner, _cnpj(i + 1)) for i, owner in enumerate(owners)]
    unavailable = total = 0

    for _ in range(15):
        for owner, org in zip(owners, orgs, strict=True):
            await h.reset_admins(org, owner)
        results = await asyncio.gather(
            *(
                h.add(owner, org, f"t{i}@example.com")
                for i, (owner, org) in enumerate(zip(owners, orgs, strict=True))
            ),
            return_exceptions=True,
        )
        total += len(results)
        unavailable += sum(isinstance(r, TransientConflictError) for r in results)
        assert all(r is None or isinstance(r, TransientConflictError) for r in results), results
    assert len(targets) == 8
    print(f"\nadições={total} 503={unavailable}")
    assert unavailable <= total * 0.05


async def test_ten_creations_of_the_same_cnpj(db: Database) -> None:
    h = Harness(db)
    users = [await h.user(f"u{i}@example.com") for i in range(10)]
    for round_ in range(10):
        results = await asyncio.gather(
            *(h.create(u, _cnpj(round_ + 1)) for u in users), return_exceptions=True
        )
        assert sum(isinstance(r, int) for r in results) == 1, results
        assert all(isinstance(r, int | CnpjAlreadyRegisteredError) for r in results), results


async def _token(h: Harness, user_id: int, tenant_id: int, raw_hash: str) -> int:
    async with h.db.session_factory() as session:
        token = RefreshToken(
            user_id=user_id,
            tenant_id=tenant_id,
            token_hash=raw_hash,
            family_id=uuid.uuid4(),
            expires_at=h.clock.now() + timedelta(days=7),
        )
        session.add(token)
        await session.commit()
        return token.id


async def _reasons(h: Harness) -> dict[int, tuple[int | None, RevokeReason | None]]:
    async with h.db.session_factory() as session:
        rows = await session.execute(
            select(RefreshToken.id, RefreshToken.tenant_id, RefreshToken.revoke_reason)
        )
        return {i: (t, r) for i, t, r in rows}


@pytest.mark.parametrize("holds", ["root_first_lock", "refresh_token"])
async def test_real_deadlock_reruns_the_whole_removal(db: Database, holds: str) -> None:
    """Deadlock de verdade, no lock ou já depois do DELETE: o retry refaz tudo"""
    locks: list[int] = []

    class Counting(SqlAlchemyOrganizationRepository):
        async def lock_organization(self, organization_id: int) -> Any:
            locks.append(organization_id)
            return await super().lock_organization(organization_id)

    h = Harness(db, Counting)
    x, y, org = await _two_admins(h)
    token = await _token(h, y, org, "a" * 64)
    # Peso para o InnoDB escolher o caso de uso como vítima
    ballast = [await h.user(f"b{i}@example.com") for i in range(30)]

    conn = _raw()
    try:
        with conn.cursor() as cur:
            conn.begin()
            for user_id in ballast:
                cur.execute("UPDATE users SET name = 'peso' WHERE id = %s", (user_id,))
            if holds == "root_first_lock":
                # Ordem invertida: vínculos antes da raiz
                cur.execute(
                    "SELECT user_id FROM organization_memberships "
                    "WHERE organization_id=%s FOR UPDATE",
                    (org,),
                )
            else:
                cur.execute("SELECT id FROM refresh_tokens WHERE id=%s FOR UPDATE", (token,))
            task = asyncio.create_task(h.remove(x, org, y))
            await _wait_until_blocked(task)
            await asyncio.to_thread(
                cur.execute,
                "SELECT tenant_id FROM organizations WHERE tenant_id=%s FOR UPDATE",
                (org,),
            )
            await asyncio.sleep(0.2)
            conn.commit()
    finally:
        conn.close()
    await asyncio.wait_for(task, 10)

    # _two_admins trava uma vez (AddMember); a remoção trava, é vítima e trava de novo
    assert locks == [org] * 3
    assert await h.roles(org) == {x: Role.ADMIN}
    assert (await _reasons(h))[token][1] is RevokeReason.MEMBERSHIP_REMOVED
    removed = [e for e in h.audit.events if e.action == "auth.membership.removed"]
    assert [(e.outcome.value, e.metadata["sessions_revoked"]) for e in removed] == [("success", 1)]


async def _refresh(
    h: Harness,
    issuer: PyJwtTokenIssuer,
    raw: str,
    repository: type[SqlAlchemyRefreshTokenRepository] = SqlAlchemyRefreshTokenRepository,
) -> None:
    async with h.db.session_factory() as session:
        await RefreshSession(
            SqlAlchemyUserRepository(session),
            repository(session),
            issuer,
            h.audit,
            h.clock,
            SqlAlchemyOrganizationRepository(session),
        ).execute(RefreshCommand(raw), CTX)


async def _personal_tenant(h: Harness, user_id: int) -> None:
    async with h.db.session_factory() as session:
        await SqlAlchemyOrganizationRepository(session).create_personal_tenant(
            user_id=user_id, now=h.clock.now(), commit=True
        )


async def _sessions(h: Harness, issuer: PyJwtTokenIssuer) -> tuple[int, int, int, str, int, int]:
    x, y, org = await _two_admins(h)
    await _personal_tenant(h, y)
    raw, hashed = issuer.generate_refresh_token()
    org_token = await _token(h, y, org, hashed)
    personal = await _token(h, y, y, "b" * 64)
    return x, y, org, raw, org_token, personal


async def test_refresh_after_removal_is_a_plain_401(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    h = Harness(db)
    x, y, org, raw, org_token, personal = await _sessions(h, token_issuer)
    await h.remove(x, org, y)

    with pytest.raises(Exception) as excinfo:
        await _refresh(h, token_issuer, raw)

    assert type(excinfo.value).__name__ == "InvalidRefreshTokenError"
    reasons = await _reasons(h)
    assert reasons[org_token][1] is RevokeReason.MEMBERSHIP_REMOVED
    assert reasons[personal][1] is None
    assert "auth.session.refresh_reuse_detected" not in [e.action for e in h.audit.events]


async def test_removal_during_refresh_is_not_reported_as_reuse(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    """A remoção entra logo depois da leitura do token. Desde a #105 ela não cabe mais entre o
    lock do vínculo e a rotação: ali ela espera o refresh (test_s2_105_context_mysql.py)"""
    h = Harness(db)
    x, y, org, raw, org_token, personal = await _sessions(h, token_issuer)

    class RemovedMidway(SqlAlchemyRefreshTokenRepository):
        async def get_by_hash(self, token_hash: str) -> Any:
            stored = await super().get_by_hash(token_hash)
            if stored is not None and stored.revoked_at is None:
                await h.remove(x, org, y)
            return stored

    with pytest.raises(InvalidRefreshTokenError):
        await _refresh(h, token_issuer, raw, RemovedMidway)

    reasons = await _reasons(h)
    assert reasons[org_token][1] is RevokeReason.MEMBERSHIP_REMOVED
    assert reasons[personal][1] is None
    assert "auth.session.refresh_reuse_detected" not in [e.action for e in h.audit.events]


async def test_refresh_and_removal_in_parallel_leave_no_live_org_session(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    """Independentemente de quem ganha, nenhum sucessor da organização sobrevive à remoção"""
    h = Harness(db)
    x, y, org = await _two_admins(h)
    outcomes: dict[str, int] = {}

    for _ in range(40):
        await h.reset_admins(org, x, y)
        async with h.db.session_factory() as session:
            await session.execute(RefreshToken.__table__.delete())
            await session.commit()
        raw, hashed = token_issuer.generate_refresh_token()
        await _token(h, y, org, hashed)

        refresh, removal = await asyncio.gather(
            _refresh(h, token_issuer, raw), h.remove(x, org, y), return_exceptions=True
        )

        key = f"refresh={type(refresh).__name__} removal={type(removal).__name__}"
        outcomes[key] = outcomes.get(key, 0) + 1
        if removal is None:
            async with h.db.session_factory() as session:
                alive = await session.scalar(
                    select(RefreshToken.id).where(
                        RefreshToken.tenant_id == org, RefreshToken.revoked_at.is_(None)
                    )
                )
                member = await session.get(OrganizationMembership, (org, y))
            assert member is None
            assert alive is None, outcomes
    print(f"\n{outcomes}")
