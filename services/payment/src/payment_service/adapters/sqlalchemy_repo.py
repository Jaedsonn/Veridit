"""Repositórios SQLAlchemy do payment, todos na mesma sessão (UnitOfWork)"""

import uuid
from datetime import datetime
from typing import Any, Final, cast

from sqlalchemy import CursorResult, Row, select, update
from sqlalchemy.dialects import mysql as mysql_dialect
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from payment_service.domain import (
    BillingSnapshot,
    CheckoutSession,
    CreditPackage,
    LedgerEntry,
    LedgerReason,
    Order,
    OrderStatus,
    PaymentMethod,
    PixCharge,
)
from payment_service.models import (
    LEDGER_REFERENCE_UNIQUE,
    ORDER_IDEMPOTENCY_UNIQUE,
    CreditLedgerRecord,
    CreditPackageRecord,
    CreditWalletRecord,
    OrderRecord,
    WebhookEventRecord,
)
from payment_service.ports import (
    DuplicateLedgerEntryError,
    DuplicateOrderError,
    OrderLocator,
    OrderRepository,
    PackageRepository,
    TxOutbox,
    WalletRepository,
    WebhookEvent,
    WebhookEventRepository,
)
from veriditi_common.audit import AuditEvent
from veriditi_common.db_types import utcnow
from veriditi_common.logging import get_logger
from veriditi_common.outbox import OutboxWriter

MYSQL_DUPLICATE_ENTRY: Final = 1062

log = get_logger(__name__)


def _is_duplicate(exc: IntegrityError, constraint: str, sqlite_marker: str) -> bool:
    """Só a UNIQUE esperada é repetição; outra violação é bug e sobe"""
    args: tuple[object, ...] = getattr(exc.orig, "args", ())
    if len(args) >= 2 and args[0] == MYSQL_DUPLICATE_ENTRY:
        return constraint in str(args[1])
    return sqlite_marker in str(exc.orig)


def _package(record: CreditPackageRecord) -> CreditPackage:
    return CreditPackage(
        id=record.id,
        code=record.code,
        name=record.name,
        credits=record.credits,
        unit_price_cents=record.unit_price_cents,
        price_cents=record.price_cents,
        currency=record.currency,
        benefits=record.benefits,
        highlight=record.highlight,
    )


def _order(record: OrderRecord, package_code: str, package_name: str) -> Order:
    return Order(
        id=record.id,
        tenant_id=record.tenant_id,
        user_id=record.user_id,
        package_id=record.package_id,
        package_code=package_code,
        package_name=package_name,
        credits=record.credits,
        amount_cents=record.amount_cents,
        status=record.status,
        provider=record.provider,
        provider_payment_id=record.provider_payment_id,
        pix_copy_paste=record.pix_copy_paste,
        payment_method=PaymentMethod(record.payment_method),
        checkout_url=record.checkout_url,
        idempotency_key=record.idempotency_key,
        billing=BillingSnapshot(
            name=record.billing_name,
            email=record.billing_email,
            phone=record.billing_phone,
            cpf_masked=record.billing_cpf_masked,
            cep=record.billing_cep,
            street=record.billing_street,
            number=record.billing_number,
            complement=record.billing_complement,
            district=record.billing_district,
            city=record.billing_city,
            state=record.billing_state,
        ),
        expires_at=record.expires_at,
        paid_at=record.paid_at,
        created_at=record.created_at,
    )


def _entry(record: CreditLedgerRecord) -> LedgerEntry:
    return LedgerEntry(
        id=record.id,
        tenant_id=record.tenant_id,
        actor_user_id=record.actor_user_id,
        delta=record.delta,
        reason=record.reason,
        reference_id=record.reference_id,
        balance_after=record.balance_after,
        created_at=record.created_at,
    )


class SqlAlchemyPackageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_active(self) -> list[CreditPackage]:
        stmt = (
            select(CreditPackageRecord)
            .where(CreditPackageRecord.active.is_(True))
            .order_by(CreditPackageRecord.price_cents, CreditPackageRecord.id)
        )
        return [_package(r) for r in (await self._session.scalars(stmt)).all()]

    async def get_active_by_code(self, code: str) -> CreditPackage | None:
        stmt = select(CreditPackageRecord).where(
            CreditPackageRecord.code == code, CreditPackageRecord.active.is_(True)
        )
        record = (await self._session.scalars(stmt)).one_or_none()
        return _package(record) if record else None


class SqlAlchemyOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _select(self) -> Any:
        return select(OrderRecord, CreditPackageRecord.code, CreditPackageRecord.name).join(
            CreditPackageRecord, CreditPackageRecord.id == OrderRecord.package_id
        )

    @staticmethod
    def _from_row(row: Row[OrderRecord, str, str] | None) -> Order | None:
        if row is None:
            return None
        record, code, name = row
        return _order(record, code, name)

    async def add(
        self,
        *,
        order_id: uuid.UUID,
        tenant_id: int,
        user_id: int,
        package: CreditPackage,
        provider: str,
        idempotency_key: str,
        billing: BillingSnapshot,
        expires_at: datetime,
        payment_method: PaymentMethod = PaymentMethod.PIX,
    ) -> Order:
        record = OrderRecord(
            id=order_id,
            tenant_id=tenant_id,
            user_id=user_id,
            package_id=package.id,
            credits=package.credits,
            amount_cents=package.price_cents,
            status=OrderStatus.PENDING,
            provider=provider,
            payment_method=payment_method.value,
            idempotency_key=idempotency_key,
            billing_name=billing.name,
            billing_email=billing.email,
            billing_phone=billing.phone,
            billing_cpf_masked=billing.cpf_masked,
            billing_cep=billing.cep,
            billing_street=billing.street,
            billing_number=billing.number,
            billing_complement=billing.complement,
            billing_district=billing.district,
            billing_city=billing.city,
            billing_state=billing.state,
            expires_at=expires_at,
        )
        self._session.add(record)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            if _is_duplicate(
                exc,
                ORDER_IDEMPOTENCY_UNIQUE,
                "UNIQUE constraint failed: orders.tenant_id, orders.idempotency_key",
            ):
                raise DuplicateOrderError from exc
            raise
        return _order(record, package.code, package.name)

    async def get(self, tenant_id: int, order_id: uuid.UUID) -> Order | None:
        stmt = self._select().where(OrderRecord.tenant_id == tenant_id, OrderRecord.id == order_id)
        return self._from_row((await self._session.execute(stmt)).one_or_none())

    async def get_by_idempotency_key(self, tenant_id: int, key: str) -> Order | None:
        stmt = self._select().where(
            OrderRecord.tenant_id == tenant_id, OrderRecord.idempotency_key == key
        )
        return self._from_row((await self._session.execute(stmt)).one_or_none())

    async def locate_by_provider_payment_id(self, provider_payment_id: str) -> OrderLocator | None:
        # Sem tenant: varre as 8 partições, sem diferença relevante no volume previsto (spike #101).
        # A UNIQUE é só por (tenant_id, provider_payment_id): duas linhas é ambíguo, nunca se chuta
        rows = (
            await self._session.execute(
                select(OrderRecord.tenant_id, OrderRecord.id)
                .where(OrderRecord.provider_payment_id == provider_payment_id)
                .limit(2)
            )
        ).all()
        if len(rows) > 1:
            log.error("provider_payment_id_ambiguous", matches=len(rows))
            return None
        return OrderLocator(tenant_id=rows[0][0], order_id=rows[0][1]) if rows else None

    async def attach_charge(self, tenant_id: int, order_id: uuid.UUID, charge: PixCharge) -> None:
        await self._session.execute(
            update(OrderRecord)
            .where(OrderRecord.tenant_id == tenant_id, OrderRecord.id == order_id)
            .values(
                provider_payment_id=charge.provider_payment_id,
                pix_copy_paste=charge.copy_paste,
                updated_at=utcnow(),
            )
        )

    async def attach_checkout(
        self, tenant_id: int, order_id: uuid.UUID, session: CheckoutSession
    ) -> None:
        await self._session.execute(
            update(OrderRecord)
            .where(OrderRecord.tenant_id == tenant_id, OrderRecord.id == order_id)
            .values(checkout_url=session.checkout_url, updated_at=utcnow())
        )

    async def set_provider_payment_id(
        self, tenant_id: int, order_id: uuid.UUID, provider_payment_id: str
    ) -> bool:
        result = cast(
            CursorResult[Any],
            await self._session.execute(
                update(OrderRecord)
                .where(
                    OrderRecord.tenant_id == tenant_id,
                    OrderRecord.id == order_id,
                    OrderRecord.provider_payment_id.is_(None),
                )
                .values(provider_payment_id=provider_payment_id, updated_at=utcnow())
            ),
        )
        return result.rowcount == 1

    async def transition(
        self,
        tenant_id: int,
        order_id: uuid.UUID,
        *,
        from_status: OrderStatus,
        to_status: OrderStatus,
        paid_at: datetime | None = None,
    ) -> bool:
        values: dict[str, Any] = {"status": to_status, "updated_at": utcnow()}
        if paid_at is not None:
            values["paid_at"] = paid_at
        result = cast(
            CursorResult[Any],
            await self._session.execute(
                update(OrderRecord)
                .where(
                    OrderRecord.tenant_id == tenant_id,
                    OrderRecord.id == order_id,
                    OrderRecord.status == from_status,
                )
                .values(**values)
            ),
        )
        return result.rowcount == 1


class SqlAlchemyWalletRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def ensure(self, tenant_id: int) -> None:
        """Transação própria: a carteira existe antes da confirmação travar o pedido"""
        exists = await self._session.scalar(
            select(CreditWalletRecord.tenant_id).where(CreditWalletRecord.tenant_id == tenant_id)
        )
        if exists is not None:
            return
        self._session.add(CreditWalletRecord(tenant_id=tenant_id, balance=0))
        try:
            await self._session.commit()
        except IntegrityError:
            # Outra confirmação criou a mesma carteira ao mesmo tempo
            await self._session.rollback()

    async def balance(self, tenant_id: int) -> int:
        value = await self._session.scalar(
            select(CreditWalletRecord.balance).where(CreditWalletRecord.tenant_id == tenant_id)
        )
        return int(value or 0)

    async def credit(
        self,
        tenant_id: int,
        amount: int,
        *,
        actor_user_id: int,
        reason: LedgerReason,
        reference_id: str,
    ) -> LedgerEntry:
        # UPDATE relativo: o InnoDB trava a linha até o commit, sem ler e regravar o saldo
        result = cast(
            CursorResult[Any],
            await self._session.execute(
                update(CreditWalletRecord)
                .where(CreditWalletRecord.tenant_id == tenant_id)
                .values(balance=CreditWalletRecord.balance + amount, updated_at=utcnow())
            ),
        )
        if result.rowcount != 1:
            raise RuntimeError("Carteira inexistente: chame ensure antes de creditar")
        return await self._append(
            tenant_id, actor_user_id, amount, reason=reason, reference_id=reference_id
        )

    async def _append(
        self,
        tenant_id: int,
        actor_user_id: int,
        delta: int,
        *,
        reason: LedgerReason,
        reference_id: str,
    ) -> LedgerEntry:
        """Grava o movimento com o saldo já atualizado pela mesma transação"""
        balance = await self._session.scalar(
            select(CreditWalletRecord.balance).where(CreditWalletRecord.tenant_id == tenant_id)
        )
        record = CreditLedgerRecord(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            delta=delta,
            reason=reason,
            reference_id=reference_id,
            balance_after=int(balance or 0),
        )
        self._session.add(record)
        try:
            await self._session.flush()
        except IntegrityError as exc:
            await self._session.rollback()
            if _is_duplicate(
                exc,
                LEDGER_REFERENCE_UNIQUE,
                "UNIQUE constraint failed: credit_ledger.tenant_id, credit_ledger.reason",
            ):
                raise DuplicateLedgerEntryError from exc
            raise
        return _entry(record)

    async def debit(
        self,
        tenant_id: int,
        amount: int,
        *,
        actor_user_id: int,
        reason: LedgerReason,
        reference_id: str,
    ) -> LedgerEntry | None:
        # UPDATE condicional: o InnoDB trava a linha da carteira do tenant e só subtrai se o saldo
        # basta, então débitos simultâneos (de membros diferentes) nunca deixam o saldo negativo,
        # sem SELECT ... FOR UPDATE
        result = cast(
            CursorResult[Any],
            await self._session.execute(
                update(CreditWalletRecord)
                .where(
                    CreditWalletRecord.tenant_id == tenant_id, CreditWalletRecord.balance >= amount
                )
                .values(balance=CreditWalletRecord.balance - amount, updated_at=utcnow())
            ),
        )
        if result.rowcount != 1:
            return None
        return await self._append(
            tenant_id, actor_user_id, -amount, reason=reason, reference_id=reference_id
        )

    async def find_entry(
        self, tenant_id: int, reason: LedgerReason, reference_id: str
    ) -> LedgerEntry | None:
        record = await self._session.scalar(
            select(CreditLedgerRecord).where(
                CreditLedgerRecord.tenant_id == tenant_id,
                CreditLedgerRecord.reason == reason,
                CreditLedgerRecord.reference_id == reference_id,
            )
        )
        return _entry(record) if record is not None else None

    async def statement(
        self, tenant_id: int, *, limit: int, before_id: int | None = None
    ) -> list[LedgerEntry]:
        stmt = select(CreditLedgerRecord).where(CreditLedgerRecord.tenant_id == tenant_id)
        if before_id is not None:
            stmt = stmt.where(CreditLedgerRecord.id < before_id)
        stmt = stmt.order_by(CreditLedgerRecord.id.desc()).limit(limit)
        return [_entry(r) for r in (await self._session.scalars(stmt)).all()]


class SqlAlchemyWebhookEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record(self, provider: str, provider_payment_id: str, *, now: datetime) -> int:
        values = {
            "provider": provider,
            "provider_payment_id": provider_payment_id,
            "received_at": now,
        }
        # Reabre a linha: um aviso novo do mesmo pagamento (mudou de status) precisa ser processado
        if self._session.get_bind().dialect.name == "mysql":
            stmt: Any = mysql_dialect.insert(WebhookEventRecord).values(**values)
            stmt = stmt.on_duplicate_key_update(
                processed_at=None, received_at=stmt.inserted.received_at, attempts=0
            )
        else:
            stmt = sqlite_dialect.insert(WebhookEventRecord).values(**values)
            stmt = stmt.on_conflict_do_update(
                index_elements=["provider", "provider_payment_id"],
                set_={"processed_at": None, "received_at": now, "attempts": 0},
            )
        await self._session.execute(stmt)
        event_id = await self._session.scalar(
            select(WebhookEventRecord.id).where(
                WebhookEventRecord.provider == provider,
                WebhookEventRecord.provider_payment_id == provider_payment_id,
            )
        )
        await self._session.commit()
        if event_id is None:
            raise RuntimeError("aviso gravado mas não encontrado")
        return int(event_id)

    async def claim(self, event_id: int) -> WebhookEvent | None:
        record = await self._session.scalar(
            select(WebhookEventRecord)
            .where(WebhookEventRecord.id == event_id, WebhookEventRecord.processed_at.is_(None))
            .with_for_update(skip_locked=True)
        )
        if record is None:
            await self._session.rollback()
            return None
        return WebhookEvent(
            id=record.id,
            provider=record.provider,
            provider_payment_id=record.provider_payment_id,
            received_at=record.received_at,
            attempts=record.attempts,
        )

    async def pending_ids(
        self, *, received_before: datetime, limit: int, max_attempts: int
    ) -> list[int]:
        stmt = (
            select(WebhookEventRecord.id)
            .where(
                WebhookEventRecord.processed_at.is_(None),
                WebhookEventRecord.received_at < received_before,
                WebhookEventRecord.attempts < max_attempts,
            )
            .order_by(WebhookEventRecord.id)
            .limit(limit)
        )
        return [int(i) for i in (await self._session.scalars(stmt)).all()]

    async def mark_processed(self, event: WebhookEvent, *, now: datetime) -> None:
        await self._session.execute(
            update(WebhookEventRecord)
            .where(
                WebhookEventRecord.id == event.id,
                # Outro aviso chegou durante o processamento: a linha continua pendente
                WebhookEventRecord.received_at == event.received_at,
            )
            .values(processed_at=now, last_error=None)
        )
        await self._session.commit()

    async def mark_failed(self, event_id: int, error: str) -> int:
        await self._session.execute(
            update(WebhookEventRecord)
            .where(WebhookEventRecord.id == event_id)
            .values(attempts=WebhookEventRecord.attempts + 1, last_error=error[:200])
        )
        attempts = await self._session.scalar(
            select(WebhookEventRecord.attempts).where(WebhookEventRecord.id == event_id)
        )
        await self._session.commit()
        return int(attempts or 0)


class SqlAlchemyTxOutbox:
    def __init__(self, session: AsyncSession, writer: OutboxWriter) -> None:
        self._session = session
        self._writer = writer

    async def add_audit(self, event: AuditEvent) -> None:
        await self._writer.add_audit(self._session, event)


class SqlAlchemyUnitOfWork:
    def __init__(self, session: AsyncSession, outbox_writer: OutboxWriter | None = None) -> None:
        self._session = session
        self.outbox: TxOutbox | None = (
            SqlAlchemyTxOutbox(session, outbox_writer) if outbox_writer is not None else None
        )
        self.packages: PackageRepository = SqlAlchemyPackageRepository(session)
        self.orders: OrderRepository = SqlAlchemyOrderRepository(session)
        self.wallets: WalletRepository = SqlAlchemyWalletRepository(session)
        self.webhooks: WebhookEventRepository = SqlAlchemyWebhookEventRepository(session)

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()
