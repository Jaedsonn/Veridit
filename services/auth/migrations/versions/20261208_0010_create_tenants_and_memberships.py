"""create tenants, person_tenants, organizations and organization_memberships ([S2-44], #103)

Expand (docs/banco-de-dados.md §5.14, ADR-026/027, D-U2):
- supertipo `tenants` com os subtipos `person_tenants` (conta pessoal) e `organizations` (PJ),
  presos ao `kind` por FK composta `(tenant_id, kind) -> tenants (id, kind)`;
- `organization_memberships` só com `admin` e `member` (D-U1); o dono do tenant pessoal é
  `admin` implícito, sem linha de vínculo;
- `refresh_tokens.tenant_id` NULL + índice + FK. O NOT NULL é o contract da #105.

Ids em duas faixas disjuntas (r2): o tenant pessoal tem **sempre** `tenants.id = users.id`
(`ck_person_tenants_tenant_id_is_user_id`), abaixo de `ORG_TENANT_ID_FLOOR` (10^15); as
organizações usam o AUTO_INCREMENT, que esta revisão leva ao piso. Assim o payment preenche
`tenant_id = user_id` para qualquer pedido pessoal sem ler tabela do auth (§12).

Backfill idempotente (`WHERE NOT EXISTS`): cada usuário ganha o tenant pessoal e as sessões
existentes recebem o tenant pessoal.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-08
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

from veriditi_common.migrations import grant_table_privileges, revoke_table_privileges

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# §7: o tenant é dono de pedidos, ledger e provas, então não se apaga; o vínculo, sim
NO_DELETE = ["SELECT", "INSERT", "UPDATE"]
WITH_DELETE = ["SELECT", "INSERT", "UPDATE", "DELETE"]
GRANTS = {
    "tenants": NO_DELETE,
    "person_tenants": NO_DELETE,
    "organizations": NO_DELETE,
    "organization_memberships": WITH_DELETE,
}
KINDS = ("person", "legal_entity")
# Igual ao `models.ORG_TENANT_ID_FLOOR` (a migration não importa models, §11)
ORG_TENANT_ID_FLOOR = 1_000_000_000_000_000
# CNPJ alfanumérico (IN RFB 2.229/2024): 12 alfanuméricos + 2 dígitos; 'c' = sensível a caixa
CNPJ_FORMAT = "REGEXP_LIKE(cnpj, '^[0-9A-Z]{12}[0-9]{2}$', 'c')"
# Backfill idempotente (r2): reexecutar não duplica nem falha. Tenant pessoal com o id do usuário
# (invariante, não acidente); as sessões recebem o tenant pessoal
BACKFILL = (
    "INSERT INTO tenants (id, kind, created_at, updated_at) "
    "SELECT u.id, 'person', u.created_at, u.created_at FROM users u "
    "WHERE NOT EXISTS (SELECT 1 FROM tenants t WHERE t.id = u.id)",
    "INSERT INTO person_tenants (tenant_id, kind, user_id, created_at) "
    "SELECT u.id, 'person', u.id, u.created_at FROM users u "
    "WHERE NOT EXISTS (SELECT 1 FROM person_tenants pt WHERE pt.user_id = u.id)",
    "UPDATE refresh_tokens rt JOIN person_tenants pt ON pt.user_id = rt.user_id "
    "SET rt.tenant_id = pt.tenant_id WHERE rt.tenant_id IS NULL",
)
TABLE_OPTIONS: dict[str, Any] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


def _created_at() -> sa.Column[Any]:
    return sa.Column(
        "created_at",
        mysql.DATETIME(fsp=6),
        server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        nullable=False,
    )


def _updated_at() -> sa.Column[Any]:
    return sa.Column(
        "updated_at",
        mysql.DATETIME(fsp=6),
        server_default=sa.text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
        nullable=False,
    )


def _kind(default: str) -> sa.Column[Any]:
    return sa.Column("kind", mysql.ENUM(*KINDS), server_default=default, nullable=False)


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("kind", mysql.ENUM(*KINDS), nullable=False),
        _created_at(),
        _updated_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenants")),
        # Alvo das FKs compostas: um subtipo não aponta para tenant do outro kind
        sa.UniqueConstraint("id", "kind", name=op.f("uq_tenants_id_kind")),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "person_tenants",
        sa.Column("tenant_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        _kind("person"),
        sa.Column("user_id", mysql.BIGINT(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_person_tenants")),
        sa.UniqueConstraint("user_id", name=op.f("uq_person_tenants_user_id")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "kind"],
            ["tenants.id", "tenants.kind"],
            name=op.f("fk_person_tenants_tenant_id_kind_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_person_tenants_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("kind = 'person'", name=op.f("ck_person_tenants_kind_is_person")),
        # As FKs são RESTRICT: o MySQL aceita CHECK em coluna de FK (recusa só CASCADE/SET NULL)
        sa.CheckConstraint(
            "tenant_id = user_id", name=op.f("ck_person_tenants_tenant_id_is_user_id")
        ),
        sa.CheckConstraint(
            f"tenant_id < {ORG_TENANT_ID_FLOOR}", name=op.f("ck_person_tenants_personal_range")
        ),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "organizations",
        sa.Column("tenant_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        _kind("legal_entity"),
        sa.Column("cnpj", mysql.CHAR(14, charset="ascii", collation="ascii_bin"), nullable=False),
        sa.Column("legal_name", mysql.VARCHAR(150), nullable=False),
        sa.Column("trade_name", mysql.VARCHAR(120), nullable=True),
        sa.Column("created_by_user_id", mysql.BIGINT(), nullable=False),
        _created_at(),
        _updated_at(),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_organizations")),
        sa.UniqueConstraint("cnpj", name=op.f("uq_organizations_cnpj")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "kind"],
            ["tenants.id", "tenants.kind"],
            name=op.f("fk_organizations_tenant_id_kind_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_organizations_created_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "kind = 'legal_entity'", name=op.f("ck_organizations_kind_is_legal_entity")
        ),
        sa.CheckConstraint(CNPJ_FORMAT, name=op.f("ck_organizations_cnpj_format")),
        sa.CheckConstraint(
            f"tenant_id >= {ORG_TENANT_ID_FLOOR}", name=op.f("ck_organizations_org_range")
        ),
        **TABLE_OPTIONS,
    )

    op.create_table(
        "organization_memberships",
        sa.Column("organization_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("user_id", mysql.BIGINT(), autoincrement=False, nullable=False),
        sa.Column("role", mysql.ENUM("admin", "member"), nullable=False),
        sa.Column("added_by_user_id", mysql.BIGINT(), nullable=True),
        _created_at(),
        _updated_at(),
        sa.PrimaryKeyConstraint(
            "organization_id", "user_id", name=op.f("pk_organization_memberships")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.tenant_id"],
            name=op.f("fk_organization_memberships_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_organization_memberships_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["added_by_user_id"],
            ["users.id"],
            name=op.f("fk_organization_memberships_added_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        **TABLE_OPTIONS,
    )
    # "Organizações de que a pessoa participa" e a FK de user_id (a PK começa por organization_id)
    op.create_index(
        op.f("ix_organization_memberships_user_id"), "organization_memberships", ["user_id"]
    )

    op.add_column("refresh_tokens", sa.Column("tenant_id", mysql.BIGINT(), nullable=True))
    # Índice antes da FK: o InnoDB não cria um índice automático só para ela
    op.create_index(
        op.f("ix_refresh_tokens_tenant_id_user_id"), "refresh_tokens", ["tenant_id", "user_id"]
    )
    op.create_foreign_key(
        op.f("fk_refresh_tokens_tenant_id_tenants"),
        "refresh_tokens",
        "tenants",
        ["tenant_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    for statement in BACKFILL:
        op.execute(statement)
    # Organizações a partir do piso. INSERT explícito menor (tenant pessoal) não mexe no
    # contador, e desde o MySQL 8.0 ele persiste após reinício
    op.execute(f"ALTER TABLE tenants AUTO_INCREMENT = {ORG_TENANT_ID_FLOOR}")

    runtime_user = context.config.attributes["runtime_db_user"]
    for table, privileges in GRANTS.items():
        grant_table_privileges(op.get_bind(), table=table, privileges=privileges, user=runtime_user)


def downgrade() -> None:
    runtime_user = context.config.attributes["runtime_db_user"]
    for table, privileges in reversed(GRANTS.items()):
        revoke_table_privileges(
            op.get_bind(), table=table, privileges=privileges, user=runtime_user
        )
    op.drop_constraint(
        op.f("fk_refresh_tokens_tenant_id_tenants"), "refresh_tokens", type_="foreignkey"
    )
    op.drop_index(op.f("ix_refresh_tokens_tenant_id_user_id"), table_name="refresh_tokens")
    op.drop_column("refresh_tokens", "tenant_id")
    # Perde as organizações criadas depois do upgrade (downgrade padrão do §11: teste e dev)
    op.drop_table("organization_memberships")
    op.drop_table("organizations")
    op.drop_table("person_tenants")
    op.drop_table("tenants")
