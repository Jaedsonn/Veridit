"""create payment_webhook_events: a fila durável dos avisos do provedor (#23)

Cada aviso assinado vira uma linha antes de a resposta sair; o processamento (consulta do pagamento
e confirmação) roda depois e, se falhar, o reconciliador tenta de novo. Uma linha por pagamento
(`UNIQUE(provider, provider_payment_id)`): um aviso novo do mesmo pagamento reabre a linha, e a
idempotência do crédito continua no `ConfirmPayment`.

Sem `tenant_id` e sem partição: a linha só guarda o id do pagamento no provedor e o estado da
fila, nenhum dado de cliente (docs/banco-de-dados.md).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

from veriditi_common.migrations import grant_table_privileges, revoke_table_privileges

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "payment_webhook_events"
# Nunca apaga: a limpeza de linhas antigas é do operador (migrator)
PRIVILEGES = ["SELECT", "INSERT", "UPDATE"]


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column(
            "provider", mysql.VARCHAR(20, charset="ascii", collation="ascii_bin"), nullable=False
        ),
        sa.Column(
            "provider_payment_id",
            mysql.VARCHAR(64, charset="ascii", collation="ascii_bin"),
            nullable=False,
        ),
        sa.Column("received_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("processed_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("attempts", mysql.INTEGER(), server_default="0", nullable=False),
        sa.Column("last_error", mysql.VARCHAR(200), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_webhook_events")),
        sa.UniqueConstraint(
            "provider",
            "provider_payment_id",
            name=op.f("uq_payment_webhook_events_provider_provider_payment_id"),
        ),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index(
        op.f("ix_payment_webhook_events_processed_at_id"), TABLE, ["processed_at", "id"]
    )
    user = context.config.attributes["runtime_db_user"]
    grant_table_privileges(op.get_bind(), table=TABLE, privileges=PRIVILEGES, user=user)


def downgrade() -> None:
    user = context.config.attributes["runtime_db_user"]
    revoke_table_privileges(op.get_bind(), table=TABLE, privileges=PRIVILEGES, user=user)
    op.drop_table(TABLE)
