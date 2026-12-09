"""add membership_removed to refresh_tokens.revoke_reason ([S2-45], #104)

Remover um membro (ou sair da organização) revoga as sessões dele no tenant (§5.14). Sem tabela,
coluna ou privilégio novo: os da 0010 bastam para o `SELECT … FOR UPDATE` da invariante do
último admin.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-08
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_REASONS = ("rotated", "logout", "reuse_detected", "password_reset")
NEW_REASONS = (*OLD_REASONS, "membership_removed")


def upgrade() -> None:
    # Valor novo no fim do ENUM: ALTER instantâneo, sem reescrever a tabela
    op.alter_column(
        "refresh_tokens",
        "revoke_reason",
        existing_type=mysql.ENUM(*OLD_REASONS),
        type_=mysql.ENUM(*NEW_REASONS),
        existing_nullable=True,
    )


def downgrade() -> None:
    # Sem o valor no ENUM o ALTER falharia; logout é o motivo antigo mais próximo
    op.execute(
        "UPDATE refresh_tokens SET revoke_reason = 'logout' "
        "WHERE revoke_reason = 'membership_removed'"
    )
    op.alter_column(
        "refresh_tokens",
        "revoke_reason",
        existing_type=mysql.ENUM(*NEW_REASONS),
        type_=mysql.ENUM(*OLD_REASONS),
        existing_nullable=True,
    )
