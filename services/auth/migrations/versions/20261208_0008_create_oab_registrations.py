"""create oab_registrations and oab_situation_periods ([S2-64], docs/banco-de-dados.md §3)

Expand: cria as tabelas e copia a OAB que hoje mora em `users`. As colunas `users.oab_*` ficam
até o código passar a ler de `oab_registrations` (contract em migration própria).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

from veriditi_common.migrations import grant_table_privileges, revoke_table_privileges

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Sem DELETE: inscrição encerrada vira histórico; o período só ganha `valid_to` (UPDATE)
PRIVILEGES = ["SELECT", "INSERT", "UPDATE"]
UFS = (
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
    "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
)  # fmt: skip
# O MySQL não tem índice único parcial: a coluna gerada vale NULL fora da regra e NULL não colide
ACTIVE_OF_USER = "CASE WHEN situation = 'active' AND status <> 'rejected' THEN user_id END"
PRINCIPAL_OF_USER = (
    "CASE WHEN oab_kind = 'principal' AND situation = 'active' AND status <> 'rejected' "
    "THEN user_id END"
)
OPEN_OF_REGISTRATION = "CASE WHEN valid_to IS NULL THEN oab_registration_id END"


def upgrade() -> None:
    op.create_table(
        "oab_registrations",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        sa.Column("oab_uf", mysql.ENUM(*UFS), nullable=False),
        sa.Column(
            "oab_number", mysql.VARCHAR(6, charset="ascii", collation="ascii_bin"), nullable=False
        ),
        sa.Column(
            "oab_kind",
            mysql.ENUM("principal", "suplementar", "transitoria", "estagiario"),
            nullable=False,
        ),
        sa.Column("inscribed_at", mysql.DATE(), nullable=True),
        sa.Column(
            "situation",
            mysql.ENUM("active", "inactive"),
            server_default="active",
            nullable=False,
        ),
        sa.Column("ended_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column(
            "status",
            mysql.ENUM("pending", "verified", "rejected"),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("verified_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("active_of_user_id", mysql.BIGINT(), sa.Computed(ACTIVE_OF_USER, persisted=True)),
        sa.Column(
            "principal_of_user_id", mysql.BIGINT(), sa.Computed(PRINCIPAL_OF_USER, persisted=True)
        ),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oab_registrations")),
        sa.UniqueConstraint(
            "oab_uf",
            "oab_number",
            "oab_kind",
            name=op.f("uq_oab_registrations_oab_uf_oab_number_oab_kind"),
        ),
        sa.UniqueConstraint(
            "active_of_user_id",
            "oab_uf",
            name=op.f("uq_oab_registrations_active_of_user_id_oab_uf"),
        ),
        sa.UniqueConstraint(
            "principal_of_user_id", name=op.f("uq_oab_registrations_principal_of_user_id")
        ),
        sa.CheckConstraint(
            "(situation = 'active') = (ended_at IS NULL)",
            name=op.f("ck_oab_registrations_ended_matches_situation"),
        ),
        sa.CheckConstraint(
            "status <> 'verified' OR (verified_at IS NOT NULL AND inscribed_at IS NOT NULL)",
            name=op.f("ck_oab_registrations_verified_requires_dates"),
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    # Sem UNIQUE (user_id, ...) a FK precisaria de índice próprio; criado antes dela
    op.create_index(op.f("ix_oab_registrations_user_id"), "oab_registrations", ["user_id"])
    op.create_foreign_key(
        op.f("fk_oab_registrations_user_id_users"),
        "oab_registrations",
        "users",
        ["user_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.create_table(
        "oab_situation_periods",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("oab_registration_id", mysql.BIGINT(), nullable=False),
        sa.Column(
            "situation",
            mysql.ENUM("active", "suspended", "licensed", "cancelled"),
            nullable=False,
        ),
        sa.Column("valid_from", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("valid_to", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column(
            "recorded_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column("source", mysql.ENUM("cna", "manual"), nullable=False),
        sa.Column(
            "open_of_registration_id",
            mysql.BIGINT(),
            sa.Computed(OPEN_OF_REGISTRATION, persisted=True),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_oab_situation_periods")),
        # No máximo um período aberto por inscrição; a sobreposição entre períodos fechados
        # o MySQL não tem como barrar (sem EXCLUDE): o caso de uso trava a inscrição
        sa.UniqueConstraint(
            "open_of_registration_id",
            name=op.f("uq_oab_situation_periods_open_of_registration_id"),
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from",
            name=op.f("ck_oab_situation_periods_valid_range"),
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    # Atende a FK e a consulta "estava ativa em :data?" (prefixo da inscrição, depois valid_from)
    op.create_index(
        op.f("ix_oab_situation_periods_oab_registration_id_valid_from"),
        "oab_situation_periods",
        ["oab_registration_id", "valid_from"],
    )
    op.create_foreign_key(
        op.f("fk_oab_situation_periods_oab_registration_id_oab_registrations"),
        "oab_situation_periods",
        "oab_registrations",
        ["oab_registration_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    # Backfill: a OAB de cada advogado vira uma inscrição pendente (só validada pelo formato, #60)
    # com um período ativo desde o cadastro; `inscribed_at` só vem da checagem no CNA
    op.execute(
        "INSERT INTO oab_registrations (user_id, oab_uf, oab_number, oab_kind, created_at) "
        "SELECT id, oab_uf, oab_number, oab_kind, created_at FROM users "
        "WHERE user_type = 'lawyer' AND oab_number IS NOT NULL"
    )
    op.execute(
        "INSERT INTO oab_situation_periods "
        "(oab_registration_id, situation, valid_from, recorded_at, source) "
        "SELECT id, 'active', created_at, created_at, 'manual' FROM oab_registrations"
    )

    runtime_user = context.config.attributes["runtime_db_user"]
    for table in ("oab_registrations", "oab_situation_periods"):
        grant_table_privileges(op.get_bind(), table=table, privileges=PRIVILEGES, user=runtime_user)


def downgrade() -> None:
    runtime_user = context.config.attributes["runtime_db_user"]
    for table in ("oab_situation_periods", "oab_registrations"):
        revoke_table_privileges(
            op.get_bind(), table=table, privileges=PRIVILEGES, user=runtime_user
        )
    # users.oab_* continua com a cópia original (esta migration só expande)
    op.drop_table("oab_situation_periods")
    op.drop_table("oab_registrations")
