"""SQL do particionamento por tenant: o comportamento real fica em tests/mysql (#101)"""

import pytest
import sqlalchemy as sa

from veriditi_common import tenant_partitioning as tp


def test_clause_is_hash_by_tenant_with_eight_partitions() -> None:
    assert tp.partition_clause() == "PARTITION BY HASH(tenant_id) PARTITIONS 8"
    assert tp.partition_clause(16).endswith("PARTITIONS 16")


def test_alter_and_remove_sql() -> None:
    assert tp.partition_table_sql("credit_ledger") == (
        "ALTER TABLE `credit_ledger` PARTITION BY HASH(tenant_id) PARTITIONS 8"
    )
    assert tp.remove_partitioning_sql("orders") == "ALTER TABLE `orders` REMOVE PARTITIONING"


@pytest.mark.parametrize("table", ["", "a b", "x`; DROP TABLE y; --", "t" * 65])
def test_table_name_is_whitelisted(table: str) -> None:
    with pytest.raises(ValueError, match="tabela inválida"):
        tp.partition_table_sql(table)


@pytest.mark.parametrize("partitions", [0, -1, 8193])
def test_partition_count_is_bounded(partitions: int) -> None:
    with pytest.raises(ValueError, match="partições"):
        tp.partition_clause(partitions)


def test_helpers_do_nothing_on_sqlite() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.connect() as conn:
        conn.execute(sa.text("CREATE TABLE t (tenant_id INTEGER, id INTEGER)"))
        tp.partition_table(conn, "t")
        tp.remove_partitioning(conn, "t")
