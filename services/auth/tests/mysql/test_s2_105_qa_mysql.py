"""QA #105 contra MySQL real: revogações no meio de um refresh, invariantes sob concorrência e a
falha do `ALTER` da 0012"""

import asyncio
import importlib.util
import random
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

import pymysql
import pytest
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from auth_service.adapters.repositories import SqlAlchemyRefreshTokenRepository
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.domain.errors import (
    InvalidRefreshTokenError,
    NotAMemberError,
    TransientConflictError,
)
from auth_service.models import RevokeReason
from auth_service.use_cases.authenticate_user import LogoutCommand, LogoutUser
from veriditi_common.db import Database

from .conftest import ALEMBIC_INI, HOST, MIGRATOR_PASSWORD, PORT
from .test_s2_104_organizations_mysql import CTX, Harness, db
from .test_s2_105_context_mysql import World, _raw

__all__ = ["db"]
pytestmark = pytest.mark.mysql


def _after_first_read(run: Callable[[], Awaitable[Any]]) -> Callable[[Any], None]:
    """`run` commita logo depois de o refresh ler o token, antes de qualquer lock ou escrita"""

    def wrap(session: Any) -> None:
        scalar = session.scalar
        done = False

        async def hooked(*args: Any, **kwargs: Any) -> Any:
            nonlocal done
            result = await scalar(*args, **kwargs)
            if not done:
                done = True
                await run()
            return result

        session.scalar = hooked

    return wrap


def _reason(token_id: int) -> str | None:
    with _raw() as conn, conn.cursor() as cur:
        cur.execute("SELECT revoke_reason FROM refresh_tokens WHERE id = %s", (token_id,))
        row = cur.fetchone()
    assert row is not None
    return row[0]


async def _logout(w: World, raw: str) -> None:
    async with w.h.db.session_factory() as session:
        await LogoutUser(
            SqlAlchemyRefreshTokenRepository(session), w.issuer, w.h.audit, w.h.clock
        ).execute(LogoutCommand(raw), CTX)


async def _revoke_all(w: World, reason: RevokeReason) -> None:
    """O que a troca (`logout`) e a redefinição de senha fazem com as sessões"""
    async with w.h.db.session_factory() as session:
        await SqlAlchemyRefreshTokenRepository(session).revoke_all_for_user(
            w.y, reason=reason, revoked_at=w.h.clock.now()
        )


@pytest.mark.parametrize("in_org", [True, False], ids=["organizacao", "pessoal"])
@pytest.mark.parametrize("ending", ["logout", "password_change", "password_reset"])
async def test_revocation_during_a_refresh_is_a_plain_401(
    db: Database, token_issuer: PyJwtTokenIssuer, ending: str, in_org: bool
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=in_org)
    calls = {
        "logout": lambda: _logout(w, w.raw),
        "password_change": lambda: _revoke_all(w, RevokeReason.LOGOUT),
        "password_reset": lambda: _revoke_all(w, RevokeReason.PASSWORD_RESET),
    }

    with pytest.raises(InvalidRefreshTokenError) as error:
        await w.refresh(_after_first_read(calls[ending]))

    assert type(error.value) is InvalidRefreshTokenError
    assert w.live() == []
    assert not w.reused()


async def test_refresh_does_not_revoke_a_session_that_left_the_organization(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    w = await World(Harness(db), token_issuer).build(in_org=True)

    async def switch_away_then_leave() -> None:
        await w.switch(w.y)
        await w.h.leave(w.y, w.org)

    with suppress(InvalidRefreshTokenError):
        await w.refresh(_after_first_read(switch_away_then_leave))

    assert w.live() == [w.y], _reason(w.token_id)


async def test_concurrent_removal_logout_switches_and_refreshes_keep_the_invariants(
    db: Database, token_issuer: PyJwtTokenIssuer
) -> None:
    """Nenhuma sessão viva na organização depois da remoção, nenhum reuso e nenhum erro cru"""
    h = Harness(db)
    w = await World(h, token_issuer).build(in_org=True)
    expected = (InvalidRefreshTokenError, NotAMemberError, TransientConflictError)
    rng = random.Random(105)

    for _ in range(25):
        await h.reset_admins(w.org, w.x, w.y)
        with _raw() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM refresh_tokens WHERE user_id = %s", (w.y,))
            conn.commit()
        views = []
        for tenant in (w.org, w.y, w.org, w.y):
            await w.new_session(tenant)
            view = World(h, token_issuer)
            view.x, view.y, view.org, view.raw, view.family = w.x, w.y, w.org, w.raw, w.family
            views.append(view)
        first, second, third, fourth = views
        calls: list[Callable[[], Awaitable[None]]] = [
            first.refresh,
            lambda s=first: s.switch(w.y),
            second.refresh,
            lambda s=second: s.switch(w.org),
            third.refresh,
            lambda s=third: _logout(w, s.raw),
            lambda s=fourth: s.switch(w.org),
            fourth.refresh,
            lambda: h.remove(w.x, w.org, w.y),
        ]
        rng.shuffle(calls)

        results = await asyncio.gather(*(call() for call in calls), return_exceptions=True)

        raw_errors = [r for r in results if r is not None and not isinstance(r, expected)]
        assert raw_errors == []
        assert w.org not in w.live()
        assert not w.reused()


def test_failed_alter_of_0012_turns_foreign_key_checks_back_on(migrated: Config) -> None:
    """Um NULL gravado entre o backfill e o `ALTER` faz o `ALTER` falhar: a sessão volta ao
    normal e rodar de novo conclui"""
    path = next((ALEMBIC_INI.parent / "migrations" / "versions").glob("*_0012_*.py"))
    spec = importlib.util.spec_from_file_location("qa_migration_0012", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine(f"mysql+pymysql://migrator:{MIGRATOR_PASSWORD}@{HOST}:{PORT}/veriditi")
    checks = text("SELECT @@session.foreign_key_checks")
    try:
        with (
            engine.connect() as connection,
            Operations.context(MigrationContext.configure(connection)),
        ):
            migration.downgrade()
            _insert_token_without_tenant()

            with pytest.raises(DBAPIError):
                migration._set_nullable(False)

            assert connection.execute(checks).scalar() == 1
            connection.rollback()

            migration.upgrade()
            connection.commit()
            assert connection.execute(checks).scalar() == 1
            left = text("SELECT COUNT(*) FROM refresh_tokens WHERE tenant_id IS NULL")
            assert connection.execute(left).scalar() == 0
    finally:
        engine.dispose()


def _insert_token_without_tenant() -> None:
    with (
        pymysql.connect(
            host=HOST, port=PORT, user="migrator", password=MIGRATOR_PASSWORD,
            database="veriditi", autocommit=True,
        ) as conn,
        conn.cursor() as cur,
    ):  # fmt: skip
        cur.execute(
            "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac) "
            "VALUES ('qa105@example.com', 'QA', 'x', 'common', 'x', SHA2('qa105', 256))"
        )
        cur.execute(
            "INSERT INTO refresh_tokens (user_id, token_hash, family_id, expires_at) "
            "VALUES (LAST_INSERT_ID(), SHA2('qa105', 256), UUID(), NOW(6))"
        )
