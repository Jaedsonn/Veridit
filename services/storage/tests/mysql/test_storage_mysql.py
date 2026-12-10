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

from ..conftest import gateway_headers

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
        "tenant_id": 7,
        "created_by_user_id": 7,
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
        ("html", f"tenants/7/{capture_id}/html.html"),
        ("manifest", f"tenants/7/{capture_id}/manifest.json"),
    ]


async def test_queries_on_mysql_keyset_and_hash_lookup(client: AsyncClient) -> None:
    user = gateway_headers(7, "ana@exemplo.com")
    ids = []
    for i in range(3):
        metadata = {
            "capture_id": str(uuid.uuid4()),
            "tenant_id": 7,
            "created_by_user_id": 7,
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


# Migration 0003 (#109) sobre dados do esquema anterior


def _migrator() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user="migrator",
        password=MIGRATOR_PASSWORD,
        database="veriditi",
        autocommit=True,
    )


def _legacy_evidence(cur: pymysql.cursors.Cursor, user_id: int) -> str:
    evidence_id, capture_id = str(uuid.uuid4()), str(uuid.uuid4())
    cur.execute(
        "INSERT INTO evidences (id, capture_id, user_id, manifest_sha256, retention_until, url,"
        " started_at, finished_at) VALUES (%s, %s, %s, REPEAT('a', 64), NOW(6),"
        " 'https://exemplo.com.br/', NOW(6), NOW(6))",
        (evidence_id, capture_id, user_id),
    )
    cur.execute(
        "INSERT INTO evidence_files (evidence_id, kind, object_key, version_id, sha256,"
        " size_bytes, content_type) VALUES (%s, 'manifest', %s, 'v1', REPEAT('b', 64), 10,"
        " 'application/json')",
        (evidence_id, f"{user_id}/{capture_id}/manifest.json"),
    )
    return evidence_id


def _indexes(cur: pymysql.cursors.Cursor, table: str) -> set[str]:
    cur.execute(
        "SELECT DISTINCT index_name FROM information_schema.statistics"
        " WHERE table_schema = 'veriditi' AND table_name = %s",
        (table,),
    )
    return {r[0] for r in cur.fetchall()}


def test_0003_backfills_the_personal_tenant_partitions_and_drops_the_fk(
    migrated: Config,
) -> None:
    command.downgrade(migrated, "0002")
    with _migrator() as conn, conn.cursor() as cur:
        ids = [_legacy_evidence(cur, u) for u in (7, 7, 8)]
    command.upgrade(migrated, "head")

    with _migrator() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, tenant_id, created_by_user_id FROM evidences")
        rows = cur.fetchall()
        assert sorted(r[0] for r in rows) == sorted(ids)
        assert all(tenant == author for _, tenant, author in rows)
        cur.execute("SELECT COUNT(*) FROM evidence_files")
        assert cur.fetchone()[0] == 3
        cur.execute(
            "SELECT table_name, COUNT(*) FROM information_schema.partitions"
            " WHERE table_schema = 'veriditi' AND partition_name IS NOT NULL"
            " AND table_name IN ('evidences', 'evidence_files') GROUP BY table_name"
        )
        assert dict(cur.fetchall()) == {"evidences": 8}
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.referential_constraints"
            " WHERE constraint_schema = 'veriditi'"
            " AND table_name IN ('evidences', 'evidence_files')"
        )
        assert cur.fetchone()[0] == 0
        assert _indexes(cur, "evidences") == {
            "PRIMARY",
            "uq_evidences_tenant_id_capture_id",
            "ix_evidences_tenant_id_created_at_id",
            "ix_evidences_id",
        }
        assert "ix_evidence_files_evidence_id" in _indexes(cur, "evidence_files")
        cur.execute(
            "EXPLAIN SELECT * FROM evidences WHERE tenant_id = 7"
            " ORDER BY created_at DESC, id DESC LIMIT 20"
        )
        columns = [c[0] for c in cur.description]
        plan = dict(zip(columns, cur.fetchone(), strict=True))
        assert len(str(plan["partitions"]).split(",")) == 1, plan


def test_0003_downgrade_refuses_organization_evidences(migrated: Config) -> None:
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO evidences (tenant_id, id, capture_id, created_by_user_id,"
            " manifest_sha256, retention_until, url, started_at, finished_at)"
            " VALUES (%s, UUID(), UUID(), 7, REPEAT('a', 64), NOW(6), 'https://exemplo.com.br/',"
            " NOW(6), NOW(6))",
            (10**15 + 3,),
        )
    with pytest.raises(RuntimeError, match="downgrade recusado"):
        command.downgrade(migrated, "0002")
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM evidences")


async def test_one_evidence_per_capture_is_per_tenant(client: AsyncClient) -> None:
    """A UNIQUE é (tenant_id, capture_id): o mesmo id de captura repetido no tenant é 409"""
    metadata = {
        "capture_id": str(uuid.uuid4()),
        "tenant_id": 10**15 + 3,
        "created_by_user_id": 9,
        "url": "https://exemplo.com.br/",
        "started_at": "2026-12-07T11:59:50Z",
        "finished_at": "2026-12-07T11:59:58Z",
        "user_agent": "UA",
        "egress_ip": "203.0.113.20",
    }

    async def store() -> int:
        res = await client.post(
            "/internal/evidences",
            data={"metadata": json.dumps(metadata)},
            files={"html": ("p.html", b"<p>x</p>", "text/html")},
            headers={INTERNAL_TOKEN_HEADER: TOKEN},
        )
        return res.status_code

    try:
        assert await store() == 201
        assert await store() == 409
    finally:
        # Prova de organização faz o downgrade da limpeza recusar (como deve): apaga antes
        with _migrator() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM evidence_files")
            cur.execute("DELETE FROM evidences")
