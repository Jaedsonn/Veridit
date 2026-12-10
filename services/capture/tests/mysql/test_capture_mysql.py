"""Migration do capture contra MySQL real: privilégio mínimo e transições condicionais"""

import asyncio
import os
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pymysql
import pytest
from alembic import command
from alembic.config import Config

from capture_service.adapters.sqlalchemy_repo import SqlAlchemyCaptureRepository
from capture_service.config import get_settings
from capture_service.domain import Capture, CaptureStatus, CaptureType
from capture_service.ports import DuplicateCaptureError
from veriditi_common.db import Database

pytestmark = pytest.mark.mysql

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
RUNTIME = "capture_svc"
RUNTIME_PASSWORD = os.environ.get("CAPTURE_DB_PASSWORD", "c")
TABLE_ACCESS_DENIED = 1142
AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


@pytest.fixture
def migrated(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
    for key, value in {
        "DB_HOST": HOST,
        "DB_PORT": str(PORT),
        "DB_NAME": "veriditi",
        "DB_USER": RUNTIME,
        "DB_MIGRATOR_USER": "migrator",
        "DB_MIGRATOR_PASSWORD": MIGRATOR_PASSWORD,
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "head")
    yield cfg
    command.downgrade(cfg, "base")
    get_settings.cache_clear()


def _capture() -> Capture:
    return Capture(
        id=uuid.uuid4(),
        tenant_id=7,
        created_by_user_id=7,
        type=CaptureType.VIDEO,
        title="Live",
        url="https://exemplo.com.br/",
        notes=None,
        status=CaptureStatus.QUEUED,
        credits_charged=3,
        evidence_id=None,
        manifest_sha256=None,
        error_code=None,
        attempts=0,
        requested_at=AT,
        started_at=None,
        finished_at=None,
    )


def test_runtime_user_cannot_delete(migrated: Config) -> None:
    with (
        pymysql.connect(
            host=HOST, port=PORT, user=RUNTIME, password=RUNTIME_PASSWORD, database="veriditi"
        ) as conn,
        conn.cursor() as cur,
        pytest.raises(pymysql.err.OperationalError) as exc,
    ):
        cur.execute("DELETE FROM captures")
    assert exc.value.args[0] == TABLE_ACCESS_DENIED


def test_lifecycle_on_mysql(migrated: Config) -> None:
    url = f"mysql+aiomysql://{RUNTIME}:{RUNTIME_PASSWORD}@{HOST}:{PORT}/veriditi"

    async def scenario() -> tuple[Capture | None, list[bool]]:
        db = Database(url)
        capture = _capture()
        try:
            async with db.session_factory() as session:
                repo = SqlAlchemyCaptureRepository(session)
                await repo.create(capture, idempotency_key="chave-0001")
                with pytest.raises(DuplicateCaptureError):
                    await repo.create(
                        replace(capture, id=uuid.uuid4()), idempotency_key="chave-0001"
                    )

            async def start(when: datetime) -> bool:
                async with db.session_factory() as session:
                    return await SqlAlchemyCaptureRepository(session).transition(
                        capture.tenant_id,
                        capture.id,
                        from_statuses=(CaptureStatus.QUEUED, CaptureStatus.PROCESSING),
                        to=CaptureStatus.PROCESSING,
                        now=when,
                        count_attempt=True,
                    )

            first = await start(AT)
            second = await start(AT + timedelta(minutes=1))

            async def finish() -> bool:
                async with db.session_factory() as session:
                    return await SqlAlchemyCaptureRepository(session).transition(
                        capture.tenant_id,
                        capture.id,
                        from_statuses=(CaptureStatus.PROCESSING,),
                        to=CaptureStatus.FAILED,
                        now=AT,
                        error_code="timeout",
                    )

            # Dois workers terminando ao mesmo tempo: só um muda o status
            done = sorted(await asyncio.gather(finish(), finish()))
            async with db.session_factory() as session:
                stored = await SqlAlchemyCaptureRepository(session).get(
                    capture.tenant_id, capture.id
                )
            return stored, [first, second, *done]
        finally:
            await db.dispose()

    stored, results = asyncio.run(scenario())

    assert results == [True, True, False, True]
    assert stored is not None
    assert stored.attempts == 2
    # A 2ª tentativa não muda o início
    assert stored.started_at == AT
    assert (stored.status, stored.error_code) == (CaptureStatus.FAILED, "timeout")
    assert stored.finished_at == AT


# Migration 0004 (#109) sobre dados do esquema anterior


def _migrator() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user="migrator",
        password=MIGRATOR_PASSWORD,
        database="veriditi",
        autocommit=True,
    )


def _legacy_capture(cur: pymysql.cursors.Cursor, user_id: int, key: str) -> str:
    capture_id = str(uuid.uuid4())
    cur.execute(
        "INSERT INTO captures (id, user_id, type, title, url, status, credits_charged,"
        " idempotency_key, requested_at, attempts)"
        " VALUES (%s, %s, 'screenshot', 'Post', 'https://exemplo.com.br/', 'queued', 1, %s,"
        " NOW(6), 0)",
        (capture_id, user_id, key),
    )
    return capture_id


def test_0004_backfills_the_personal_tenant_and_partitions(migrated: Config) -> None:
    command.downgrade(migrated, "0003")
    with _migrator() as conn, conn.cursor() as cur:
        ids = [_legacy_capture(cur, u, f"chave-{u}-{i}") for u in (7, 8) for i in range(3)]
    command.upgrade(migrated, "head")

    with _migrator() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, tenant_id, created_by_user_id FROM captures ORDER BY id")
        rows = cur.fetchall()
        assert sorted(r[0] for r in rows) == sorted(ids)
        assert all(tenant == author for _, tenant, author in rows)
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.partitions WHERE table_schema = 'veriditi'"
            " AND table_name = 'captures' AND partition_name IS NOT NULL"
        )
        assert cur.fetchone()[0] == 8
        cur.execute(
            "SELECT DISTINCT index_name FROM information_schema.statistics"
            " WHERE table_schema = 'veriditi' AND table_name = 'captures'"
        )
        assert {r[0] for r in cur.fetchall()} == {
            "PRIMARY",
            "uq_captures_tenant_id_idempotency_key",
            "ix_captures_tenant_id_requested_at_id",
            "ix_captures_id",
        }
        # A lista do tenant lê uma partição só; o worker, pelo id, usa o índice comum
        cur.execute(
            "EXPLAIN SELECT * FROM captures WHERE tenant_id = 7"
            " ORDER BY requested_at DESC, id DESC LIMIT 20"
        )
        columns = [c[0] for c in cur.description]
        plan = dict(zip(columns, cur.fetchone(), strict=True))
        assert len(str(plan["partitions"]).split(",")) == 1, plan
        cur.execute("EXPLAIN SELECT * FROM captures WHERE id = %s", (ids[0],))
        plan = dict(zip(columns, cur.fetchone(), strict=True))
        assert plan["key"] == "ix_captures_id", plan


def test_0004_downgrade_refuses_organization_captures(migrated: Config) -> None:
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO captures (tenant_id, id, created_by_user_id, type, title, url, status,"
            " credits_charged, idempotency_key, requested_at, attempts)"
            " VALUES (%s, UUID(), 7, 'screenshot', 'Post', 'https://exemplo.com.br/', 'queued',"
            " 1, 'chave-org-0001', NOW(6), 0)",
            (10**15 + 3,),
        )
    with pytest.raises(RuntimeError, match="downgrade recusado"):
        command.downgrade(migrated, "0003")
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM captures")
