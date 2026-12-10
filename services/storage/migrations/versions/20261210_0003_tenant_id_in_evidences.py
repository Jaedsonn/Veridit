"""tenant_id e created_by_user_id em evidences, com PARTITION BY HASH(tenant_id) (#109)

Expand/contract da §5.15 do docs/banco-de-dados.md. A prova passa a pertencer ao tenant e
guarda quem a pediu (`created_by_user_id`, antes `user_id`); backfill `tenant_id =
created_by_user_id` (o tenant pessoal tem `id = user_id`, #103).

- `evidences`: PK `(tenant_id, id)` + `ix_evidences_id` (id UUID; erro 1503), UNIQUE
  `(tenant_id, capture_id)` no lugar de `(capture_id)`, índice `(tenant_id, created_at, id)` e o
  `PARTITION BY` num `ALTER` só (decisão da #101).
- `evidence_files`: não particiona e não ganha `tenant_id`; herda o tenant pelo `evidence_id`.
  A FK para `evidences` sai antes (tabela particionada não aceita FK, erro 1506) e o índice
  `ix_evidence_files_evidence_id` cobre a busca dos arquivos da prova. O UNIQUE
  `(evidence_id, kind)` já começa por `evidence_id`, mas o índice próprio deixa explícito o que
  substitui a FK.

As chaves antigas do bucket (`{user_id}/…`) ficam onde estão: o Object Lock não deixa mover, e
para a conta pessoal o `user_id` é o próprio tenant. Prova nova vai para `tenants/<tenant_id>/…`.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text
from sqlalchemy.dialects import mysql

from veriditi_common.tenant_partitioning import partition_clause, remove_partitioning

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "fk_evidence_files_evidence_id_evidences", "evidence_files", type_="foreignkey"
    )
    op.create_index("ix_evidence_files_evidence_id", "evidence_files", ["evidence_id"])

    op.execute("ALTER TABLE evidences RENAME COLUMN user_id TO created_by_user_id")
    op.add_column("evidences", sa.Column("tenant_id", mysql.BIGINT(), nullable=True))
    op.execute("UPDATE evidences SET tenant_id = created_by_user_id WHERE tenant_id IS NULL")
    op.alter_column("evidences", "tenant_id", existing_type=mysql.BIGINT(), nullable=False)
    op.execute(
        "ALTER TABLE evidences "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (tenant_id, id), "
        "DROP INDEX uq_evidences_capture_id, "
        "DROP INDEX ix_evidences_user_id_created_at_id, "
        "ADD UNIQUE KEY uq_evidences_tenant_id_capture_id (tenant_id, capture_id), "
        "ADD KEY ix_evidences_tenant_id_created_at_id (tenant_id, created_at, id), "
        "ADD KEY ix_evidences_id (id) "
        f"{partition_clause()}"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if (
        bind.dialect.name == "mysql"
        and bind.execute(
            text("SELECT 1 FROM evidences WHERE tenant_id <> created_by_user_id LIMIT 1")
        ).first()
    ):
        raise RuntimeError(
            "downgrade recusado: evidences tem dado de organização que o esquema antigo (por "
            "user_id) não representa; apague-o ou migre-o antes (docs/banco-de-dados.md §15)"
        )
    remove_partitioning(bind, "evidences")
    op.execute(
        "ALTER TABLE evidences "
        "DROP PRIMARY KEY, ADD PRIMARY KEY (id), "
        "DROP INDEX uq_evidences_tenant_id_capture_id, "
        "DROP INDEX ix_evidences_tenant_id_created_at_id, "
        "DROP INDEX ix_evidences_id, "
        "ADD UNIQUE KEY uq_evidences_capture_id (capture_id), "
        "ADD KEY ix_evidences_user_id_created_at_id (created_by_user_id, created_at, id)"
    )
    op.drop_column("evidences", "tenant_id")
    op.execute("ALTER TABLE evidences RENAME COLUMN created_by_user_id TO user_id")

    op.create_foreign_key(
        "fk_evidence_files_evidence_id_evidences",
        "evidence_files",
        "evidences",
        ["evidence_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_index("ix_evidence_files_evidence_id", table_name="evidence_files")
