"""Modelos ORM do `payment` (docs/banco-de-dados.md §5.7–§5.9 e o delta por tenant da §5.15)"""

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Connection,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
    func,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Mapper, mapped_column

from payment_service.domain import LedgerReason, OrderStatus
from veriditi_common.db import make_metadata
from veriditi_common.db_types import (
    BigIntPK,
    UTCDateTime,
    UtcNow,
    UUIDStr,
    ascii_string,
    str_enum,
    utcnow,
)
from veriditi_common.outbox import outbox_table

ORDER_IDEMPOTENCY_UNIQUE: Final = "uq_orders_tenant_id_idempotency_key"
LEDGER_REFERENCE_UNIQUE: Final = "uq_credit_ledger_tenant_id_reason_reference_id"


class Base(DeclarativeBase):
    """MetaData próprio do payment com a naming_convention do contrato"""

    metadata = make_metadata()


class CreditPackageRecord(Base):
    """Catálogo da D2; o seed vem da migration e o runtime só lê"""

    __tablename__ = "credit_packages"
    __table_args__ = (
        CheckConstraint("credits > 0", name="credits_positive"),
        CheckConstraint("unit_price_cents > 0", name="unit_price_positive"),
        CheckConstraint("price_cents = credits * unit_price_cents", name="price_matches_unit"),
    )

    id: Mapped[int] = mapped_column(Integer(), primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(ascii_string(20), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    credits: Mapped[int] = mapped_column(Integer())
    unit_price_cents: Mapped[int] = mapped_column(Integer())
    price_cents: Mapped[int] = mapped_column(Integer())
    currency: Mapped[str] = mapped_column(ascii_string(3, fixed=True), server_default="BRL")
    benefits: Mapped[str] = mapped_column(String(500))
    highlight: Mapped[bool] = mapped_column(Boolean(), server_default="0")
    active: Mapped[bool] = mapped_column(Boolean(), server_default="1")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), server_default=UtcNow())


class OrderRecord(Base):
    """Pedido com o snapshot do pacote e do faturamento; o CPF só mascarado.

    Particionada por HASH(tenant_id) (#101, migration 0005): PK e toda UNIQUE começam pelo tenant,
    e não há FK de nem para a tabela (`package_id` é referência lógica ao catálogo)
    """

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name=ORDER_IDEMPOTENCY_UNIQUE),
        UniqueConstraint(
            "tenant_id", "provider_payment_id", name="uq_orders_tenant_id_provider_payment_id"
        ),
        Index(None, "tenant_id", "created_at"),
        # id é UUID: o UNIQUE só de id seria 1503; a busca por id sem tenant usa este índice comum
        Index(None, "id"),
        # Webhook do PIX sem tenant: a UNIQUE acima começa por tenant_id e não serve a essa busca
        Index(None, "provider_payment_id"),
        CheckConstraint("credits > 0", name="credits_positive"),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
        CheckConstraint("status <> 'paid' OR paid_at IS NOT NULL", name="paid_requires_paid_at"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=False)
    id: Mapped[uuid.UUID] = mapped_column(UUIDStr(), primary_key=True)
    # Quem comprou (o tenant é o dono do pedido e dos créditos)
    user_id: Mapped[int] = mapped_column(BigInteger())
    package_id: Mapped[int] = mapped_column(Integer())
    credits: Mapped[int] = mapped_column(Integer())
    amount_cents: Mapped[int] = mapped_column(Integer())
    status: Mapped[OrderStatus] = mapped_column(
        str_enum(OrderStatus, "status"), server_default=OrderStatus.PENDING.value
    )
    provider: Mapped[str] = mapped_column(ascii_string(30))
    provider_payment_id: Mapped[str | None] = mapped_column(ascii_string(80))
    pix_copy_paste: Mapped[str | None] = mapped_column(Text())
    payment_method: Mapped[str] = mapped_column(ascii_string(20), server_default="pix")
    checkout_url: Mapped[str | None] = mapped_column(String(500))
    idempotency_key: Mapped[str] = mapped_column(ascii_string(80))
    billing_name: Mapped[str] = mapped_column(String(120))
    billing_email: Mapped[str] = mapped_column(String(255))
    billing_phone: Mapped[str] = mapped_column(ascii_string(11))
    billing_cpf_masked: Mapped[str] = mapped_column(ascii_string(14, fixed=True))
    billing_cep: Mapped[str] = mapped_column(ascii_string(8, fixed=True))
    billing_street: Mapped[str] = mapped_column(String(120))
    billing_number: Mapped[str] = mapped_column(String(10))
    billing_complement: Mapped[str | None] = mapped_column(String(60))
    billing_district: Mapped[str] = mapped_column(String(60))
    billing_city: Mapped[str] = mapped_column(String(60))
    billing_state: Mapped[str] = mapped_column(ascii_string(2, fixed=True))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow()
    )


class CreditWalletRecord(Base):
    """Saldo atual do tenant (1 linha, não particionada); é o cache do SUM(delta) do ledger"""

    __tablename__ = "credit_wallets"
    __table_args__ = (CheckConstraint("balance >= 0", name="balance_not_negative"),)

    tenant_id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=False)
    balance: Mapped[int] = mapped_column(Integer(), server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow()
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow()
    )


class CreditLedgerRecord(Base):
    """Append-only: toda mudança de saldo é uma linha nova (o payment_svc não tem UPDATE).

    Particionada por HASH(tenant_id) (#101): PK `(tenant_id, id)` atende o extrato paginado, e não
    há FK para `credit_wallets` (integridade no código e no teste de reconciliação, #107)
    """

    __tablename__ = "credit_ledger"
    __table_args__ = (
        UniqueConstraint("tenant_id", "reason", "reference_id", name=LEDGER_REFERENCE_UNIQUE),
        # O InnoDB exige o AUTO_INCREMENT como 1ª coluna de algum índice (erro 1075)
        Index(None, "id"),
        CheckConstraint("delta <> 0", name="delta_not_zero"),
        CheckConstraint("balance_after >= 0", name="balance_after_not_negative"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=False)
    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    # Quem agiu (membro que gastou, comprador); o saldo é do tenant
    actor_user_id: Mapped[int] = mapped_column(BigInteger())
    delta: Mapped[int] = mapped_column(Integer())
    reason: Mapped[LedgerReason] = mapped_column(str_enum(LedgerReason, "reason"))
    reference_id: Mapped[str] = mapped_column(ascii_string(64))
    balance_after: Mapped[int] = mapped_column(Integer())
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow()
    )


@event.listens_for(CreditLedgerRecord, "before_insert")
def _sqlite_ledger_id(
    _mapper: Mapper[CreditLedgerRecord], connection: Connection, target: CreditLedgerRecord
) -> None:
    """O SQLite dos testes não numera `id` numa PK composta (só o MySQL tem AUTO_INCREMENT assim)"""
    if connection.dialect.name == "sqlite" and target.id is None:
        target.id = connection.scalar(select(func.coalesce(func.max(CreditLedgerRecord.id), 0) + 1))


class WebhookEventRecord(Base):
    """Fila durável dos avisos do provedor: uma linha por pagamento, reaberta a cada aviso novo.

    Sem `tenant_id`: só o id do pagamento no provedor e o estado da fila, nenhum dado de cliente.
    """

    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "provider_payment_id"),
        Index(None, "processed_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(ascii_string(20))
    provider_payment_id: Mapped[str] = mapped_column(ascii_string(64))
    received_at: Mapped[datetime] = mapped_column(UTCDateTime())
    processed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    attempts: Mapped[int] = mapped_column(Integer(), server_default="0")
    last_error: Mapped[str | None] = mapped_column(String(200))


# Outbox de eventos de auditoria e e-mails (ADR-031): o relay do serviço publica no Redis Streams
OUTBOX = outbox_table(Base.metadata, "payment")
