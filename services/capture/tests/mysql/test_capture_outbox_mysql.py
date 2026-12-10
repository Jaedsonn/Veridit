"""A migration `capture_outbox` (ADR-031) contra MySQL real: DML só na própria outbox"""

import os
from collections.abc import Iterator
from pathlib import Path

import pymysql
import pytest
from alembic import command
from alembic.config import Config

from capture_service.config import get_settings

pytestmark = pytest.mark.mysql

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
RUNTIME = "capture_svc"
RUNTIME_PASSWORD = os.environ.get("CAPTURE_DB_PASSWORD", "x")
TABLE_ACCESS_DENIED = 1142


@pytest.fixture
def outbox_migrated(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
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


def test_runtime_has_dml_only_on_the_outbox(outbox_migrated: Config) -> None:
    with (
        pymysql.connect(
            host=HOST,
            port=PORT,
            user=RUNTIME,
            password=RUNTIME_PASSWORD,
            database="veriditi",
            autocommit=True,
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute(
            "INSERT INTO capture_outbox (event_id, stream, payload)"
            " VALUES (UUID(), 'events.audit', '{}')"
        )
        cur.execute("UPDATE capture_outbox SET published_at = NOW(6), attempts = 1")
        cur.execute("DELETE FROM capture_outbox")
        with pytest.raises(pymysql.err.OperationalError) as denied:
            cur.execute("DROP TABLE capture_outbox")
        assert denied.value.args[0] == TABLE_ACCESS_DENIED
