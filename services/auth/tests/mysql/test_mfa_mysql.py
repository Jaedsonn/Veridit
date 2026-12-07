"""MFA (#18) contra MySQL real: privilégio mínimo, trava exata na 5ª falha e corridas"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pymysql
import pytest
from auth_test_data import user_columns
from sqlalchemy import insert, select

from auth_service.adapters.repositories import (
    SqlAlchemyMfaChallengeRepository,
    SqlAlchemyMfaRepository,
)
from auth_service.models import MfaChallengePurpose, User
from veriditi_common.db import Database

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
TABLE_ACCESS_DENIED = 1142


@pytest.fixture
async def db(auth_database_url: str) -> AsyncIterator[Database]:
    database = Database(auth_database_url)
    yield database
    await database.dispose()


@pytest.fixture
async def user_id(db: Database) -> int:
    async with db.session_factory() as session:
        await session.execute(insert(User).values(**user_columns("mfa@example.com")))
        await session.commit()
        return int(await session.scalar(select(User.id)) or 0)


async def _challenge(db: Database, user_id: int) -> uuid.UUID:
    challenge_id = uuid.uuid4()
    async with db.session_factory() as session:
        await SqlAlchemyMfaChallengeRepository(session).create(
            challenge_id=challenge_id,
            user_id=user_id,
            purpose=MfaChallengePurpose.VERIFY,
            expires_at=NOW + timedelta(minutes=5),
            created_ip=None,
            now=NOW,
        )
    return challenge_id


@pytest.mark.parametrize("table", ["user_mfa", "mfa_recovery_codes", "mfa_challenges"])
def test_runtime_user_cannot_delete(auth_database_url: str, table: str) -> None:
    conn = pymysql.connect(
        host=HOST, port=PORT, user="auth_svc", password=AUTH_PASSWORD, database="veriditi"
    )
    with conn, conn.cursor() as cur, pytest.raises(pymysql.err.OperationalError) as exc:
        cur.execute(f"DELETE FROM {table}")
    assert exc.value.args[0] == TABLE_ACCESS_DENIED


async def test_challenge_locks_exactly_on_the_fifth_failure(db: Database, user_id: int) -> None:
    """O SET do MySQL é avaliado da esquerda para a direita: a ordem das colunas importa"""
    challenge_id = await _challenge(db, user_id)

    states = []
    for _ in range(5):
        async with db.session_factory() as session:
            updated = await SqlAlchemyMfaChallengeRepository(session).register_failure(
                challenge_id, max_attempts=5, now=NOW
            )
        states.append((updated.failed_attempts, updated.consumed_at is not None))

    assert states == [(1, False), (2, False), (3, False), (4, False), (5, True)]


async def test_concurrent_consumes_have_one_winner(db: Database, user_id: int) -> None:
    challenge_id = await _challenge(db, user_id)

    async def consume() -> bool:
        async with db.session_factory() as session:
            return await SqlAlchemyMfaChallengeRepository(session).consume(challenge_id, now=NOW)

    results = await asyncio.gather(*(consume() for _ in range(5)))
    assert sorted(results) == [False, False, False, False, True]


async def test_concurrent_totp_steps_and_recovery_codes_are_used_once(
    db: Database, user_id: int
) -> None:
    async with db.session_factory() as session:
        repo = SqlAlchemyMfaRepository(session)
        assert await repo.save_pending_secret(user_id, secret_enc=b"cifrado", now=NOW)
        assert await repo.enable(user_id, last_step=10, recovery_code_hashes=["a" * 64], now=NOW)
        # Ativo: setup novo não troca o segredo
        assert not await repo.save_pending_secret(user_id, secret_enc=b"outro", now=NOW)

    async def step() -> bool:
        async with db.session_factory() as session:
            return await SqlAlchemyMfaRepository(session).advance_step(user_id, step=11, now=NOW)

    async def recovery() -> bool:
        async with db.session_factory() as session:
            return await SqlAlchemyMfaRepository(session).consume_recovery_code(
                user_id, code_hash="a" * 64, now=NOW
            )

    assert sorted(await asyncio.gather(*(step() for _ in range(5)))).count(True) == 1
    assert sorted(await asyncio.gather(*(recovery() for _ in range(5)))).count(True) == 1
