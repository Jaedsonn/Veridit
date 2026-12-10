"""#105 contra MySQL real: locks compartilhados do refresh e da troca de contexto, corridas e GRANTs

As conexões são do `auth_svc`: o que passa aqui prova também que `FOR SHARE` e os UPDATEs cabem
nos privilégios de runtime.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pymysql
import pytest

from auth_service.adapters.repositories import (
    SqlAlchemyOrganizationRepository,
    SqlAlchemyRefreshTokenRepository,
    SqlAlchemyUserRepository,
)
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.domain.errors import (
    InvalidRefreshTokenError,
    NotAMemberError,
    RefreshTokenReuseDetectedError,
)
from auth_service.models import RefreshToken, RevokeReason
from auth_service.use_cases.authenticate_user import (
    RefreshCommand,
    RefreshSession,
    SwitchContext,
    SwitchContextCommand,
)
from veriditi_common.db import Database
from veriditi_common.tenancy import Role

from .test_s2_104_organizations_mysql import (
    AUTH_PASSWORD,
    CTX,
    HOST,
    PORT,
    Harness,
    _two_admins,
    _wait_until_blocked,
    db,
)

__all__ = ["db"]
pytestmark = pytest.mark.mysql

REUSE = "auth.session.refresh_reuse_detected"


class World:
    """Y é admin de `org`, ao lado de X, e tem uma sessão (`family`) no tenant pedido"""

    def __init__(self, h: Harness, issuer: PyJwtTokenIssuer) -> None:
        self.h = h
        self.issuer = issuer

    async def build(self, *, in_org: bool) -> "World":
        self.x, self.y, self.org = await _two_admins(self.h)
        async with self.h.db.session_factory() as session:
            await SqlAlchemyOrganizationRepository(session).create_personal_tenant(
                user_id=self.y, now=self.h.clock.now(), commit=True
            )
        await self.new_session(self.org if in_org else self.y)
        return self

    async def new_session(self, tenant_id: int) -> None:
        self.raw, hashed = self.issuer.generate_refresh_token()
        self.family = uuid.uuid4()
        async with self.h.db.session_factory() as session:
            token = RefreshToken(
                user_id=self.y,
                tenant_id=tenant_id,
                token_hash=hashed,
                family_id=self.family,
                expires_at=self.h.clock.now() + timedelta(days=7),
            )
            session.add(token)
            await session.commit()
            self.token_id = token.id

    async def refresh(self, wrap: Callable[[Any], None] | None = None) -> None:
        async with self.h.db.session_factory() as session:
            if wrap:
                wrap(session)
            await RefreshSession(
                SqlAlchemyUserRepository(session),
                SqlAlchemyRefreshTokenRepository(session),
                self.issuer,
                self.h.audit,
                self.h.clock,
                SqlAlchemyOrganizationRepository(session),
            ).execute(RefreshCommand(self.raw), CTX)

    async def switch(self, target: int, wrap: Callable[[Any], None] | None = None) -> None:
        async with self.h.db.session_factory() as session:
            if wrap:
                wrap(session)
            await SwitchContext(
                SqlAlchemyUserRepository(session),
                SqlAlchemyRefreshTokenRepository(session),
                SqlAlchemyOrganizationRepository(session),
                self.issuer,
                self.h.audit,
                self.h.clock,
            ).execute(SwitchContextCommand(self.y, str(self.family), self.y, target, self.raw), CTX)

    def live(self) -> list[int]:
        """Tenants das sessões vivas de Y (leitura em conexão nova, sem snapshot velho)"""
        with _raw() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT tenant_id FROM refresh_tokens WHERE user_id = %s AND revoked_at IS NULL "
                "ORDER BY id",
                (self.y,),
            )
            return [row[0] for row in cur.fetchall()]

    def reused(self) -> bool:
        return REUSE in [e.action for e in self.h.audit.events]


def _raw() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST, port=PORT, user="auth_svc", password=AUTH_PASSWORD, database="veriditi"
    )


def _before_commit(
    run: Callable[[], Awaitable[Any]], *, flush: bool, seen: list[asyncio.Task[Any]]
) -> Callable[[Any], None]:
    """No primeiro COMMIT da sessão, dispara `run` e só commita depois que ele ficar bloqueado:
    a outra requisição chega com os locks desta ainda presos"""

    def wrap(session: Any) -> None:
        commit = session.commit

        async def paused() -> None:
            if not seen:
                if flush:
                    await session.flush()
                seen.append(asyncio.create_task(run()))
                await _wait_until_blocked(seen[0])
            await commit()

        session.commit = paused

    return wrap


def _remove_uncommitted(cur: pymysql.cursors.Cursor, org: int, user_id: int) -> None:
    """A remoção da #104 em SQL cru, na mesma ordem de locks"""
    cur.execute("SELECT tenant_id FROM organizations WHERE tenant_id = %s FOR UPDATE", (org,))
    cur.execute(
        "SELECT user_id FROM organization_memberships WHERE organization_id = %s "
        "ORDER BY user_id FOR UPDATE",
        (org,),
    )
    cur.execute(
        "DELETE FROM organization_memberships WHERE organization_id = %s AND user_id = %s",
        (org, user_id),
    )
    cur.execute(
        "UPDATE refresh_tokens SET revoked_at = NOW(6), revoke_reason = 'membership_removed' "
        "WHERE tenant_id = %s AND user_id = %s AND revoked_at IS NULL",
        (org, user_id),
    )


async def _while_removing(w: World, call: Callable[[], Awaitable[None]]) -> asyncio.Task[None]:
    conn = _raw()
    try:
        with conn.cursor() as cur:
            conn.begin()
            _remove_uncommitted(cur, w.org, w.y)
            task = asyncio.create_task(call())
            assert await _wait_until_blocked(task) == "organizations"
            conn.commit()
    finally:
        conn.close()
    await asyncio.wait({task}, timeout=10)
    return task


# --- remoção x refresh e x troca de contexto ---


async def test_refresh_waits_for_the_removal_and_gets_a_plain_401(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=True)

    task = await _while_removing(w, w.refresh)

    assert isinstance(task.exception(), InvalidRefreshTokenError), task.exception()
    assert w.live() == []
    assert not w.reused()


async def test_removal_waits_for_the_refresh_and_revokes_the_successor(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=True)
    seen: list[asyncio.Task[Any]] = []

    await w.refresh(_before_commit(lambda: w.h.remove(w.x, w.org, w.y), flush=True, seen=seen))
    await asyncio.wait_for(seen[0], 10)

    assert w.live() == []
    assert not w.reused()


async def test_switch_waits_for_the_removal_and_is_refused(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=False)

    task = await _while_removing(w, lambda: w.switch(w.org))

    assert isinstance(task.exception(), NotAMemberError), task.exception()
    assert w.live() == [w.y]


async def test_removal_waits_for_the_switch_and_revokes_the_session(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=False)
    seen: list[asyncio.Task[Any]] = []

    await w.switch(
        w.org, _before_commit(lambda: w.h.remove(w.x, w.org, w.y), flush=False, seen=seen)
    )
    await asyncio.wait_for(seen[0], 10)

    assert w.live() == []


# --- troca de contexto x refresh ---


@pytest.mark.parametrize("flush", [True, False], ids=["sucessor_inserido", "so_revogado"])
async def test_switch_during_a_rotation_reaches_the_successor(
    db: Database, token_issuer: PyJwtTokenIssuer, flush: bool
) -> None:
    """A troca espera o lock do token velho; o sucessor não pode escapar dela nem virar 401"""
    w = await World(Harness(db), token_issuer).build(in_org=False)
    seen: list[asyncio.Task[Any]] = []

    await w.refresh(_before_commit(lambda: w.switch(w.org), flush=flush, seen=seen))
    await asyncio.wait_for(seen[0], 10)

    assert w.live() == [w.org]
    assert not w.reused()


async def test_refresh_waiting_for_a_switch_keeps_the_new_tenant(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    """A rotação condicionada ao tenant lido atualiza 0 linhas, relê e repete no tenant novo"""
    w = await World(Harness(db), token_issuer).build(in_org=False)
    seen: list[asyncio.Task[Any]] = []

    await w.switch(w.org, _before_commit(w.refresh, flush=False, seen=seen))
    await asyncio.wait_for(seen[0], 10)

    assert w.live() == [w.org]
    assert not w.reused()


async def test_switch_and_refresh_in_parallel(db: Database, token_issuer: PyJwtTokenIssuer) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=False)
    target = w.org
    switched_after_refresh = 0

    for _ in range(40):
        with _raw() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM refresh_tokens WHERE user_id = %s", (w.y,))
            conn.commit()
        await w.new_session(w.y if target == w.org else w.org)

        before = w.live()
        results = await asyncio.gather(w.refresh(), w.switch(target), return_exceptions=True)

        assert results[0] is None, results
        if results[1] is None:
            assert w.live() == [target]
        else:
            # O refresh terminou antes: o token que a troca apresentou já estava rotacionado
            assert isinstance(results[1], InvalidRefreshTokenError), results
            assert w.live() == before
            switched_after_refresh += 1
        target = w.y if target == w.org else w.org
    assert not w.reused()
    print(f"\ntrocas recusadas por token já rotacionado: {switched_after_refresh}/40")


@pytest.mark.parametrize("in_org", [True, False], ids=["organizacao", "pessoal"])
async def test_two_refreshes_of_the_same_token_are_still_reuse(
    db: Database, token_issuer: PyJwtTokenIssuer, in_org: bool
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=in_org)

    for _ in range(20):
        await w.new_session(w.org if in_org else w.y)
        results = await asyncio.gather(w.refresh(), w.refresh(), return_exceptions=True)

        kinds = sorted(type(r).__name__ for r in results)
        assert kinds == ["NoneType", RefreshTokenReuseDetectedError.__name__], results
        assert w.live() == []


async def test_removal_switch_and_refresh_in_parallel_leave_no_live_org_session(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    h = Harness(db)
    w = await World(h, token_issuer).build(in_org=True)
    outcomes: dict[str, int] = {}

    for round_ in range(30):
        await h.reset_admins(w.org, w.x, w.y)
        with _raw() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM refresh_tokens WHERE user_id = %s", (w.y,))
            conn.commit()
        await w.new_session(w.org if round_ % 2 else w.y)

        results = await asyncio.gather(
            w.refresh(), w.switch(w.org), h.remove(w.x, w.org, w.y), return_exceptions=True
        )

        key = "/".join(type(r).__name__ for r in results)
        outcomes[key] = outcomes.get(key, 0) + 1
        assert results[2] is None, results
        assert w.org not in w.live(), outcomes
    print(f"\n{outcomes}")
    assert not w.reused()


# --- locks e privilégios ---


async def test_refreshes_of_the_same_organization_do_not_block_each_other(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=True)
    conn = _raw()
    try:
        with conn.cursor() as cur:
            conn.begin()
            cur.execute(
                "SELECT tenant_id FROM organizations WHERE tenant_id = %s FOR SHARE", (w.org,)
            )
            cur.execute(
                "SELECT role FROM organization_memberships "
                "WHERE organization_id = %s AND user_id = %s FOR SHARE",
                (w.org, w.y),
            )
            assert cur.fetchall() == (("admin",),)

            # A troca primeiro: o refresh rotaciona o token que ela apresenta
            await asyncio.wait_for(w.switch(w.org), 5)
            await asyncio.wait_for(w.refresh(), 5)
            conn.rollback()
    finally:
        conn.close()


async def test_shared_lock_returns_the_committed_role(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    """Leitura travada: vê o papel commitado depois do início da transação, não o snapshot"""
    h = Harness(db)
    w = await World(h, token_issuer).build(in_org=True)
    async with db.session_factory() as session:
        await SqlAlchemyUserRepository(session).get_by_id(w.y)  # abre o snapshot
        await h.demote(w.x, w.org, w.y)
        orgs = SqlAlchemyOrganizationRepository(session)

        assert await orgs.lock_membership_shared(w.org, w.y) is Role.MEMBER
        assert await orgs.lock_membership_shared(w.org + 999, w.y) is None


async def test_repeating_the_same_tenant_still_counts_the_row(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=True)

    await w.switch(w.org)
    await w.switch(w.org)

    assert w.live() == [w.org]


def test_switch_uses_the_user_index(migrated: object) -> None:
    with _raw() as conn, conn.cursor() as cur:
        cur.execute(
            "EXPLAIN UPDATE refresh_tokens SET tenant_id = 1 WHERE user_id = 1 "
            "AND family_id = 'x' AND revoked_at IS NULL AND expires_at > NOW(6)"
        )
        plan = dict(zip([c[0] for c in cur.description], cur.fetchone(), strict=True))
    assert plan["key"] == "ix_refresh_tokens_user_id_revoked_at", plan


async def test_removed_member_keeps_the_personal_session_working(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    h = Harness(db)
    w = await World(h, token_issuer).build(in_org=False)
    await h.remove(w.x, w.org, w.y)

    await w.refresh()

    assert w.live() == [w.y]
    with _raw() as conn, conn.cursor() as cur:
        cur.execute("SELECT revoke_reason FROM refresh_tokens WHERE id = %s", (w.token_id,))
        assert cur.fetchone() == (RevokeReason.ROTATED.value,)
