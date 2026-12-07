"""create user_mfa, mfa_recovery_codes e mfa_challenges ([S2-01] #18, §5.7)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

from veriditi_common.migrations import grant_table_privileges, revoke_table_privileges

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Sem DELETE: o MFA não é desligado nesta entrega e os códigos usados ficam como histórico
PRIVILEGES = ["SELECT", "INSERT", "UPDATE"]
TABLES = ["user_mfa", "mfa_recovery_codes", "mfa_challenges"]


def _hash() -> mysql.CHAR:
    return mysql.CHAR(64, charset="ascii", collation="ascii_bin")


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at",
        mysql.DATETIME(fsp=6),
        server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        nullable=False,
    )


def _table_options() -> dict[str, str]:
    return {
        "mysql_engine": "InnoDB",
        "mysql_charset": "utf8mb4",
        "mysql_collate": "utf8mb4_0900_ai_ci",
    }


def upgrade() -> None:
    op.create_table(
        "user_mfa",
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("totp_secret_enc", mysql.VARBINARY(255), nullable=False),
        sa.Column("totp_last_step", mysql.BIGINT(), nullable=True),
        sa.Column("enabled_at", mysql.DATETIME(fsp=6), nullable=True),
        _created_at(),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_mfa")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_mfa_user_id_users"), ondelete="RESTRICT"
        ),
        **_table_options(),
    )
    op.create_table(
        "mfa_recovery_codes",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("code_hash", _hash(), nullable=False),
        sa.Column("used_at", mysql.DATETIME(fsp=6), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mfa_recovery_codes")),
        # Também é o índice da FK (prefixo user_id)
        sa.UniqueConstraint(
            "user_id", "code_hash", name=op.f("uq_mfa_recovery_codes_user_id_code_hash")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_mfa_recovery_codes_user_id_users"),
            ondelete="RESTRICT",
        ),
        **_table_options(),
    )
    op.create_table(
        "mfa_challenges",
        sa.Column("id", mysql.CHAR(36, charset="ascii", collation="ascii_bin"), nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("purpose", mysql.ENUM("setup", "verify"), nullable=False),
        sa.Column("failed_attempts", mysql.TINYINT(), server_default="0", nullable=False),
        sa.Column("expires_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("consumed_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("created_ip", mysql.VARCHAR(45), nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mfa_challenges")),
        sa.CheckConstraint(
            "failed_attempts >= 0", name=op.f("ck_mfa_challenges_failed_attempts_non_negative")
        ),
        **_table_options(),
    )
    op.create_index(op.f("ix_mfa_challenges_user_id"), "mfa_challenges", ["user_id"])
    op.create_foreign_key(
        op.f("fk_mfa_challenges_user_id_users"),
        "mfa_challenges",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    bind = op.get_bind()
    user = context.config.attributes["runtime_db_user"]
    for table in TABLES:
        grant_table_privileges(bind, table=table, privileges=PRIVILEGES, user=user)


def downgrade() -> None:
    bind = op.get_bind()
    user = context.config.attributes["runtime_db_user"]
    for table in reversed(TABLES):
        revoke_table_privileges(bind, table=table, privileges=PRIVILEGES, user=user)
    op.drop_table("mfa_challenges")
    op.drop_table("mfa_recovery_codes")
    op.drop_table("user_mfa")
