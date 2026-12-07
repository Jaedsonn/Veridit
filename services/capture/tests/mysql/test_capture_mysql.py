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
        user_id=7,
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
                        capture.id,
                        from_statuses=(CaptureStatus.PROCESSING,),
                        to=CaptureStatus.FAILED,
                        now=AT,
                        error_code="timeout",
                    )

            # Dois workers terminando ao mesmo tempo: só um muda o status
            done = sorted(await asyncio.gather(finish(), finish()))
            async with db.session_factory() as session:
                stored = await SqlAlchemyCaptureRepository(session).get(capture.id)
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
