"""orders.payment_method e orders.checkout_url para o Checkout Pro do Mercado Pago (#115)

`payment_method` diz como a pessoa paga (`pix` na plataforma, o padrão, ou `mercadopago` pelo
Checkout Pro) e entra na comparação da chave de idempotência. `checkout_url` guarda para onde
redirecionar; fica nula nos pedidos PIX. Os pedidos existentes ficam `pix` pelo DEFAULT.

Aditiva: `ADD COLUMN` com DEFAULT constante é instantâneo no MySQL 8 (`ALGORITHM=INSTANT`), sem
copiar a tabela particionada. Sem GRANT novo: o de tabela já cobre as colunas.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column(
            "payment_method",
            mysql.VARCHAR(20, charset="ascii", collation="ascii_bin"),
            server_default="pix",
            nullable=False,
        ),
    )
    op.add_column("orders", sa.Column("checkout_url", mysql.VARCHAR(500), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "checkout_url")
    op.drop_column("orders", "payment_method")
