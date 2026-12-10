"""tenant_id em audit_events e os índices da trilha por organização (#110, §5.5)

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # NULL sem default: os eventos antigos ficam sem tenant e o hash deles não muda (chain.py).
    # INSTANT só mexe no dicionário de dados, sem reconstruir a tabela nem travar a ingestão.
    # O GRANT da 0001 é por tabela (SELECT, INSERT): a coluna nova já entra nele
    op.execute("ALTER TABLE audit_events ADD COLUMN tenant_id BIGINT NULL, ALGORITHM=INSTANT")
    op.create_index(
        op.f("ix_audit_events_tenant_id_occurred_at"),
        "audit_events",
        ["tenant_id", "occurred_at"],
    )
    op.create_index(op.f("ix_audit_events_tenant_id_id"), "audit_events", ["tenant_id", "id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_audit_events_tenant_id_id"), table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_tenant_id_occurred_at"), table_name="audit_events")
    op.drop_column("audit_events", "tenant_id")
