"""Particionamento por tenant contra MySQL real (#101, ADR-027)

Tabelas sintéticas com o DDL alvo da §5.15. As #107 e #109 podem apontar as mesmas
asserções para as tabelas reais trocando `PROBE` pelos nomes de `credit_ledger`, `orders`,
`captures` e `evidences`
"""

import os
from collections.abc import AsyncIterator

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from veriditi_common import tenant_partitioning as tp
from veriditi_common.db import Database
from veriditi_common.migrations import grant_table_privileges, revoke_table_privileges

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = os.environ.get("CONTRACT_DB_PORT", "3317")
PASSWORDS = {
    "migrator": os.environ.get("DB_MIGRATOR_PASSWORD", "m"),
    "payment_svc": os.environ.get("PAYMENT_DB_PASSWORD", "p"),
}

ORG_FLOOR = 10**15  # ORG_TENANT_ID_FLOOR (#103): tenant pessoal < 10^15 <= organização
PERSONAL = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
ORGS = [ORG_FLOOR + 1, ORG_FLOOR + 2, ORG_FLOOR + 3]
TENANTS = PERSONAL + ORGS

# Errnos do MySQL
UNIQUE_WITHOUT_PARTITION_KEY = 1503
FK_WITH_PARTITIONING = 1506
AUTO_KEY_REQUIRED = 1075
DUPLICATE_ENTRY = 1062
TABLE_ACCESS_DENIED = 1142
NO_PARTITION_FOR_VALUE = 1526

LEDGER = "part_probe_ledger"
WALLETS = "part_probe_wallets"
EVIDENCES = "part_probe_evidences"
EVIDENCE_FILES = "part_probe_evidence_files"
ALL = [EVIDENCE_FILES, EVIDENCES, LEDGER, WALLETS, "part_probe_legacy"]
RUNTIME = "payment_svc"

# §5.15: credit_ledger com PK (tenant_id, id) e INDEX (id) por causa do AUTO_INCREMENT
LEDGER_DDL = f"""
CREATE TABLE {LEDGER} (
  tenant_id BIGINT NOT NULL,
  id BIGINT NOT NULL AUTO_INCREMENT,
  actor_user_id BIGINT NOT NULL,
  delta INT NOT NULL,
  reason ENUM('purchase','capture','refund','adjustment') NOT NULL,
  reference_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  provider_payment_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
  PRIMARY KEY (tenant_id, id),
  KEY ix_{LEDGER}_id (id),
  UNIQUE KEY uq_{LEDGER}_tenant_id_reason_reference_id (tenant_id, reason, reference_id),
  KEY ix_{LEDGER}_provider_payment_id (provider_payment_id)
) ENGINE=InnoDB {tp.partition_clause()}
"""
# credit_wallets: 1 linha por tenant, não particionada
WALLETS_DDL = (
    f"CREATE TABLE {WALLETS} (tenant_id BIGINT NOT NULL PRIMARY KEY, balance INT NOT NULL)"
)
# evidences (id é UUID, sem AUTO_INCREMENT): UNIQUE (capture_id) vira (tenant_id, capture_id), e o
# INDEX (id) comum (não único, é permitido) atende a verificação por id sem tenant
EVIDENCES_DDL = f"""
CREATE TABLE {EVIDENCES} (
  tenant_id BIGINT NOT NULL,
  id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  capture_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  PRIMARY KEY (tenant_id, id),
  KEY ix_{EVIDENCES}_id (id),
  UNIQUE KEY uq_{EVIDENCES}_tenant_id_capture_id (tenant_id, capture_id)
) ENGINE=InnoDB {tp.partition_clause()}
"""
# evidence_files: sem FK (1506), referência lógica por evidence_id, índice próprio no sha256
EVIDENCE_FILES_DDL = f"""
CREATE TABLE {EVIDENCE_FILES} (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  evidence_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  KEY ix_{EVIDENCE_FILES}_evidence_id (evidence_id),
  KEY ix_{EVIDENCE_FILES}_sha256 (sha256)
) ENGINE=InnoDB
"""


def _db(user: str) -> Database:
    return Database(f"mysql+aiomysql://{user}:{PASSWORDS[user]}@{HOST}:{PORT}/veriditi")


def _errno(exc: pytest.ExceptionInfo[DBAPIError]) -> int:
    return int(exc.value.orig.args[0])  # type: ignore[union-attr]


async def _drop_all(conn: sa.ext.asyncio.AsyncConnection) -> None:
    for table in ALL:
        await conn.execute(sa.text(f"DROP TABLE IF EXISTS {table}"))


@pytest.fixture
async def migrator() -> AsyncIterator[Database]:
    db = _db("migrator")
    async with db.engine.begin() as conn:
        await _drop_all(conn)
        for ddl in (LEDGER_DDL, WALLETS_DDL, EVIDENCES_DDL, EVIDENCE_FILES_DDL):
            await conn.execute(sa.text(ddl))
        await conn.run_sync(
            grant_table_privileges,
            table=LEDGER,
            privileges=["SELECT", "INSERT"],
            user=RUNTIME,
        )
        # Dados sintéticos: o EXPLAIN só mostra a partição se a linha existir
        for tenant in TENANTS:
            await conn.execute(
                sa.text(
                    f"INSERT INTO {LEDGER} (tenant_id, actor_user_id, delta, reason, "
                    "reference_id, provider_payment_id) "
                    "VALUES (:t, 1, 1, 'purchase', :ref, :pix)"
                ),
                {"t": tenant, "ref": f"ref-{tenant}", "pix": f"pix-{tenant}"},
            )
            await conn.execute(
                sa.text(f"INSERT INTO {EVIDENCES} (tenant_id, id, capture_id) VALUES (:t, :i, :c)"),
                {"t": tenant, "i": f"ev-{tenant}", "c": f"cap-{tenant}"},
            )
    yield db
    async with db.engine.begin() as conn:
        await conn.run_sync(
            revoke_table_privileges,
            table=LEDGER,
            privileges=["SELECT", "INSERT"],
            user=RUNTIME,
        )
        await _drop_all(conn)
    await db.dispose()


async def _partitions(db: Database, sql: str, **params: object) -> list[str]:
    async with db.engine.connect() as conn:
        return await conn.run_sync(lambda c: tp.explain_partitions(c, sql, params))


async def _partition_count(db: Database, table: str) -> int:
    async with db.engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    sa.text(
                        "SELECT COUNT(PARTITION_NAME) FROM information_schema.PARTITIONS "
                        "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t"
                    ),
                    {"t": table},
                )
            ).scalar_one()
        )


async def _expect_errno(db: Database, sql: str, errno: int) -> None:
    with pytest.raises(DBAPIError) as exc:
        async with db.engine.begin() as conn:
            await conn.execute(sa.text(sql))
    assert _errno(exc) == errno


# --- Poda: UMA partição por tenant_id ---------------------------------------------------------


@pytest.mark.parametrize("tenant", [PERSONAL[4], ORGS[0]], ids=["pessoal", "organizacao"])
async def test_tenant_id_filter_reads_one_partition(migrator: Database, tenant: int) -> None:
    for sql in (
        f"SELECT * FROM {LEDGER} WHERE tenant_id = :t ORDER BY id DESC LIMIT 20",
        f"SELECT * FROM {EVIDENCES} WHERE tenant_id = :t",
    ):
        assert len(await _partitions(migrator, sql, t=tenant)) == 1


async def test_primary_key_lookup_reads_one_partition(migrator: Database) -> None:
    async with migrator.engine.connect() as conn:
        id_ = (
            await conn.execute(sa.text(f"SELECT id FROM {LEDGER} WHERE tenant_id = 5"))
        ).scalar_one()

    parts = await _partitions(
        migrator, f"SELECT * FROM {LEDGER} WHERE tenant_id = :t AND id = :i", t=5, i=id_
    )

    assert len(parts) == 1


async def test_unique_key_lookup_reads_one_partition(migrator: Database) -> None:
    parts = await _partitions(
        migrator,
        f"SELECT * FROM {LEDGER} WHERE tenant_id = :t AND reason = 'purchase' "
        "AND reference_id = :r",
        t=5,
        r="ref-5",
    )

    assert len(parts) == 1


async def test_in_list_reads_only_the_partitions_of_those_tenants(migrator: Database) -> None:
    parts = await _partitions(migrator, f"SELECT * FROM {LEDGER} WHERE tenant_id IN (1, 2)")

    assert len(parts) == 2


async def test_evidence_lookup_by_id_alone_scans_every_partition(migrator: Database) -> None:
    # Verificação pública (RF17): acha a prova pelo id, sem tenant; o INDEX (id) comum é uma
    # sonda por partição, e o UNIQUE só de id é impossível (1503)
    parts = await _partitions(migrator, f"SELECT * FROM {EVIDENCES} WHERE id = 'ev-5'")

    assert len(parts) == tp.TENANT_PARTITIONS


async def test_query_without_tenant_id_scans_every_partition(migrator: Database) -> None:
    # O webhook do PIX (provider_payment_id sem tenant) e o cursor só por id: sem poda
    by_pix = await _partitions(
        migrator, f"SELECT * FROM {LEDGER} WHERE provider_payment_id = 'pix-5'"
    )
    by_id = await _partitions(migrator, f"SELECT * FROM {LEDGER} WHERE id = 1")

    assert len(by_pix) == len(by_id) == tp.TENANT_PARTITIONS


async def test_hash_does_not_give_each_organization_its_own_partition(migrator: Database) -> None:
    # Limitação conhecida (ADR-027): com HASH dois tenants dividem a partição (1 e 9 mod 8)
    first = await _partitions(migrator, f"SELECT * FROM {LEDGER} WHERE tenant_id = 1")
    ninth = await _partitions(migrator, f"SELECT * FROM {LEDGER} WHERE tenant_id = 9")

    assert first == ninth
    assert len(set(first)) == 1


async def test_every_tenant_fits_without_creating_partitions(migrator: Database) -> None:
    # Ao contrário de LIST (erro 1526), um tenant novo entra sem rotina prévia
    async with migrator.engine.begin() as conn:
        await conn.execute(
            sa.text(
                f"INSERT INTO {LEDGER} (tenant_id, actor_user_id, delta, reason, reference_id) "
                "VALUES (:t, 1, 1, 'purchase', 'novo')"
            ),
            {"t": ORG_FLOOR + 999_999},
        )


# --- Restrições do MySQL ----------------------------------------------------------------------


async def test_primary_key_without_tenant_id_is_rejected(migrator: Database) -> None:
    await _expect_errno(
        migrator,
        "CREATE TABLE part_probe_legacy (tenant_id BIGINT NOT NULL, id BIGINT NOT NULL, "
        f"PRIMARY KEY (id)) ENGINE=InnoDB {tp.partition_clause()}",
        UNIQUE_WITHOUT_PARTITION_KEY,
    )


async def test_unique_key_without_tenant_id_is_rejected(migrator: Database) -> None:
    await _expect_errno(
        migrator,
        f"ALTER TABLE {LEDGER} ADD UNIQUE KEY uq_sem_tenant (reason, reference_id)",
        UNIQUE_WITHOUT_PARTITION_KEY,
    )
    await _expect_errno(
        migrator,
        f"ALTER TABLE {EVIDENCES} ADD UNIQUE KEY uq_capture_id (capture_id)",
        UNIQUE_WITHOUT_PARTITION_KEY,
    )


async def test_foreign_keys_to_and_from_partitioned_tables_are_rejected(
    migrator: Database,
) -> None:
    await _expect_errno(
        migrator,
        f"ALTER TABLE {LEDGER} ADD CONSTRAINT fk_ledger_wallet "
        f"FOREIGN KEY (tenant_id) REFERENCES {WALLETS} (tenant_id)",
        FK_WITH_PARTITIONING,
    )
    await _expect_errno(
        migrator,
        f"ALTER TABLE {EVIDENCE_FILES} ADD CONSTRAINT fk_files_evidences "
        f"FOREIGN KEY (evidence_id) REFERENCES {EVIDENCES} (id)",
        FK_WITH_PARTITIONING,
    )


async def test_auto_increment_needs_an_index_starting_with_it(migrator: Database) -> None:
    await _expect_errno(
        migrator,
        "CREATE TABLE part_probe_legacy (tenant_id BIGINT NOT NULL, "
        "id BIGINT NOT NULL AUTO_INCREMENT, PRIMARY KEY (tenant_id, id)) "
        f"ENGINE=InnoDB {tp.partition_clause()}",
        AUTO_KEY_REQUIRED,
    )


# --- INSERT/SELECT básicos e idempotência por tenant -------------------------------------------


async def test_ledger_idempotency_is_per_tenant(migrator: Database) -> None:
    insert = (
        f"INSERT INTO {LEDGER} (tenant_id, actor_user_id, delta, reason, reference_id) "
        "VALUES (:t, 1, 1, 'refund', 'pedido-1')"
    )
    async with migrator.engine.begin() as conn:
        await conn.execute(sa.text(insert), {"t": 1})
        # O mesmo (reason, reference_id) em outro tenant é outro movimento
        await conn.execute(sa.text(insert), {"t": 2})

    with pytest.raises(DBAPIError) as exc:
        async with migrator.engine.begin() as conn:
            await conn.execute(sa.text(insert), {"t": 1})

    assert _errno(exc) == DUPLICATE_ENTRY


async def test_auto_increment_counter_belongs_to_the_table_not_the_tenant(
    migrator: Database,
) -> None:
    async with migrator.engine.connect() as conn:
        rows = (
            (
                await conn.execute(
                    sa.text(f"SELECT id FROM {LEDGER} WHERE tenant_id = :t ORDER BY id DESC"),
                    {"t": 1},
                )
            )
            .scalars()
            .all()
        )
        total = (await conn.execute(sa.text(f"SELECT COUNT(*) FROM {LEDGER}"))).scalar_one()
        ids = (await conn.execute(sa.text(f"SELECT COUNT(DISTINCT id) FROM {LEDGER}"))).scalar_one()

    assert rows == sorted(rows, reverse=True)
    # O contador é da tabela, não do tenant: nenhum id se repete entre tenants
    assert total == ids == len(TENANTS)


async def test_wallets_stay_unpartitioned_and_evidence_files_have_no_fk(
    migrator: Database,
) -> None:
    assert await _partition_count(migrator, WALLETS) == 0
    assert await _partition_count(migrator, EVIDENCE_FILES) == 0
    assert await _partition_count(migrator, LEDGER) == tp.TENANT_PARTITIONS
    assert await _partition_count(migrator, EVIDENCES) == tp.TENANT_PARTITIONS
    # A verificação pública por hash lê o índice próprio, sem tenant
    parts = await _partitions(
        migrator, f"SELECT * FROM {EVIDENCE_FILES} WHERE sha256 = :h", h="0" * 64
    )
    assert parts == []


# --- Quem faz o DDL de partição -----------------------------------------------------------------


async def test_runtime_user_cannot_run_partition_ddl_but_keeps_working(migrator: Database) -> None:
    runtime = _db(RUNTIME)
    try:
        for ddl in (
            f"ALTER TABLE {LEDGER} ADD PARTITION PARTITIONS 2",
            f"ALTER TABLE {LEDGER} COALESCE PARTITION 1",
            f"ALTER TABLE {LEDGER} REBUILD PARTITION p0",
            f"ALTER TABLE {LEDGER} REMOVE PARTITIONING",
        ):
            await _expect_errno(runtime, ddl, TABLE_ACCESS_DENIED)

        # O migrator muda N; o GRANT por tabela do serviço sobrevive e o INSERT segue valendo
        async with migrator.engine.begin() as conn:
            await conn.execute(sa.text(f"ALTER TABLE {LEDGER} ADD PARTITION PARTITIONS 2"))
        assert await _partition_count(migrator, LEDGER) == tp.TENANT_PARTITIONS + 2
        async with runtime.engine.begin() as conn:
            await conn.execute(
                sa.text(
                    f"INSERT INTO {LEDGER} (tenant_id, actor_user_id, delta, reason, "
                    "reference_id) VALUES (5, 1, 1, 'purchase', 'apos-add')"
                )
            )
    finally:
        await runtime.dispose()


async def test_helper_partitions_an_existing_table_and_removes_it(migrator: Database) -> None:
    async with migrator.engine.begin() as conn:
        await conn.execute(
            sa.text(
                "CREATE TABLE part_probe_legacy (id BIGINT NOT NULL AUTO_INCREMENT, "
                "tenant_id BIGINT NOT NULL, PRIMARY KEY (id)) ENGINE=InnoDB"
            )
        )
        # Expand/contract da #107 num ALTER só: troca a PK, cria o índice do AUTO_INCREMENT
        await conn.execute(
            sa.text(
                "ALTER TABLE part_probe_legacy DROP PRIMARY KEY, "
                "ADD PRIMARY KEY (tenant_id, id), ADD KEY ix_part_probe_legacy_id (id)"
            )
        )
        await conn.run_sync(tp.partition_table, "part_probe_legacy")
    assert await _partition_count(migrator, "part_probe_legacy") == tp.TENANT_PARTITIONS

    async with migrator.engine.begin() as conn:
        await conn.run_sync(tp.remove_partitioning, "part_probe_legacy")
    assert await _partition_count(migrator, "part_probe_legacy") == 0
