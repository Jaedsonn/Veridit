"""make refresh_tokens.tenant_id NOT NULL ([S2-46], #105)

Contract do expand da 0010 (docs/banco-de-dados.md §12). Desde a #103 todo código que grava um
refresh token grava o tenant; sobram NULL só os emitidos entre a 0010 e aquele deploy. Eles vão
para a conta pessoal (`tenant_id = user_id`), criando antes o tenant pessoal de quem não tem
(cadastro na mesma janela). Sem DELETE nem DROP; os passos são idempotentes.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-08
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HAS_NULL_TOKEN = (
    "EXISTS (SELECT 1 FROM refresh_tokens rt WHERE rt.user_id = u.id AND rt.tenant_id IS NULL)"
)
BACKFILL = (
    "INSERT INTO tenants (id, kind, created_at, updated_at) "  # noqa: S608
    "SELECT u.id, 'person', u.created_at, u.created_at FROM users u "
    f"WHERE {HAS_NULL_TOKEN} AND NOT EXISTS (SELECT 1 FROM tenants t WHERE t.id = u.id)",
    "INSERT INTO person_tenants (tenant_id, kind, user_id, created_at) "  # noqa: S608
    "SELECT u.id, 'person', u.id, u.created_at FROM users u "
    f"WHERE {HAS_NULL_TOKEN} "
    "AND NOT EXISTS (SELECT 1 FROM person_tenants pt WHERE pt.user_id = u.id)",
    "UPDATE refresh_tokens SET tenant_id = user_id WHERE tenant_id IS NULL",
)


def _set_nullable(nullable: bool) -> None:
    # O MySQL recusa o MODIFY de coluna com FK (erro 1832). Desligar a checagem só nesta sessão
    # evita remover e recriar a FK; os valores não mudam, então nenhum órfão pode surgir
    op.execute("SET SESSION foreign_key_checks = 0")
    try:
        op.alter_column(
            "refresh_tokens", "tenant_id", existing_type=mysql.BIGINT(), nullable=nullable
        )
    finally:
        op.execute("SET SESSION foreign_key_checks = 1")


def upgrade() -> None:
    # Com a checagem de FK ligada: cada tenant_id gravado aqui é conferido contra `tenants`
    for statement in BACKFILL:
        op.execute(statement)
    _set_nullable(False)


def downgrade() -> None:
    _set_nullable(True)
