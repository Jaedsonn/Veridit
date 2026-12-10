"""tenant_id em orders, credit_wallets e credit_ledger com backfill ([S2-48], #107)

Expand/contract da §5.15 do docs/banco-de-dados.md: os créditos passam a pertencer ao tenant.
O tenant pessoal tem `id = user_id` (invariante da #103), então o backfill é `tenant_id =
user_id` sem ler tabela do auth. Dado novo usa o `X-Tenant-Id` do contexto.

- `orders`: `tenant_id` BIGINT NULL → backfill → NOT NULL; `user_id` fica (comprador). Saem a
  FK para `credit_packages` e o `ix_orders_package_id` dela (a tabela será particionada na 0005).
- `credit_wallets`: `user_id` vira `tenant_id` (RENAME COLUMN). A PK é a mesma coluna e os valores
  já são o tenant pessoal, então não há backfill nem cópia da tabela.
- `credit_ledger`: `tenant_id` NULL → backfill → NOT NULL; `user_id` vira `actor_user_id` (quem
  agiu). Sai a FK para `credit_wallets`; a integridade passa ao código e ao teste de reconciliação.

As chaves e o `PARTITION BY` ficam na 0005. Sem GRANT novo: o de tabela já cobre as colunas, e o
`payment_svc` segue sem UPDATE no ledger (o UPDATE do backfill roda no `migrator`).

DDL do MySQL não é transacional: pare os pods do payment antes de migrar (§15). Um pod antigo
gravando entre o backfill e o NOT NULL deixaria uma linha com `tenant_id` NULL e o `MODIFY`
falharia.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import Connection

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Faixa das organizações (veriditi_common.tenancy.ORG_TENANT_ID_FLOOR): abaixo dela o tenant é
# pessoal. Copiado de propósito: a migration não pode mudar quando a lib mudar
ORG_TENANT_ID_FLOOR = 1_000_000_000_000_000


def _refuse_if_organization_data(bind: Connection) -> None:
    """Antes de qualquer DDL: o esquema antigo só tem donos pessoais e perderia o resto"""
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


def _tenant_id() -> sa.Column[int]:
    return sa.Column("tenant_id", mysql.BIGINT(), nullable=True)


def upgrade() -> None:
    # orders: a FK sai antes do índice que a servia
    op.drop_constraint("fk_orders_package_id_credit_packages", "orders", type_="foreignkey")
    op.drop_index("ix_orders_package_id", table_name="orders")
    op.add_column("orders", _tenant_id())
    op.execute("UPDATE orders SET tenant_id = user_id WHERE tenant_id IS NULL")
    op.alter_column("orders", "tenant_id", existing_type=mysql.BIGINT(), nullable=False)

    # credit_wallets: a mesma coluna passa a se chamar tenant_id. A FK do ledger sai antes
    op.drop_constraint(
        "fk_credit_ledger_user_id_credit_wallets", "credit_ledger", type_="foreignkey"
    )
    op.execute("ALTER TABLE credit_wallets RENAME COLUMN user_id TO tenant_id")

    # credit_ledger: tenant_id e actor_user_id
    op.add_column("credit_ledger", _tenant_id())
    op.execute("UPDATE credit_ledger SET tenant_id = user_id WHERE tenant_id IS NULL")
    op.alter_column("credit_ledger", "tenant_id", existing_type=mysql.BIGINT(), nullable=False)
    op.execute("ALTER TABLE credit_ledger RENAME COLUMN user_id TO actor_user_id")


def downgrade() -> None:
    _refuse_if_organization_data(op.get_bind())

    op.execute("ALTER TABLE credit_ledger RENAME COLUMN actor_user_id TO user_id")
    op.drop_column("credit_ledger", "tenant_id")
    op.execute("ALTER TABLE credit_wallets RENAME COLUMN tenant_id TO user_id")
    op.create_foreign_key(
        "fk_credit_ledger_user_id_credit_wallets",
        "credit_ledger",
        "credit_wallets",
        ["user_id"],
        ["user_id"],
        ondelete="RESTRICT",
    )

    op.drop_column("orders", "tenant_id")
    op.create_index("ix_orders_package_id", "orders", ["package_id"])
    op.create_foreign_key(
        "fk_orders_package_id_credit_packages",
        "orders",
        "credit_packages",
        ["package_id"],
        ["id"],
        ondelete="RESTRICT",
    )
