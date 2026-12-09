"""Esquema de partição por tenant (ADR-027, #101): `PARTITION BY HASH(tenant_id) PARTITIONS 8`

Uma fonte só para as migrations de payment (#107) e capture/storage (#109) e para os testes
marcados `mysql`. O desenho e a evidência do spike estão em `docs/banco-de-dados.md` §5.15 e
`docs/spikes/101-particionamento-tenant.md`.

O DDL de partição só roda no usuário `migrator` (ALTER). O usuário de runtime nunca precisa
dele: com HASH não há partição por organização para criar em tempo de execução
"""

import re

from sqlalchemy import text
from sqlalchemy.engine import Connection

# 8 partições (§15 do banco): o `ADD PARTITION`/`COALESCE PARTITION` que muda N copia todas as
# linhas (spike), então N sobra para o volume previsto em vez de ser ajustado depois
TENANT_PARTITIONS = 8
TENANT_PARTITION_COLUMN = "tenant_id"
# O MySQL aceita no máximo 8192 partições por tabela (subpartições incluídas)
MAX_PARTITIONS = 8192

_IDENTIFIER = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _table(name: str) -> str:
    if not _IDENTIFIER.match(name):
        raise ValueError(f"tabela inválida para DDL de partição: {name!r}")
    return f"`{name}`"


def _count(partitions: int) -> int:
    if not 1 <= partitions <= MAX_PARTITIONS:
        raise ValueError(f"partições fora de 1..{MAX_PARTITIONS}: {partitions}")
    return partitions


def partition_clause(partitions: int = TENANT_PARTITIONS) -> str:
    """Cláusula para o fim de um CREATE TABLE (ou do ALTER abaixo)"""
    return f"PARTITION BY HASH({TENANT_PARTITION_COLUMN}) PARTITIONS {_count(partitions)}"


def partition_table_sql(table: str, partitions: int = TENANT_PARTITIONS) -> str:
    """ALTER que particiona uma tabela existente; PK e toda UNIQUE já precisam ter `tenant_id`
    e a tabela não pode ter FK de nem para ela (erros 1503 e 1506)"""
    return f"ALTER TABLE {_table(table)} {partition_clause(partitions)}"


def remove_partitioning_sql(table: str) -> str:
    """Downgrade: volta a tabela a não particionada (os dados ficam)"""
    return f"ALTER TABLE {_table(table)} REMOVE PARTITIONING"


def partition_table(bind: Connection, table: str, partitions: int = TENANT_PARTITIONS) -> None:
    # No SQLite dos testes comuns não existe particionamento
    if bind.dialect.name == "mysql":
        bind.execute(text(partition_table_sql(table, partitions)))


def remove_partitioning(bind: Connection, table: str) -> None:
    if bind.dialect.name == "mysql":
        bind.execute(text(remove_partitioning_sql(table)))


def explain_partitions(
    bind: Connection, sql: str, params: dict[str, object] | None = None
) -> list[str]:
    """Partições que o `EXPLAIN` diz que a consulta lê (coluna `partitions`).

    Lista vazia quando o otimizador resolve a consulta antes de abrir a tabela ("no matching
    row in const table"): para provar a poda, a linha precisa existir.
    """
    row = bind.execute(text(f"EXPLAIN {sql}"), params or {}).mappings().one()
    value = row["partitions"]
    return str(value).split(",") if value else []
