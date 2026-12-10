"""tenant_id e created_by_user_id em captures, com PARTITION BY HASH(tenant_id) (#109)

Expand/contract da §5.15 do docs/banco-de-dados.md. A captura passa a pertencer ao tenant
(conta pessoal ou organização) e guarda quem pediu (`created_by_user_id`, antes `user_id`).
O tenant pessoal tem `id = user_id` (#103), então o backfill é `tenant_id = created_by_user_id`.

Depois do backfill, um só `ALTER` troca PK, UNIQUE e índice e particiona (decisão da #101,
`veriditi_common.tenant_partitioning`): o MySQL copia a tabela uma vez e bloqueia escrita durante
a cópia. `id` é UUID: a PK `(tenant_id, id)` vem com `ix_captures_id` comum (o UNIQUE só de `id`
seria o erro 1503).

DDL do MySQL não é transacional: um pod antigo gravando entre o backfill e o NOT NULL deixa
`tenant_id` nulo e o `MODIFY` falha (§15). Sem GRANT novo: o `migrator` roda o DDL.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text
from sqlalchemy.dialects import mysql

from veriditi_common.tenant_partitioning import partition_clause, remove_partitioning

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE captures RENAME COLUMN user_id TO created_by_user_id")
    op.add_column("captures", sa.Column("tenant_id", mysql.BIGINT(), nullable=True))
    op.execute("UPDATE captures SET tenant_id = created_by_user_id WHERE tenant_id IS NULL")
    op.alter_column("captures", "tenant_id", existing_type=mysql.BIGINT(), nullable=False)
    op.execute(
        "ALTER TABLE captures "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (tenant_id, id), "
        "DROP INDEX uq_captures_user_id_idempotency_key, "
        "DROP INDEX ix_captures_user_id_requested_at_id, "
        "ADD UNIQUE KEY uq_captures_tenant_id_idempotency_key (tenant_id, idempotency_key), "
        "ADD KEY ix_captures_tenant_id_requested_at_id (tenant_id, requested_at, id), "
        "ADD KEY ix_captures_id (id) "
        f"{partition_clause()}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    # O esquema antigo é por pessoa: captura de organização não teria dono
    if (
        bind.dialect.name == "mysql"
        and bind.execute(
            text("SELECT 1 FROM captures WHERE tenant_id <> created_by_user_id LIMIT 1")
        ).first()
    ):
        raise RuntimeError(
            "downgrade recusado: captures tem dado de organização que o esquema antigo (por "
            "user_id) não representa; apague-o ou migre-o antes (docs/banco-de-dados.md §15)"
        )
    remove_partitioning(bind, "captures")
    op.execute(
        "ALTER TABLE captures "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (id), "
        "DROP INDEX uq_captures_tenant_id_idempotency_key, "
        "DROP INDEX ix_captures_tenant_id_requested_at_id, "
        "DROP INDEX ix_captures_id, "
        "ADD UNIQUE KEY uq_captures_user_id_idempotency_key (created_by_user_id, idempotency_key), "
        "ADD KEY ix_captures_user_id_requested_at_id (created_by_user_id, requested_at, id)"
    )
    op.drop_column("captures", "tenant_id")
    op.execute("ALTER TABLE captures RENAME COLUMN created_by_user_id TO user_id")
