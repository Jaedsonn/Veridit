"""Migration 0001 do monitoring contra MySQL real: DDL físico, GRANT append-only e REVOKE"""

import asyncio
import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pymysql
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import URL, func, select
from structlog.testing import capture_logs

from monitoring_service.adapters.sqlalchemy_repo import SqlAlchemyAuditEventRepository
from monitoring_service.config import Settings, get_settings
from monitoring_service.main import create_app
from monitoring_service.models import AuditEventRecord
from veriditi_common.audit import AuditEvent, AuditOutcome
from veriditi_common.db import Database

pytestmark = pytest.mark.mysql

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
WRITER = "veriditi_logs_writer"
WRITER_PASSWORD = os.environ.get("LOGS_DB_PASSWORD", "l")
LOGS_DB = "veriditi_logs"
TABLE_ACCESS_DENIED = 1142
TOKEN = "test-internal-token-0123456789"

INSERT_EVENT = (
    "INSERT INTO audit_events (event_id, occurred_at, service, action, outcome, prev_hash, hash) "
    "VALUES ('8d0b3f0e-6a51-4c1e-9a43-2f4f7f1c9b11', '2026-11-12 12:00:00.123456', "
    "'auth', 'auth.user.registered', 'success', REPEAT('0', 64), REPEAT('a', 64))"
)


def _connect(database: str | None = LOGS_DB) -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user=WRITER,
        password=WRITER_PASSWORD,
        database=database,
        autocommit=True,
    )


def _writer_grants() -> str:
    # Sem database: depois do REVOKE o writer não conecta ao veriditi_logs (1044)
    with _connect(database=None) as conn, conn.cursor() as cur:
        cur.execute("SHOW GRANTS")
        return "\n".join(row[0] for row in cur.fetchall())


@pytest.fixture
def migrated(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
    # Síncrono de propósito: o env.py chama asyncio.run e não pode rodar dentro de um loop
    for key, value in {
        "DB_HOST": HOST,
        "DB_PORT": str(PORT),
        "DB_NAME": LOGS_DB,
        "DB_USER": WRITER,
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
    "fragment",
    [
        "`id` bigint NOT NULL AUTO_INCREMENT",
        "`event_id` char(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL",
        "`occurred_at` datetime(6) NOT NULL",
        "`received_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)",
        "`outcome` enum('success','failure') NOT NULL",
        "`actor_id` bigint DEFAULT NULL",
        "`actor_ip` varchar(45) DEFAULT NULL",
        "`request_id` char(36) CHARACTER SET ascii COLLATE ascii_bin DEFAULT NULL",
        "`metadata` json DEFAULT NULL",
        "UNIQUE KEY `uq_audit_events_event_id`",
        "KEY `ix_audit_events_actor_id_occurred_at` (`actor_id`,`occurred_at`)",
        "KEY `ix_audit_events_action_occurred_at` (`action`,`occurred_at`)",
        "`prev_hash` char(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL",
        "`hash` char(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL",
        "UNIQUE KEY `uq_audit_events_hash` (`hash`)",
        "KEY `ix_audit_events_actor_id_id` (`actor_id`,`id`)",
        "KEY `ix_audit_events_resource_type_resource_id` (`resource_type`,`resource_id`)",
        "`tenant_id` bigint DEFAULT NULL",
        "KEY `ix_audit_events_tenant_id_occurred_at` (`tenant_id`,`occurred_at`)",
        "KEY `ix_audit_events_tenant_id_id` (`tenant_id`,`id`)",
        "ENGINE=InnoDB",
    ],
)
def test_audit_events_has_contract_ddl(migrated: Config, fragment: str) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SHOW CREATE TABLE audit_events")
        ddl = cur.fetchone()[1]  # type: ignore[index]

    assert fragment in ddl


def test_writer_can_only_append(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(INSERT_EVENT)
        cur.execute("SELECT action FROM audit_events")
        assert cur.fetchone() == ("auth.user.registered",)

        for statement in (
            "UPDATE audit_events SET action = 'auth.user.tampered'",
            "DELETE FROM audit_events",
            "TRUNCATE audit_events",
            "ALTER TABLE audit_events ADD COLUMN x INT",
        ):
            with pytest.raises(pymysql.err.OperationalError) as exc:
                cur.execute(statement)
            assert exc.value.args[0] == TABLE_ACCESS_DENIED, statement

    grants = _writer_grants()
    assert "GRANT SELECT, INSERT ON `veriditi_logs`.`audit_events`" in grants
    # O único UPDATE é na cabeça da cadeia (#34); a trilha continua append-only
    assert "GRANT SELECT, UPDATE ON `veriditi_logs`.`audit_chain_head`" in grants
    assert "DELETE" not in grants


def test_downgrade_revokes_table_grant(migrated: Config) -> None:
    assert "`veriditi_logs`.`audit_events`" in _writer_grants()

    command.downgrade(migrated, "base")

    assert "`audit_events`" not in _writer_grants()
    command.upgrade(migrated, "head")


def _writer_database() -> Database:
    url = URL.create(
        "mysql+aiomysql",
        username=WRITER,
        password=WRITER_PASSWORD,
        host=HOST,
        port=PORT,
        database=LOGS_DB,
        query={"charset": "utf8mb4"},
    )
    return Database(url.render_as_string(hide_password=False))


def _event(**overrides: object) -> AuditEvent:
    values: dict[str, object] = {
        "service": "auth",
        "action": "auth.user.registered",
        "outcome": AuditOutcome.SUCCESS,
        "request_id": None,
    }
    values.update(overrides)
    return AuditEvent(**values)  # type: ignore[arg-type]


def test_concurrent_resends_store_one_row(migrated: Config) -> None:
    # Síncrono com asyncio.run: a fixture migrated já usa o asyncio.run do env.py
    event = _event()
    received_at = datetime.now(UTC)

    async def scenario() -> tuple[list[bool], int]:
        db = _writer_database()

        async def add() -> bool:
            async with db.session_factory() as session:
                repo = SqlAlchemyAuditEventRepository(session)
                return await repo.add(event, received_at=received_at)

        try:
            results = await asyncio.gather(*(add() for _ in range(5)))
            async with db.session_factory() as session:
                count = await session.scalar(select(func.count()).select_from(AuditEventRecord))
        finally:
            await db.dispose()
        return sorted(results), int(count or 0)

    results, count = asyncio.run(scenario())

    assert results == [False, False, False, False, True]
    assert count == 1


def test_roundtrip_keeps_microseconds_in_utc(migrated: Config) -> None:
    occurred = datetime(2026, 11, 12, 9, 0, 0, 123456, tzinfo=timezone(timedelta(hours=-3)))
    received_at = datetime(2026, 11, 12, 15, 0, 0, 654321, tzinfo=UTC)
    event = _event(occurred_at=occurred)

    async def scenario() -> AuditEventRecord | None:
        db = _writer_database()
        try:
            async with db.session_factory() as session:
                await SqlAlchemyAuditEventRepository(session).add(event, received_at=received_at)
            async with db.session_factory() as session:
                return await session.scalar(select(AuditEventRecord))
        finally:
            await db.dispose()

    record = asyncio.run(scenario())

    assert record is not None
    assert record.occurred_at == datetime(2026, 11, 12, 12, 0, 0, 123456, tzinfo=UTC)
    assert record.occurred_at.tzinfo is UTC
    assert record.received_at == received_at
    assert record.event_id == event.event_id


def _deep(levels: int) -> dict[str, object]:
    value: dict[str, object] = {"leaf": 1}
    for _ in range(levels - 1):
        value = {"k": value}
    return value


def _writer_settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_host=HOST,
        db_port=PORT,
        db_name=LOGS_DB,
        db_user=WRITER,
        db_password=WRITER_PASSWORD,  # type: ignore[arg-type]
        internal_api_token=TOKEN,  # type: ignore[arg-type]
    )


async def _post(client: AsyncClient, body: dict[str, object]) -> int:
    resp = await client.post(
        "/internal/events",
        content=json.dumps(body).encode(),
        headers={"X-Internal-Token": TOKEN, "content-type": "application/json"},
    )
    return resp.status_code


@pytest.mark.parametrize(
    "overrides",
    [
        # Nosso limite (8) fica abaixo do JSON do MySQL (100): o dele não é alcançável pela API
        pytest.param({"metadata": _deep(9)}, id="depth-above-8-levels"),
        pytest.param({"metadata": {"x": "\ud800"}}, id="surrogate-value"),
        pytest.param({"metadata": {"\udc00": "x"}}, id="surrogate-key"),
        pytest.param({"metadata": {"x": float("nan")}}, id="nan"),
        pytest.param({"metadata": {"x": 10**400}}, id="int-400-digits"),
        pytest.param({"occurred_at": "0500-01-01T00:00:00Z"}, id="year-500"),
    ],
)
def test_payload_mysql_would_refuse_is_422_not_500(
    migrated: Config, overrides: dict[str, object]
) -> None:
    body = {**_event().model_dump(mode="json"), **overrides}

    async def scenario() -> tuple[int, int]:
        app = create_app(settings=_writer_settings())
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
        ):
            status = await _post(client, body)
            async with app.state.db.session_factory() as session:
                count = await session.scalar(select(func.count()).select_from(AuditEventRecord))
        return status, int(count or 0)

    assert asyncio.run(scenario()) == (422, 0)


def test_identical_resend_with_floats_is_not_a_conflict(migrated: Config) -> None:
    # O JSON do MySQL devolve o double com 16 dígitos significativos, não 17
    metadata = {"a": 123456789.12345679, "b": 1794481488.1332421, "c": [0.1, 1e-7, -0.0]}
    body = _event(metadata=metadata).model_dump(mode="json")

    async def scenario() -> tuple[list[int], list[dict[str, object]]]:
        app = create_app(settings=_writer_settings())
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
        ):
            first = await _post(client, body)
            with capture_logs() as logs:
                second = await _post(client, body)
        return [first, second], [line for line in logs if line["event"] == "audit_event_conflict"]

    statuses, conflicts = asyncio.run(scenario())

    assert statuses == [202, 202]
    assert conflicts == []


def test_resends_waiting_on_a_rolled_back_insert_survive_the_deadlock(migrated: Config) -> None:
    # Os reenvios esperam o lock da 1ª escrita; quando ela desfaz, o InnoDB escolhe vítimas 1213
    event = _event()
    received_at = datetime.now(UTC)

    async def scenario() -> tuple[list[bool], int]:
        db = _writer_database()
        first = _connect()
        first.autocommit(False)

        async def add() -> bool:
            async with db.session_factory() as session:
                repo = SqlAlchemyAuditEventRepository(session)
                return await repo.add(event, received_at=received_at)

        try:
            with first.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_events (event_id, occurred_at, service, action, outcome,"
                    " prev_hash, hash) VALUES (%s, NOW(6), 'auth', 'auth.user.registered',"
                    " 'success', REPEAT('0', 64), REPEAT('a', 64))",
                    (str(event.event_id),),
                )
            tasks = [asyncio.create_task(add()) for _ in range(3)]
            await asyncio.sleep(1.0)
            first.rollback()
            results = await asyncio.gather(*tasks)
            async with db.session_factory() as session:
                count = await session.scalar(select(func.count()).select_from(AuditEventRecord))
        finally:
            first.close()
            await db.dispose()
        return sorted(results), int(count or 0)

    results, count = asyncio.run(scenario())

    assert results == [False, False, True]
    assert count == 1


def test_tenant_column_is_readable_by_the_writer_and_still_append_only(migrated: Config) -> None:
    """O GRANT da 0001 é por tabela: a coluna nova entra no SELECT e no INSERT, sem UPDATE"""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(INSERT_EVENT)
        cur.execute("SELECT tenant_id FROM audit_events")
        assert cur.fetchone() == (None,)
        cur.execute(
            "INSERT INTO audit_events (event_id, occurred_at, service, action, outcome, tenant_id,"
            " prev_hash, hash) VALUES (UUID(), NOW(6), 'auth', 'auth.membership.added', 'success',"
            " 1000000000000007, REPEAT('0', 64), REPEAT('b', 64))"
        )
        cur.execute("SELECT tenant_id FROM audit_events WHERE tenant_id IS NOT NULL")
        assert cur.fetchone() == (1000000000000007,)
        with pytest.raises(pymysql.err.OperationalError) as exc:
            cur.execute("UPDATE audit_events SET tenant_id = 1")
        assert exc.value.args[0] == TABLE_ACCESS_DENIED


def test_tenant_trail_cursor_query_is_served_by_the_id_index(migrated: Config) -> None:
    """O índice (tenant_id, id) atende a página com cursor por varredura reversa, sem filesort

    FORCE INDEX porque a escolha do otimizador depende das estatísticas (tenant pequeno prefere
    o (tenant_id, occurred_at) com filesort de poucas linhas): aqui se prova o que o índice entrega
    """
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SET SESSION cte_max_recursion_depth = 5000")
        cur.execute(
            "INSERT INTO audit_events (event_id, occurred_at, service, action, outcome, tenant_id,"
            " prev_hash, hash) WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n"
            " WHERE i < 5000) SELECT UUID(), NOW(6) - INTERVAL i SECOND, 'auth',"
            " 'auth.membership.added', 'success', 1000000000000000 + (i % 50), REPEAT('0', 64),"
            " SHA2(i, 256) FROM n"
        )
        cur.execute("ANALYZE TABLE audit_events")
        cur.fetchall()
        cur.execute(
            "EXPLAIN SELECT * FROM audit_events FORCE INDEX (ix_audit_events_tenant_id_id)"
            " WHERE tenant_id = 1000000000000007"
            " AND id < 4000 ORDER BY id DESC LIMIT 51"
        )
        row = cur.fetchone()
        assert row is not None
        explain = " ".join(str(c) for c in row)

    assert "ix_audit_events_tenant_id_id" in explain
    assert "filesort" not in explain.lower()


def test_downgrade_to_0002_drops_the_tenant_column_and_indexes(migrated: Config) -> None:
    command.downgrade(migrated, "0002")

    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SHOW CREATE TABLE audit_events")
        ddl = cur.fetchone()[1]  # type: ignore[index]

    assert "tenant_id" not in ddl
    # A cadeia do #34 continua de pé
    assert "uq_audit_events_hash" in ddl
    assert "ix_audit_events_actor_id_id" in ddl
    command.upgrade(migrated, "head")
