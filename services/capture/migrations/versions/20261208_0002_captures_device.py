"""device em captures (#30): desktop ou celular emulado

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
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
    # Com DEFAULT: as capturas já gravadas foram todas em desktop
    op.add_column(
        "captures",
        sa.Column(
            "device",
            mysql.ENUM("desktop", "mobile"),
            server_default="desktop",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("captures", "device")
