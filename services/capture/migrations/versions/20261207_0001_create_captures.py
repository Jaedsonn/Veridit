"""create captures (#29)

Revision ID: 0001
Revises:
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

from veriditi_common.migrations import grant_table_privileges, revoke_table_privileges

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Sem DELETE: a captura muda de status e fica como histórico do débito e do estorno
PRIVILEGES = ["SELECT", "INSERT", "UPDATE"]


def _ascii(length: int, *, fixed: bool = False) -> sa.types.TypeEngine[str]:
    if fixed:
        return mysql.CHAR(length, charset="ascii", collation="ascii_bin")
    return mysql.VARCHAR(length, charset="ascii", collation="ascii_bin")


def upgrade() -> None:
    op.create_table(
        "captures",
        sa.Column("id", _ascii(36, fixed=True), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("type", mysql.ENUM("screenshot", "video"), nullable=False),
        sa.Column("title", mysql.VARCHAR(120), nullable=False),
        sa.Column("url", mysql.VARCHAR(2048), nullable=False),
        sa.Column("notes", mysql.VARCHAR(500), nullable=True),
        sa.Column(
            "status",
            mysql.ENUM("queued", "processing", "storing", "completed", "failed"),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("credits_charged", mysql.INTEGER(), nullable=False),
        sa.Column("evidence_id", _ascii(36, fixed=True), nullable=True),
        sa.Column("manifest_sha256", _ascii(64, fixed=True), nullable=True),
        sa.Column("error_code", _ascii(40), nullable=True),
        sa.Column("attempts", mysql.TINYINT(), server_default="0", nullable=False),
        sa.Column("idempotency_key", _ascii(80), nullable=False),
        sa.Column("requested_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("started_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("finished_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_captures")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_captures_user_id_idempotency_key")
        ),
        sa.CheckConstraint("credits_charged > 0", name=op.f("ck_captures_credits_positive")),
        sa.CheckConstraint(
            "status <> 'completed' OR evidence_id IS NOT NULL",
            name=op.f("ck_captures_completed_has_evidence"),
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index(
        op.f("ix_captures_user_id_requested_at_id"),
        "captures",
        ["user_id", "requested_at", "id"],
    )
    grant_table_privileges(
        op.get_bind(),
        table="captures",
        privileges=PRIVILEGES,
        user=context.config.attributes["runtime_db_user"],
    )


def downgrade() -> None:
    revoke_table_privileges(
        op.get_bind(),
        table="captures",
        privileges=PRIVILEGES,
        user=context.config.attributes["runtime_db_user"],
    )
    op.drop_table("captures")
