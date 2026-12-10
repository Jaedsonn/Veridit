"""Payment contra MySQL real: migrations (seed da D2, backfill por tenant, partição), privilégio
mínimo, crédito único e débitos concorrentes na carteira do tenant"""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pymysql
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient

from payment_service.adapters.sandbox_provider import SandboxPixProvider
from payment_service.adapters.sqlalchemy_repo import SqlAlchemyUnitOfWork
from payment_service.config import Settings, get_settings
from payment_service.domain import (
    CheckoutRequest,
    CheckoutSession,
    PixCharge,
    PixChargeRequest,
    ProviderPayment,
    ProviderPaymentStatus,
    WebhookNotice,
)
from payment_service.main import create_app
from payment_service.reconciler import process_notice
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.security import INTERNAL_TOKEN_HEADER, TENANT_ID_HEADER, TENANT_ROLE_HEADER

from ..conftest import gateway_headers

pytestmark = pytest.mark.mysql

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
RUNTIME = "payment_svc"
RUNTIME_PASSWORD = os.environ.get("PAYMENT_DB_PASSWORD", "p")
TOKEN = "test-internal-token-0123456789"
TABLE_ACCESS_DENIED = 1142

BILLING: dict[str, Any] = {
    "name": "Ana Maria Souza",
    "email": "ana@example.com",
    "phone": "71998765432",
    "cpf": "52998224725",
    "cep": "40110100",
    "street": "Avenida Sete de Setembro",
    "number": "1234",
    "complement": None,
    "district": "Centro",
    "city": "Salvador",
    "state": "BA",
}


def _runtime() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user=RUNTIME,
        password=RUNTIME_PASSWORD,
        database="veriditi",
        autocommit=True,
    )


def _migrator() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user="migrator",
        password=MIGRATOR_PASSWORD,
        database="veriditi",
        autocommit=True,
    )


def _wipe_customer_data() -> None:
    """O downgrade recusa dado de organização; o runtime não apaga, o `migrator` sim"""
    with _migrator() as conn, conn.cursor() as cur:
        for table in ("credit_ledger", "orders", "credit_wallets"):
            cur.execute(f"DELETE FROM {table}")  # noqa: S608


@pytest.fixture
def alembic_cfg(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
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
    yield Config(str(ALEMBIC_INI))
    get_settings.cache_clear()


@pytest.fixture
def migrated(alembic_cfg: Config) -> Iterator[Config]:
    command.upgrade(alembic_cfg, "head")
    yield alembic_cfg
    _wipe_customer_data()
    command.downgrade(alembic_cfg, "base")


def test_seed_has_the_d2_packages(migrated: Config) -> None:
    with _runtime() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT code, credits, unit_price_cents, price_cents, highlight "
            "FROM credit_packages ORDER BY price_cents"
        )
        assert cur.fetchall() == (
            ("basico", 5, 500, 2500, 0),
            ("medio", 20, 400, 8000, 1),
            ("premium", 60, 350, 21000, 0),
        )


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO credit_packages (code, name, credits, unit_price_cents, price_cents, "
        "benefits) VALUES ('ouro', 'Ouro', 1, 1, 1, 'x')",
        "UPDATE credit_packages SET price_cents = 1",
        "UPDATE credit_ledger SET delta = 1",
        "DELETE FROM credit_ledger",
        "DELETE FROM orders",
        "DELETE FROM credit_wallets",
        "DELETE FROM payment_webhook_events",
    ],
)
def test_runtime_user_has_least_privilege(migrated: Config, statement: str) -> None:
    with (
        _runtime() as conn,
        conn.cursor() as cur,
        pytest.raises(pymysql.err.OperationalError) as exc,
    ):
        cur.execute(statement)
    assert exc.value.args[0] == TABLE_ACCESS_DENIED


def test_price_must_match_credits_times_unit(migrated: Config) -> None:
    root = _migrator()
    with root, root.cursor() as cur, pytest.raises(pymysql.err.OperationalError) as exc:
        cur.execute(
            "INSERT INTO credit_packages (code, name, credits, unit_price_cents, price_cents, "
            "benefits) VALUES ('torto', 'Torto', 2, 100, 150, 'x')"
        )
    # 3819: Check constraint is violated
    assert exc.value.args[0] == 3819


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
    app = create_app(settings, db, InMemoryAuditLogger())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac,
    ):
        yield ac


HEADERS = gateway_headers(11, "a@x.com")


async def test_concurrent_confirmations_credit_once(client: AsyncClient) -> None:
    created = await client.post(
        "/orders",
        json={"package_code": "medio", "billing": BILLING},
        headers={**HEADERS, "Idempotency-Key": "key-mysql-01"},
    )
    assert created.status_code == 201
    order_id = created.json()["id"]

    results = await asyncio.gather(
        *(client.post(f"/orders/{order_id}/simulate-payment", headers=HEADERS) for _ in range(5))
    )

    assert {r.status_code for r in results} == {200}
    assert {r.json()["balance"] for r in results} == {20}
    statement = (await client.get("/credits/statement", headers=HEADERS)).json()
    assert [(e["delta"], e["balance_after"]) for e in statement["entries"]] == [(20, 20)]

    with _runtime() as conn, conn.cursor() as cur:
        cur.execute("SELECT billing_cpf_masked FROM orders WHERE id = %s", (order_id,))
        assert cur.fetchone() == ("***.982.247-**",)


async def test_concurrent_creates_with_same_key_make_one_order(client: AsyncClient) -> None:
    results = await asyncio.gather(
        *(
            client.post(
                "/orders",
                json={"package_code": "basico", "billing": BILLING},
                headers={**HEADERS, "Idempotency-Key": "key-mysql-02"},
            )
            for _ in range(4)
        )
    )
    assert {r.json()["id"] for r in results} == {results[0].json()["id"]}
    assert sorted(r.status_code for r in results).count(201) == 1


async def _buy_basico(client: AsyncClient, headers: dict[str, str], key: str) -> None:
    """5 créditos pagos pelo sandbox"""
    created = await client.post(
        "/orders",
        json={"package_code": "basico", "billing": BILLING},
        headers={**headers, "Idempotency-Key": key},
    )
    paid = await client.post(f"/orders/{created.json()['id']}/simulate-payment", headers=headers)
    assert paid.status_code == 200


def _user(user_id: int) -> dict[str, str]:
    return gateway_headers(user_id, "a@x.com")


def _ledger_matches_wallet(tenant_id: int) -> tuple[int, int]:
    """(saldo da carteira, soma do ledger): o saldo é só um cache da soma (#24). Sem FK entre as
    tabelas (a do ledger saiu com o particionamento, #107), é este teste que cobre a integridade"""
    with _runtime() as conn, conn.cursor() as cur:
        cur.execute("SELECT balance FROM credit_wallets WHERE tenant_id = %s", (tenant_id,))
        (balance,) = cur.fetchone()
        cur.execute(
            "SELECT COALESCE(SUM(delta), 0) FROM credit_ledger WHERE tenant_id = %s", (tenant_id,)
        )
        (total,) = cur.fetchone()
    return int(balance), int(total)


async def test_concurrent_debits_never_leave_the_balance_negative(client: AsyncClient) -> None:
    await _buy_basico(client, _user(21), "key-mysql-21")

    results = await asyncio.gather(
        *(
            client.post(
                "/internal/credits/debit",
                json={
                    "tenant_id": 21,
                    "actor_user_id": 21,
                    "amount": 2,
                    "reference_id": f"cap-21-{i}",
                },
                headers={INTERNAL_TOKEN_HEADER: TOKEN},
            )
            for i in range(4)
        )
    )

    assert sorted(r.status_code for r in results) == [200, 200, 402, 402]
    assert _ledger_matches_wallet(21) == (1, 1)


async def test_concurrent_debits_with_the_same_reference_charge_once(client: AsyncClient) -> None:
    await _buy_basico(client, _user(22), "key-mysql-22")
    debit = {"tenant_id": 22, "actor_user_id": 22, "amount": 1, "reference_id": "cap-22"}

    results = await asyncio.gather(
        *(
            client.post(
                "/internal/credits/debit", json=debit, headers={INTERNAL_TOKEN_HEADER: TOKEN}
            )
            for _ in range(5)
        )
    )

    assert {r.status_code for r in results} == {200}
    assert [r.json()["replayed"] for r in results].count(False) == 1
    assert _ledger_matches_wallet(22) == (4, 4)

    refunds = await asyncio.gather(
        *(
            client.post(
                "/internal/credits/refund",
                json={"tenant_id": 22, "reference_id": "cap-22"},
                headers={INTERNAL_TOKEN_HEADER: TOKEN},
            )
            for _ in range(5)
        )
    )
    assert {r.status_code for r in refunds} == {200}
    assert [r.json()["replayed"] for r in refunds].count(False) == 1
    assert _ledger_matches_wallet(22) == (5, 5)


# Tenant na carteira, nos pedidos e no extrato (#107, #108)

ORG = 10**15 + 3
PARTITIONS = 8


def _org_headers(user_id: int, role: str = "admin") -> dict[str, str]:
    return gateway_headers(
        user_id, "a@x.com", **{TENANT_ID_HEADER: str(ORG), TENANT_ROLE_HEADER: role}
    )


async def test_members_of_an_organization_debit_the_shared_wallet_without_going_negative(
    client: AsyncClient,
) -> None:
    await _buy_basico(client, _org_headers(31), "key-mysql-31")
    await _buy_basico(client, _org_headers(32), "key-mysql-32")  # 10 créditos na organização

    results = await asyncio.gather(
        *(
            client.post(
                "/internal/credits/debit",
                json={
                    "tenant_id": ORG,
                    "actor_user_id": 31 + i % 2,  # dois membros se alternando
                    "amount": 3,
                    "reference_id": f"cap-org-{i}",
                },
                headers={INTERNAL_TOKEN_HEADER: TOKEN},
            )
            for i in range(6)
        )
    )

    assert sorted(r.status_code for r in results) == [200, 200, 200, 402, 402, 402]
    assert _ledger_matches_wallet(ORG) == (1, 1)
    statement = (await client.get("/credits/statement", headers=_org_headers(32, "member"))).json()
    assert statement["balance"] == 1
    actors = {e["actor_user_id"] for e in statement["entries"] if e["reason"] == "capture"}
    assert actors <= {31, 32}


async def test_concurrent_confirmations_by_two_admins_credit_the_organization_once(
    client: AsyncClient,
) -> None:
    created = await client.post(
        "/orders",
        json={"package_code": "medio", "billing": BILLING},
        headers={**_org_headers(41), "Idempotency-Key": "key-mysql-41"},
    )
    order_id = created.json()["id"]

    results = await asyncio.gather(
        *(
            client.post(f"/orders/{order_id}/simulate-payment", headers=_org_headers(41 + i % 2))
            for i in range(6)
        )
    )

    assert {r.status_code for r in results} == {200}
    assert {r.json()["balance"] for r in results} == {20}
    assert _ledger_matches_wallet(ORG) == (20, 20)
    # A carteira pessoal de quem comprou não recebeu nada
    with _runtime() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM credit_wallets WHERE tenant_id IN (41, 42)")
        assert cur.fetchone() == (0,)


def _partitions_read(sql: str, params: tuple[object, ...]) -> list[str]:
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute(f"EXPLAIN {sql}", params)
        columns = [d[0] for d in cur.description]
        row = dict(zip(columns, cur.fetchone(), strict=True))
    return str(row["partitions"]).split(",") if row["partitions"] else []


async def test_tenant_queries_prune_to_one_partition_and_the_webhook_scans_all(
    client: AsyncClient,
) -> None:
    for i, tenant in enumerate([51, 52, 53, 54, ORG]):
        headers = _org_headers(60 + i) if tenant == ORG else _user(tenant)
        await _buy_basico(client, headers, f"key-mysql-5{i}")
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute("SELECT provider_payment_id FROM orders WHERE tenant_id = %s", (ORG,))
        (provider_payment_id,) = cur.fetchone()

    # Com `tenant_id` na cláusula: a PK e as UNIQUE de cada tabela leem uma partição só
    pruned = [
        ("SELECT * FROM credit_ledger WHERE tenant_id = %s AND id < 999 ORDER BY id DESC", ORG),
        ("SELECT * FROM orders WHERE tenant_id = %s AND idempotency_key = 'key-mysql-54'", ORG),
        ("SELECT * FROM orders WHERE tenant_id = %s ORDER BY created_at DESC", ORG),
    ]
    for sql, tenant in pruned:
        assert len(_partitions_read(sql, (tenant,))) == 1, sql
    # Sem tenant (webhook do PIX): a consulta passa pelas 8 partições (decisão da #108, §15)
    scan = _partitions_read(
        "SELECT tenant_id, id FROM orders WHERE provider_payment_id = %s", (provider_payment_id,)
    )
    assert len(scan) == PARTITIONS
    # ... mas por índice, uma sonda por partição, e não lendo a tabela inteira
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute(
            "EXPLAIN SELECT tenant_id, id FROM orders WHERE provider_payment_id = %s",
            (provider_payment_id,),
        )
        columns = [c[0] for c in cur.description]
        plan = dict(zip(columns, cur.fetchone(), strict=True))
    assert plan["key"] == "ix_orders_provider_payment_id", plan


def _scalar(cur: pymysql.cursors.Cursor, sql: str, *params: object) -> Any:
    cur.execute(sql, params)
    return cur.fetchone()[0]


# Migration 0004/0005 sobre dados do esquema antigo


@pytest.fixture
def legacy(alembic_cfg: Config) -> Iterator[Config]:
    """Banco no esquema de antes da #107 (0003), com dados; o teste sobe e desce a partir dele"""
    command.upgrade(alembic_cfg, "0003")
    yield alembic_cfg
    _wipe_customer_data()
    command.downgrade(alembic_cfg, "base")


ORDER_COLUMNS = (
    "id, user_id, package_id, credits, amount_cents, status, provider, provider_payment_id, "
    "idempotency_key, billing_name, billing_email, billing_phone, billing_cpf_masked, "
    "billing_cep, billing_street, billing_number, billing_district, billing_city, "
    "billing_state, expires_at, paid_at"
)


def _legacy_order(cur: pymysql.cursors.Cursor, order_id: str, user_id: int, status: str) -> None:
    paid_at = "NOW(6)" if status == "paid" else "NULL"
    cur.execute(
        f"INSERT INTO orders ({ORDER_COLUMNS}) VALUES (%s, %s, 2, 20, 8000, %s, 'sandbox', %s, "  # noqa: S608
        "%s, 'Ana', 'ana@example.com', '71998765432', '***.982.247-**', '40110100', 'Rua', '1', "
        f"'Centro', 'Salvador', 'BA', NOW(6) + INTERVAL 30 MINUTE, {paid_at})",
        (order_id, user_id, status, f"pix-{order_id}", f"key-{order_id}"),
    )


def _seed_legacy(cur: pymysql.cursors.Cursor) -> dict[str, int]:
    """Três pessoas: duas com compras e débitos, uma só com pedido pendente (sem carteira)"""
    _legacy_order(cur, "00000000-0000-0000-0000-000000000011", 11, "paid")
    _legacy_order(cur, "00000000-0000-0000-0000-000000000012", 11, "pending")
    _legacy_order(cur, "00000000-0000-0000-0000-000000000013", 12, "paid")
    _legacy_order(cur, "00000000-0000-0000-0000-000000000014", 13, "pending")
    cur.executemany(
        "INSERT INTO credit_wallets (user_id, balance) VALUES (%s, %s)", [(11, 17), (12, 20)]
    )
    cur.executemany(
        "INSERT INTO credit_ledger (user_id, delta, reason, reference_id, balance_after) "
        "VALUES (%s, %s, %s, %s, %s)",
        [
            (11, 20, "purchase", "00000000-0000-0000-0000-000000000011", 20),
            (11, -3, "capture", "cap-11", 17),
            (12, 20, "purchase", "00000000-0000-0000-0000-000000000013", 20),
        ],
    )
    return {"orders": 4, "credit_wallets": 2, "credit_ledger": 3}


def _snapshot(cur: pymysql.cursors.Cursor, owner_column: str) -> dict[str, Any]:
    cur.execute(f"SELECT {owner_column}, balance FROM credit_wallets ORDER BY 1")  # noqa: S608
    balances = cur.fetchall()
    cur.execute("SELECT id, status FROM orders ORDER BY id")
    statuses = cur.fetchall()
    return {
        "counts": {
            t: _scalar(cur, f"SELECT COUNT(*) FROM {t}")  # noqa: S608
            for t in ("orders", "credit_wallets", "credit_ledger")
        },
        "balances": balances,
        "statuses": statuses,
        "total_delta": int(_scalar(cur, "SELECT SUM(delta) FROM credit_ledger")),
        "total_balance": int(_scalar(cur, "SELECT SUM(balance) FROM credit_wallets")),
    }


def _partition_count(cur: pymysql.cursors.Cursor, table: str) -> int:
    return int(
        _scalar(
            cur,
            "SELECT COUNT(PARTITION_NAME) FROM information_schema.PARTITIONS "
            "WHERE TABLE_SCHEMA = 'veriditi' AND TABLE_NAME = %s",
            table,
        )
    )


def _foreign_keys(cur: pymysql.cursors.Cursor) -> set[str]:
    cur.execute(
        "SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS "
        "WHERE TABLE_SCHEMA = 'veriditi' AND CONSTRAINT_TYPE = 'FOREIGN KEY' "
        "AND TABLE_NAME IN ('orders', 'credit_ledger', 'credit_wallets')"
    )
    return {row[0] for row in cur.fetchall()}


def _index_names(cur: pymysql.cursors.Cursor, table: str) -> set[str]:
    cur.execute(f"SHOW INDEX FROM {table}")  # noqa: S608
    return {row[2] for row in cur.fetchall()}


def test_upgrade_backfills_the_personal_tenant_and_keeps_rows_and_balances(legacy: Config) -> None:
    with _migrator() as conn, conn.cursor() as cur:
        expected_counts = _seed_legacy(cur)
        before = _snapshot(cur, "user_id")
    assert before["counts"] == expected_counts
    assert (before["total_delta"], before["total_balance"]) == (37, 37)

    command.upgrade(legacy, "head")

    with _migrator() as conn, conn.cursor() as cur:
        after = _snapshot(cur, "tenant_id")
        # Mesmas linhas, mesmos saldos (a chave da carteira agora é o tenant = o usuário)
        assert after == before
        # Backfill: o tenant pessoal tem id = user_id, em toda linha
        assert _scalar(cur, "SELECT COUNT(*) FROM orders WHERE tenant_id <> user_id") == 0
        assert (
            _scalar(cur, "SELECT COUNT(*) FROM credit_ledger WHERE tenant_id <> actor_user_id") == 0
        )
        assert _scalar(cur, "SELECT COUNT(*) FROM credit_ledger WHERE tenant_id IS NULL") == 0
        # O saldo é a soma do ledger, por tenant (a reconciliação que substitui a FK)
        cur.execute(
            "SELECT w.tenant_id FROM credit_wallets w "
            "LEFT JOIN (SELECT tenant_id, SUM(delta) s FROM credit_ledger GROUP BY tenant_id) l "
            "ON l.tenant_id = w.tenant_id WHERE w.balance <> COALESCE(l.s, 0)"
        )
        assert cur.fetchall() == ()

        # Esquema alvo da §5.15
        assert (_partition_count(cur, "orders"), _partition_count(cur, "credit_ledger")) == (8, 8)
        assert _partition_count(cur, "credit_wallets") == 0
        assert _foreign_keys(cur) == set()
        assert _index_names(cur, "orders") == {
            "PRIMARY",
            "uq_orders_tenant_id_idempotency_key",
            "uq_orders_tenant_id_provider_payment_id",
            "ix_orders_id",
            "ix_orders_provider_payment_id",
            "ix_orders_tenant_id_created_at",
        }
        assert _index_names(cur, "credit_ledger") == {
            "PRIMARY",
            "uq_credit_ledger_tenant_id_reason_reference_id",
            "ix_credit_ledger_id",
        }
        assert _index_names(cur, "credit_wallets") == {"PRIMARY"}

    # O AUTO_INCREMENT segue de onde estava: um movimento novo não reaproveita id
    with _runtime() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO credit_ledger (tenant_id, actor_user_id, delta, reason, reference_id, "
            "balance_after) VALUES (11, 11, -1, 'capture', 'cap-11-b', 16)"
        )
        assert cur.lastrowid == 4


def test_downgrade_returns_to_the_user_schema_and_keeps_the_data(legacy: Config) -> None:
    with _migrator() as conn, conn.cursor() as cur:
        _seed_legacy(cur)
        before = _snapshot(cur, "user_id")
    command.upgrade(legacy, "head")

    command.downgrade(legacy, "0003")

    with _migrator() as conn, conn.cursor() as cur:
        assert _snapshot(cur, "user_id") == before
        assert (_partition_count(cur, "orders"), _partition_count(cur, "credit_ledger")) == (0, 0)
        assert _foreign_keys(cur) == {
            "fk_orders_package_id_credit_packages",
            "fk_credit_ledger_user_id_credit_wallets",
        }
        assert _index_names(cur, "credit_ledger") == {
            "PRIMARY",
            "uq_credit_ledger_reason_reference_id",
            "ix_credit_ledger_user_id_id",
        }
    # E sobe de novo sem perder nada
    command.upgrade(legacy, "head")
    with _migrator() as conn, conn.cursor() as cur:
        assert _snapshot(cur, "tenant_id") == before


def test_downgrade_refuses_organization_data_before_any_ddl(legacy: Config) -> None:
    command.upgrade(legacy, "head")
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO credit_wallets (tenant_id, balance) VALUES (%s, 5)", (ORG,))

    with pytest.raises(RuntimeError, match="downgrade recusado"):
        command.downgrade(legacy, "0003")

    with _migrator() as conn, conn.cursor() as cur:
        # Nada mudou: segue particionada e na revisão mais nova
        assert (_partition_count(cur, "orders"), _partition_count(cur, "credit_ledger")) == (8, 8)
        assert _scalar(cur, "SELECT version_num FROM alembic_version_payment") == "0005"
        # Corrigido o dado, o downgrade roda do zero
        cur.execute("DELETE FROM credit_wallets WHERE tenant_id = %s", (ORG,))
    command.downgrade(legacy, "0003")
    with _migrator() as conn, conn.cursor() as cur:
        assert _scalar(cur, "SELECT version_num FROM alembic_version_payment") == "0003"


@pytest.mark.parametrize(
    "statement", ["UPDATE credit_ledger SET delta = 1", "DELETE FROM credit_ledger"]
)
def test_runtime_still_cannot_rewrite_the_partitioned_ledger(
    migrated: Config, statement: str
) -> None:
    # O GRANT de tabela sobrevive ao ALTER ... PARTITION: só SELECT e INSERT no ledger
    with _runtime() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO credit_wallets (tenant_id, balance) VALUES (91, 1)")
        cur.execute(
            "INSERT INTO credit_ledger (tenant_id, actor_user_id, delta, reason, reference_id, "
            "balance_after) VALUES (91, 91, 1, 'adjustment', 'adj-91', 1)"
        )
        with pytest.raises(pymysql.err.OperationalError) as exc:
            cur.execute(statement)
    assert exc.value.args[0] == TABLE_ACCESS_DENIED


# Fila de avisos do provedor (#23)


class _ApprovingProvider:
    """Aprova qualquer pagamento pelo valor do pedido; a cobrança vem do sandbox"""

    name = "mercadopago"

    def __init__(self) -> None:
        self.amount_cents = 2500
        self.reference: str | None = None
        self._inner = SandboxPixProvider(
            pix_key="pagamentos@veriditi.app", merchant_name="Veriditi", merchant_city="Salvador"
        )

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        self.reference = request.external_reference
        return await self._inner.create_pix_charge(request)

    async def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        return await self._inner.create_checkout(request)

    def verify_webhook(
        self, headers: Mapping[str, str], query: Mapping[str, str]
    ) -> WebhookNotice | None:
        return WebhookNotice(query["data.id"]) if headers.get("x-test") == "ok" else None

    async def fetch_payment(self, provider_payment_id: str) -> ProviderPayment:
        await asyncio.sleep(0.05)  # alarga a janela em que as réplicas disputam a linha
        return ProviderPayment(
            provider_payment_id,
            ProviderPaymentStatus.APPROVED,
            self.amount_cents,
            self.reference,
        )


async def test_upsert_of_a_notice_reopens_the_row_and_keeps_one_row_per_payment(
    migrated: Config,
) -> None:
    db = Database(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            db_host=HOST,
            db_port=PORT,
            db_password=RUNTIME_PASSWORD,  # type: ignore[arg-type]
            internal_api_token=TOKEN,  # type: ignore[arg-type]
        ).database_url
    )
    first_at = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    try:
        async for session in db.session():
            repo = SqlAlchemyUnitOfWork(session).webhooks
            event_id = await repo.record("mercadopago", "9001", now=first_at)
            event = await repo.claim(event_id)
            assert event is not None
            await repo.mark_processed(event, now=first_at)
            assert await repo.claim(event_id) is None  # já processada

            again = await repo.record("mercadopago", "9001", now=first_at + timedelta(seconds=7))
            assert again == event_id  # a mesma linha, reaberta
            reopened = await repo.claim(event_id)
            assert reopened is not None
            assert reopened.received_at == first_at + timedelta(seconds=7)
            await session.rollback()
    finally:
        await db.dispose()

    with _runtime() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*), MAX(processed_at IS NULL) FROM payment_webhook_events")
        assert cur.fetchone() == (1, 1)


async def test_concurrent_processing_of_one_notice_credits_once(migrated: Config) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_host=HOST,
        db_port=PORT,
        db_password=RUNTIME_PASSWORD,  # type: ignore[arg-type]
        internal_api_token=TOKEN,  # type: ignore[arg-type]
    )
    provider = _ApprovingProvider()
    db = Database(settings.database_url)
    app = create_app(settings, db, InMemoryAuditLogger(), provider=provider)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = gateway_headers(41, "a@x.com")
        created = await client.post(
            "/orders",
            json={"package_code": "basico", "billing": BILLING},
            headers={**headers, "Idempotency-Key": "key-mysql-41"},
        )
        order_id = created.json()["id"]
        with _runtime() as conn, conn.cursor() as cur:
            cur.execute("SELECT provider_payment_id FROM orders WHERE id = %s", (order_id,))
            ((pid,),) = cur.fetchall()

        res = await client.post(
            f"/webhooks/payments/mercadopago?data.id={pid}", headers={"x-test": "ok"}
        )
        assert res.status_code == 200
        with _runtime() as conn, conn.cursor() as cur:
            cur.execute("UPDATE payment_webhook_events SET processed_at = NULL")
            cur.execute("SELECT id FROM payment_webhook_events")
            ((event_id,),) = cur.fetchall()

        # Várias réplicas (e a tarefa adiada) disputam o mesmo aviso
        await asyncio.gather(*(process_notice(app, event_id) for _ in range(6)))

        assert _ledger_matches_wallet(41) == (5, 5)
        assert (await client.get("/credits/balance", headers=headers)).json()["balance"] == 5


def test_runtime_has_dml_only_on_the_outbox(migrated: Config) -> None:
    with _runtime() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO payment_outbox (event_id, stream, payload)"
            " VALUES (UUID(), 'events.audit', '{}')"
        )
        cur.execute("UPDATE payment_outbox SET published_at = NOW(6), attempts = 1")
        cur.execute("DELETE FROM payment_outbox")
        for statement in (
            "DROP TABLE payment_outbox",
            "ALTER TABLE payment_outbox ADD COLUMN x INT",
        ):
            with pytest.raises(pymysql.err.OperationalError) as denied:
                cur.execute(statement)
            assert denied.value.args[0] == TABLE_ACCESS_DENIED


async def test_two_relay_replicas_publish_each_row_once(migrated: Config) -> None:
    from payment_service.models import OUTBOX
    from veriditi_common.outbox import OutboxRelay

    class Sink:
        def __init__(self) -> None:
            self.ids: list[str] = []

        async def xadd(self, name: str, fields: Mapping[str, str], **_: Any) -> str:
            await asyncio.sleep(0.01)  # segura o lock para a outra réplica tentar
            self.ids.append(fields["event_id"])
            return "1-0"

    with _runtime() as conn, conn.cursor() as cur:
        for i in range(40):
            cur.execute(
                "INSERT INTO payment_outbox (event_id, stream, payload) "
                "VALUES (UUID(), 'events.audit', JSON_OBJECT('i', %s))",
                (i,),
            )
    db = Database(
        f"mysql+aiomysql://{RUNTIME}:{RUNTIME_PASSWORD}@{HOST}:{PORT}/veriditi?charset=utf8mb4"
    )
    sink = Sink()
    try:
        replicas = [OutboxRelay(db, OUTBOX, sink, batch=10) for _ in range(2)]  # type: ignore[arg-type]
        for _ in range(4):
            await asyncio.gather(*(r.run_once() for r in replicas))
    finally:
        await db.dispose()

    assert len(sink.ids) == 40
    assert len(set(sink.ids)) == 40
