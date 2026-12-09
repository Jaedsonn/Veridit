"""Cadeia de hash (#34) contra MySQL real: migração dos eventos antigos, corrida e adulteração"""

import asyncio
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymysql
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient

from monitoring_service.config import Settings, get_settings
from monitoring_service.main import create_app
from veriditi_common.audit import AuditEvent, AuditOutcome

pytestmark = pytest.mark.mysql

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
WRITER = "veriditi_logs_writer"
WRITER_PASSWORD = os.environ.get("LOGS_DB_PASSWORD", "l")
LOGS_DB = "veriditi_logs"
TOKEN = "test-internal-token-0123456789"
HEADERS = {"X-Internal-Token": TOKEN, "content-type": "application/json"}
TABLE_ACCESS_DENIED = 1142


def _root() -> pymysql.Connection:
    # A root do MySQL descartável do make db-test (Makefile: MYSQL_ROOT_PASSWORD=root)
    return pymysql.connect(
        host=HOST, port=PORT, user="root", password="root", database=LOGS_DB, autocommit=True
    )


def _writer() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user=WRITER,
        password=WRITER_PASSWORD,
        database=LOGS_DB,
        autocommit=True,
    )


@pytest.fixture
def alembic_cfg(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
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
    yield cfg
    command.downgrade(cfg, "base")
    get_settings.cache_clear()


def _settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_host=HOST,
        db_port=PORT,
        db_name=LOGS_DB,
        db_user=WRITER,
        db_password=WRITER_PASSWORD,  # type: ignore[arg-type]
        internal_api_token=TOKEN,  # type: ignore[arg-type]
    )


def _body(**overrides: Any) -> bytes:
    values: dict[str, Any] = {
        "service": "auth",
        "action": "auth.session.login_succeeded",
        "outcome": AuditOutcome.SUCCESS,
        "request_id": None,
        "actor_id": 7,
        "metadata": {"valor": 123456789.12345679, "lista": [0.1, 1e-7]},
    }
    return json.dumps(AuditEvent(**(values | overrides)).model_dump(mode="json")).encode()


async def _with_client(scenario: Any) -> Any:
    app = create_app(settings=_settings())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
    ):
        return await scenario(client)


async def _verify(client: AsyncClient) -> dict[str, Any]:
    resp = await client.get("/internal/audit/verify-chain", headers=HEADERS)
    assert resp.status_code == 200
    data: dict[str, Any] = resp.json()
    return data


def test_migration_chains_the_events_that_already_existed(alembic_cfg: Config) -> None:
    command.upgrade(alembic_cfg, "0001")
    with _writer() as conn, conn.cursor() as cur:
        for i in range(3):
            cur.execute(
                "INSERT INTO audit_events (event_id, occurred_at, service, action, outcome,"
                " actor_id, metadata) VALUES (UUID(), NOW(6), 'auth', 'auth.user.registered',"
                " 'success', %s, %s)",
                (i + 1, json.dumps({"n": i, "x": 0.1 + 0.2})),
            )
    command.upgrade(alembic_cfg, "head")

    async def scenario(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any]]:
        before = await _verify(client)
        assert (await client.post("/internal/events", content=_body(), headers=HEADERS)).is_success
        return before, await _verify(client)

    before, after = asyncio.run(_with_client(scenario))

    assert (before["valid"], before["checked"], before["last_id"]) == (True, 3, 3)
    # O 1º evento novo encadeia no último migrado
    assert (after["valid"], after["checked"], after["last_id"]) == (True, 4, 4)


def test_concurrent_events_form_a_single_chain(alembic_cfg: Config) -> None:
    command.upgrade(alembic_cfg, "head")

    async def scenario(client: AsyncClient) -> dict[str, Any]:
        sent = await asyncio.gather(
            *(client.post("/internal/events", content=_body(), headers=HEADERS) for _ in range(20))
        )
        assert {r.status_code for r in sent} == {202}
        return await _verify(client)

    result = asyncio.run(_with_client(scenario))

    assert (result["valid"], result["checked"]) == (True, 20)
    with _writer() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(DISTINCT prev_hash), COUNT(*) FROM audit_events")
        assert cur.fetchone() == (20, 20)


@pytest.mark.parametrize(
    ("statement", "broken_id", "reason"),
    [
        ("UPDATE audit_events SET actor_id = 99 WHERE id = 2", 2, "hash"),
        ("DELETE FROM audit_events WHERE id = 2", 3, "prev_hash"),
        ("DELETE FROM audit_events WHERE id = 3", 3, "head"),
        # Tenant (#110): pôr, trocar e tirar mudam o hash do evento certo
        ("UPDATE audit_events SET tenant_id = 1000000000000009 WHERE id = 2", 2, "hash"),
        ("UPDATE audit_events SET tenant_id = 1000000000000009 WHERE id = 3", 3, "hash"),
        ("UPDATE audit_events SET tenant_id = NULL WHERE id = 3", 3, "hash"),
    ],
    ids=[
        "root-altera",
        "root-apaga-no-meio",
        "root-corta-o-fim",
        "root-poe-tenant",
        "root-troca-tenant",
        "root-tira-tenant",
    ],
)
def test_root_tampering_breaks_the_verification(
    alembic_cfg: Config, statement: str, broken_id: int, reason: str
) -> None:
    command.upgrade(alembic_cfg, "head")

    async def scenario(client: AsyncClient) -> dict[str, Any]:
        # O 3º evento tem tenant; o 1º e o 2º não
        for tenant in (None, None, 1_000_000_000_000_007):
            await client.post("/internal/events", content=_body(tenant_id=tenant), headers=HEADERS)
        assert (await _verify(client))["valid"] is True
        with _root() as conn, conn.cursor() as cur:
            cur.execute(statement)
        return await _verify(client)

    result = asyncio.run(_with_client(scenario))

    assert (result["valid"], result["broken_id"], result["reason"]) == (False, broken_id, reason)


def test_writer_cannot_insert_or_delete_the_chain_head(alembic_cfg: Config) -> None:
    command.upgrade(alembic_cfg, "head")
    with _writer() as conn, conn.cursor() as cur:
        for statement in (
            "INSERT INTO audit_chain_head (id, last_event_id, last_hash) VALUES (2, 0, 'x')",
            "DELETE FROM audit_chain_head",
        ):
            with pytest.raises(pymysql.err.OperationalError) as exc:
                cur.execute(statement)
            assert exc.value.args[0] == TABLE_ACCESS_DENIED, statement


def test_tenant_trail_on_mysql_is_isolated_per_organization(alembic_cfg: Config) -> None:
    command.upgrade(alembic_cfg, "head")
    org_a, org_b = 1_000_000_000_000_001, 1_000_000_000_000_002

    def gateway(tenant: int) -> dict[str, str]:
        return HEADERS | {
            "X-User-Id": "7",
            "X-User-Email": "a@example.com",
            "X-Tenant-Id": str(tenant),
            "X-Tenant-Role": "admin",
        }

    async def scenario(client: AsyncClient) -> tuple[Any, Any, Any]:
        for tenant in (org_a, org_b, org_a, None):
            body = _body(tenant_id=tenant)
            assert (await client.post("/internal/events", content=body, headers=HEADERS)).is_success
        first = await client.get("/audit/tenant?limit=1", headers=gateway(org_a))
        rest = await client.get(
            f"/audit/tenant?cursor={first.json()['next_cursor']}", headers=gateway(org_a)
        )
        # tenant_id na query é ignorado: quem manda é o header injetado
        forged = await client.get(f"/audit/tenant?tenant_id={org_b}", headers=gateway(org_a))
        return first.json(), rest.json(), forged.json()

    first, rest, forged = asyncio.run(_with_client(scenario))

    assert [i["id"] for i in first["items"]] == [3]
    assert [i["id"] for i in rest["items"]] == [1]
    assert [i["id"] for i in forged["items"]] == [3, 1]
