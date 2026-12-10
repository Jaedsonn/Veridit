"""PK, UNIQUE e índices por tenant e PARTITION BY HASH(tenant_id) em orders e credit_ledger (#107)

Esquema de partição decidido na #101 (ADR-027): `HASH(tenant_id) PARTITIONS 8`, via
`veriditi_common.tenant_partitioning`. `credit_wallets` não particiona (1 linha por tenant) e já
tem PK `tenant_id` desde a 0004. Cada tabela leva UM `ALTER` com a troca de PK/UNIQUE/índices e o
`PARTITION BY` no fim (sem vírgula antes): o MySQL copia a tabela uma vez só e bloqueia escrita
durante a cópia (janela de manutenção com volume, §15).

- `orders`: PK `(tenant_id, id)` + `ix_orders_id` (o id é UUID, o UNIQUE só de `id` seria 1503);
  UNIQUE `(tenant_id, idempotency_key)` e `(tenant_id, provider_payment_id)`; índices
  `(tenant_id, created_at)` e `(provider_payment_id)`. Este último serve ao webhook do PIX, que
  não conhece o tenant: a UNIQUE começa por `tenant_id` e não serve a essa busca, que sem ele
  leria a tabela inteira; com ele, é uma sonda por partição (o que o spike da #101 mediu).
- `credit_ledger`: PK `(tenant_id, id)` + `ix_credit_ledger_id` (o InnoDB exige o AUTO_INCREMENT
  como 1ª coluna de algum índice, erro 1075); UNIQUE `(tenant_id, reason, reference_id)`. A PK já
  atende o extrato paginado, então sai `ix_credit_ledger_user_id_id`.

Sem GRANT novo: o de tabela sobrevive ao ALTER, e só o `migrator` roda DDL de partição.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text
from sqlalchemy.engine import Connection

from veriditi_common.tenant_partitioning import partition_clause, remove_partitioning

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mesma faixa da 0004; copiada para a migration não mudar junto com a lib
ORG_TENANT_ID_FLOOR = 1_000_000_000_000_000


def _refuse_if_organization_data(bind: Connection) -> None:
    """Antes de qualquer DDL: sem `tenant_id` nas chaves, linhas de tenants diferentes colidem"""
    if bind.dialect.name != "mysql":
        return
    checks = {
        "credit_wallets": f"tenant_id >= {ORG_TENANT_ID_FLOOR}",
        "orders": "tenant_id <> user_id",
        "credit_ledger": "tenant_id <> actor_user_id",
    }
    for table, condition in checks.items():
        found = bind.execute(text(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1")).first()  # noqa: S608
        if found is not None:
            raise RuntimeError(
                f"downgrade recusado: {table} tem dado de organização que o esquema antigo (por "
                "user_id) não representa; apague-o ou migre-o antes (docs/banco-de-dados.md §15)"
            )


def upgrade() -> None:
    clause = partition_clause()
    op.execute(
        "ALTER TABLE orders "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (tenant_id, id), "
        "DROP INDEX uq_orders_user_id_idempotency_key, "
        "DROP INDEX uq_orders_provider_payment_id, "
        "DROP INDEX ix_orders_user_id_created_at, "
        "ADD UNIQUE KEY uq_orders_tenant_id_idempotency_key (tenant_id, idempotency_key), "
        "ADD UNIQUE KEY uq_orders_tenant_id_provider_payment_id (tenant_id, provider_payment_id), "
        "ADD KEY ix_orders_id (id), "
        "ADD KEY ix_orders_provider_payment_id (provider_payment_id), "
        "ADD KEY ix_orders_tenant_id_created_at (tenant_id, created_at) "
        f"{clause}"
    )
    op.execute(
        "ALTER TABLE credit_ledger "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (tenant_id, id), "
        "DROP INDEX uq_credit_ledger_reason_reference_id, "
        "DROP INDEX ix_credit_ledger_user_id_id, "
        "ADD KEY ix_credit_ledger_id (id), "
        "ADD UNIQUE KEY uq_credit_ledger_tenant_id_reason_reference_id "
        "(tenant_id, reason, reference_id) "
        f"{clause}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    _refuse_if_organization_data(bind)

    remove_partitioning(bind, "credit_ledger")
    op.execute(
        "ALTER TABLE credit_ledger "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (id), "
        "DROP INDEX uq_credit_ledger_tenant_id_reason_reference_id, "
        "DROP INDEX ix_credit_ledger_id, "
        "ADD UNIQUE KEY uq_credit_ledger_reason_reference_id (reason, reference_id), "
        "ADD KEY ix_credit_ledger_user_id_id (actor_user_id, id)"
    )
    remove_partitioning(bind, "orders")
    op.execute(
        "ALTER TABLE orders "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (id), "
        "DROP INDEX uq_orders_tenant_id_idempotency_key, "
        "DROP INDEX uq_orders_tenant_id_provider_payment_id, "
        "DROP INDEX ix_orders_id, "
        "DROP INDEX ix_orders_provider_payment_id, "
        "DROP INDEX ix_orders_tenant_id_created_at, "
        "ADD UNIQUE KEY uq_orders_user_id_idempotency_key (user_id, idempotency_key), "
        "ADD UNIQUE KEY uq_orders_provider_payment_id (provider_payment_id), "
        "ADD KEY ix_orders_user_id_created_at (user_id, created_at)"
    )
