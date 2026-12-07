"""create evidences e evidence_files (provas imutáveis)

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

# Prova nunca muda nem sai do banco (§7)
PRIVILEGES = ["SELECT", "INSERT"]
TABLES = ["evidences", "evidence_files"]


def _ascii(length: int, *, fixed: bool = False) -> sa.types.TypeEngine[str]:
    if fixed:
        return mysql.CHAR(length, charset="ascii", collation="ascii_bin")
    return mysql.VARCHAR(length, charset="ascii", collation="ascii_bin")


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at",
        mysql.DATETIME(fsp=6),
        server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "evidences",
        sa.Column("id", _ascii(36, fixed=True), nullable=False),
        sa.Column("capture_id", _ascii(36, fixed=True), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("manifest_sha256", _ascii(64, fixed=True), nullable=False),
        sa.Column("retention_until", mysql.DATETIME(fsp=6), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evidences")),
        sa.UniqueConstraint("capture_id", name=op.f("uq_evidences_capture_id")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_table(
        "evidence_files",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("evidence_id", _ascii(36, fixed=True), nullable=False),
        sa.Column("kind", mysql.ENUM("screenshot", "video", "html", "manifest"), nullable=False),
        sa.Column("object_key", _ascii(255), nullable=False),
        sa.Column("version_id", _ascii(128), nullable=False),
        sa.Column("sha256", _ascii(64, fixed=True), nullable=False),
        sa.Column("size_bytes", mysql.BIGINT(), nullable=False),
        sa.Column("content_type", _ascii(100), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evidence_files")),
        sa.UniqueConstraint("evidence_id", "kind", name=op.f("uq_evidence_files_evidence_id_kind")),
        sa.UniqueConstraint("object_key", name=op.f("uq_evidence_files_object_key")),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_evidence_files_size_positive")),
        sa.ForeignKeyConstraint(
            ["evidence_id"],
            ["evidences.id"],
            name=op.f("fk_evidence_files_evidence_id_evidences"),
            ondelete="RESTRICT",
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    # Verificação pública por hash de arquivo ou de prova (#28); o manifest também é linha aqui
    op.create_index(op.f("ix_evidence_files_sha256"), "evidence_files", ["sha256"])
    bind = op.get_bind()
    user = context.config.attributes["runtime_db_user"]
    for table in TABLES:
        grant_table_privileges(bind, table=table, privileges=PRIVILEGES, user=user)


def downgrade() -> None:
    bind = op.get_bind()
    user = context.config.attributes["runtime_db_user"]
    for table in reversed(TABLES):
        revoke_table_privileges(bind, table=table, privileges=PRIVILEGES, user=user)
    op.drop_table("evidence_files")
    op.drop_table("evidences")
