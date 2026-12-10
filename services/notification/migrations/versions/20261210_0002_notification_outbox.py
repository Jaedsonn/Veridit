"""create notification_outbox: eventos gravados no banco antes de sair (#37, ADR-031)

Cada evento vira uma linha aqui e o relay do serviço o publica no Redis Streams; a linha
publicada é apagada depois de 7 dias. O `notification_svc` tem `SELECT, INSERT, UPDATE, DELETE`
só nesta tabela (o relay marca `published_at` e a limpeza apaga). Aditiva: nenhuma tabela
existente muda.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import context, op

from veriditi_common.migrations import create_outbox_table, drop_outbox_table

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    user = context.config.attributes["runtime_db_user"]
    create_outbox_table(op.get_bind(), "notification", user=user)


def downgrade() -> None:
    user = context.config.attributes["runtime_db_user"]
    drop_outbox_table(op.get_bind(), "notification", user=user)
