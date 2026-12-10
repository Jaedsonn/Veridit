"""Origem da mídia das provas automáticas e interativas.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

from storage_service.domain import CaptureSource
from veriditi_common.db_types import str_enum

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "evidences",
        sa.Column(
            "capture_source",
            str_enum(CaptureSource, "capture_source"),
            nullable=False,
            server_default=CaptureSource.AUTOMATIC.value,
        ),
    )


def downgrade() -> None:
    op.drop_column("evidences", "capture_source")
