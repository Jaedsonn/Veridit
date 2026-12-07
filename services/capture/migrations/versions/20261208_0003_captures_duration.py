"""duration_seconds em captures (#31): duração da gravação de vídeo

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK = "ck_captures_duration_matches_type"


def upgrade() -> None:
    op.add_column("captures", sa.Column("duration_seconds", mysql.TINYINT(), nullable=True))
    # Vídeos pedidos antes desta revisão gravariam o padrão de 30 s
    op.execute(
        "UPDATE captures SET duration_seconds = 30 WHERE type = 'video'"
        " AND duration_seconds IS NULL"
    )
    op.create_check_constraint(
        op.f(CHECK),
        "captures",
        "(type = 'video' AND duration_seconds BETWEEN 10 AND 60)"
        " OR (type <> 'video' AND duration_seconds IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f(CHECK), "captures", type_="check")
    op.drop_column("captures", "duration_seconds")
