"""Migrations do storage contra MySQL real: privilégio mínimo e uma prova por captura"""

import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pymysql
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient

from storage_service.adapters.memory_store import InMemoryObjectStore
from storage_service.config import Settings, get_settings
from storage_service.main import create_app
from storage_service.ports import system_clock
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.security import INTERNAL_TOKEN_HEADER

pytestmark = pytest.mark.mysql

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
RUNTIME = "storage_svc"
RUNTIME_PASSWORD = os.environ.get("STORAGE_DB_PASSWORD", "s")
TOKEN = "test-internal-token-0123456789"
TABLE_ACCESS_DENIED = 1142


def _runtime() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user=RUNTIME,
        password=RUNTIME_PASSWORD,
        database="veriditi",
        autocommit=True,
    )


@pytest.fixture
def migrated(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
    # Síncrono de propósito: o env.py chama asyncio.run e não pode rodar dentro de um loop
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


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE evidences SET manifest_sha256 = REPEAT('0', 64)",
        "DELETE FROM evidences",
        "UPDATE evidence_files SET sha256 = REPEAT('0', 64)",
        "DELETE FROM evidence_files",
    ],
)
def test_runtime_user_cannot_change_or_delete_evidence(migrated: Config, statement: str) -> None:
    with (
        _runtime() as conn,
        conn.cursor() as cur,
        pytest.raises(pymysql.err.OperationalError) as exc,
    ):
        cur.execute(statement)
    assert exc.value.args[0] == TABLE_ACCESS_DENIED


@pytest.fixture
async def client(migrated: Config) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_host=HOST,
        db_port=PORT,
        db_password=RUNTIME_PASSWORD,  # type: ignore[arg-type]
        internal_api_token=TOKEN,  # type: ignore[arg-type]
    )
    db = Database(settings.database_url)
    app = create_app(
        settings,
        db,
        InMemoryAuditLogger(),
        object_store=InMemoryObjectStore(system_clock, retention_days=1),
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac,
    ):
        yield ac


async def test_evidence_rows_and_one_evidence_per_capture(client: AsyncClient) -> None:
    capture_id = uuid.uuid4()
    metadata = {
        "capture_id": str(capture_id),
        "user_id": 7,
        "url": "https://exemplo.com.br/",
        "started_at": "2026-12-07T11:59:50Z",
        "finished_at": "2026-12-07T11:59:58Z",
        "user_agent": "UA",
        "egress_ip": "2001:db8::1",
    }

    async def post() -> int:
        res = await client.post(
            "/internal/evidences",
            data={"metadata": json.dumps(metadata)},
            files={"html": ("p.html", b"<p>oi</p>", "text/html")},
            headers={INTERNAL_TOKEN_HEADER: TOKEN},
        )
        return res.status_code

    assert await post() == 201
    assert await post() == 409

    with _runtime() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT f.kind, f.object_key, f.size_bytes FROM evidence_files f "
            "JOIN evidences e ON e.id = f.evidence_id WHERE e.capture_id = %s ORDER BY f.kind",
            (str(capture_id),),
        )
        rows = cur.fetchall()
    assert [(kind, key) for kind, key, _ in rows] == [
        ("html", f"7/{capture_id}/html.html"),
        ("manifest", f"7/{capture_id}/manifest.json"),
    ]


async def test_queries_on_mysql_keyset_and_hash_lookup(client: AsyncClient) -> None:
    user = {
        INTERNAL_TOKEN_HEADER: TOKEN,
        "X-User-Id": "7",
        "X-User-Email": "ana@exemplo.com",
    }
    ids = []
    for i in range(3):
        metadata = {
            "capture_id": str(uuid.uuid4()),
            "user_id": 7,
            "url": f"https://exemplo.com.br/{i}",
            "started_at": "2026-12-07T11:59:50Z",
            "finished_at": "2026-12-07T11:59:58Z",
            "user_agent": "UA",
            "egress_ip": "203.0.113.20",
            "title": f"Registro {i}",
        }
        res = await client.post(
            "/internal/evidences",
            data={"metadata": json.dumps(metadata)},
            files={"html": ("p.html", f"<p>{i}</p>".encode(), "text/html")},
            headers={INTERNAL_TOKEN_HEADER: TOKEN},
        )
        ids.append(res.json()["evidence_id"])

    seen: list[str] = []
    cursor = None
    while True:
        query = f"/evidences?limit=2{f'&cursor={cursor}' if cursor else ''}"
        page = (await client.get(query, headers=user)).json()
        seen += [i["evidence_id"] for i in page["items"]]
        if not (cursor := page["next_cursor"]):
            break
    # Três provas, nenhuma repetida nem perdida entre as páginas
    assert sorted(seen) == sorted(ids)

    found = await client.post(
        "/verify",
        json={"sha256": hashlib.sha256(b"<p>1</p>").hexdigest()},
        headers={INTERNAL_TOKEN_HEADER: TOKEN},
    )
    assert found.json()["found"] is True
    assert found.json()["kind"] == "html"


def test_migration_0002_refuses_existing_evidences(migrated: Config) -> None:
    command.downgrade(migrated, "0001")
    with (
        pymysql.connect(
            host=HOST, port=PORT, user="migrator", password=MIGRATOR_PASSWORD, database="veriditi"
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute(
            "INSERT INTO evidences (id, capture_id, user_id, manifest_sha256, retention_until)"
            " VALUES (UUID(), UUID(), 1, REPEAT('a', 64), NOW(6))"
        )
        conn.commit()
    with pytest.raises(RuntimeError, match="make reset"):
        command.upgrade(migrated, "head")
    with (
        pymysql.connect(
            host=HOST, port=PORT, user="migrator", password=MIGRATOR_PASSWORD, database="veriditi"
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("DELETE FROM evidences")
        conn.commit()
    command.upgrade(migrated, "head")
