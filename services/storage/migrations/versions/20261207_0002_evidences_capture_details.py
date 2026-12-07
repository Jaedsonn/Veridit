"""título, URL e horários da captura em evidences (#28, REQ12/REQ13)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Colunas NOT NULL sem valor para provas antigas: o dado só existe no manifest do bucket.
    # Nenhuma prova foi gravada antes desta revisão (a captura é a #29); em dev, make reset
    if op.get_bind().execute(sa.text("SELECT COUNT(*) FROM evidences")).scalar():
        raise RuntimeError("evidences tem linhas: a 0002 exige a tabela vazia (dev: make reset)")
    op.add_column("evidences", sa.Column("title", mysql.VARCHAR(200), nullable=True))
    op.add_column("evidences", sa.Column("url", mysql.VARCHAR(2048), nullable=False))
    op.add_column("evidences", sa.Column("started_at", mysql.DATETIME(fsp=6), nullable=False))
    op.add_column("evidences", sa.Column("finished_at", mysql.DATETIME(fsp=6), nullable=False))
    op.create_index(
        op.f("ix_evidences_user_id_created_at_id"), "evidences", ["user_id", "created_at", "id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_evidences_user_id_created_at_id"), table_name="evidences")
    for column in ("finished_at", "started_at", "url", "title"):
        op.drop_column("evidences", column)
