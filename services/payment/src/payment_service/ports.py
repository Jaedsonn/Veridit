"""Portas do pagamento: os casos de uso só conhecem estas interfaces (DIP)"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from payment_service.domain import (
    BillingSnapshot,
    CreditPackage,
    LedgerEntry,
    LedgerReason,
    Order,
    OrderStatus,
    PixCharge,
    PixChargeRequest,
)

Clock = Callable[[], datetime]


def system_clock() -> datetime:
    return datetime.now(UTC)


class PackageRepository(Protocol):
    async def list_active(self) -> list[CreditPackage]:
        """Ordenados por preço"""
        ...

    async def get_active_by_code(self, code: str) -> CreditPackage | None: ...


@dataclass(frozen=True, slots=True)
class OrderLocator:
    """Onde está um pedido: o que o webhook precisa para entrar no tenant certo"""

    tenant_id: int
    order_id: uuid.UUID


class OrderRepository(Protocol):
    """Toda consulta leva o tenant (RNF09), sem default, para a partição ser podada pela chave.

    A única exceção é `locate_by_provider_payment_id`: o webhook do PIX não traz o tenant.
    """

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
    ) -> Order:
        """Levanta DuplicateOrderError se (tenant_id, idempotency_key) já existir"""
        ...

    async def get(self, tenant_id: int, order_id: uuid.UUID) -> Order | None: ...

    async def get_by_idempotency_key(self, tenant_id: int, key: str) -> Order | None: ...

    async def locate_by_provider_payment_id(self, provider_payment_id: str) -> OrderLocator | None:
        """Sem o tenant, o único caminho que lê as 8 partições (spike #101). None se não há
        pedido ou se mais de um tenant tem o mesmo id do provedor (ambíguo: falha fechada)"""
        ...

    async def attach_charge(
        self, tenant_id: int, order_id: uuid.UUID, charge: PixCharge
    ) -> None: ...

    async def transition(
        self,
        tenant_id: int,
        order_id: uuid.UUID,
        *,
        from_status: OrderStatus,
        to_status: OrderStatus,
        paid_at: datetime | None = None,
    ) -> bool:
        """UPDATE condicional; False quando o pedido já não estava em from_status"""
        ...


class WalletRepository(Protocol):
    """A carteira é do tenant; `actor_user_id` só fica no movimento (quem agiu)"""

    async def ensure(self, tenant_id: int) -> None:
        """Cria a carteira zerada se não existir (fora da transação da compra)"""
        ...

    async def balance(self, tenant_id: int) -> int:
        """Zero para quem não tem carteira"""
        ...

    async def credit(
        self,
        tenant_id: int,
        amount: int,
        *,
        actor_user_id: int,
        reason: LedgerReason,
        reference_id: str,
    ) -> LedgerEntry:
        """Soma no saldo e grava o movimento; DuplicateLedgerEntryError se a referência repetir"""
        ...

    async def debit(
        self,
        tenant_id: int,
        amount: int,
        *,
        actor_user_id: int,
        reason: LedgerReason,
        reference_id: str,
    ) -> LedgerEntry | None:
        """Subtrai só se o saldo basta (UPDATE condicional) e grava o movimento.

        None quando o saldo não basta ou a carteira não existe;
        DuplicateLedgerEntryError se a referência repetir.
        """
        ...

    async def find_entry(
        self, tenant_id: int, reason: LedgerReason, reference_id: str
    ) -> LedgerEntry | None:
        """Movimento já lançado com esta referência no tenant (idempotência de débito e estorno)"""
        ...

    async def statement(
        self, tenant_id: int, *, limit: int, before_id: int | None = None
    ) -> list[LedgerEntry]:
        """Do mais recente para o mais antigo; before_id pagina pelo id (cursor)"""
        ...


class UnitOfWork(Protocol):
    """Pedidos, carteira e catálogo na mesma sessão: a confirmação é uma transação só"""

    packages: PackageRepository
    orders: OrderRepository
    wallets: WalletRepository

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class PaymentProvider(Protocol):
    """Provedor de PIX (ADR-013); o sandbox e o real são trocados só na composição"""

    name: str

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        """Levanta ProviderError quando o provedor falha"""
        ...


class QrRenderer(Protocol):
    def svg(self, payload: str) -> str: ...


class DuplicateOrderError(Exception):
    """Mesma chave de idempotência, no mesmo tenant, gravada por uma requisição concorrente"""


class DuplicateLedgerEntryError(Exception):
    """Movimento repetido (UNIQUE tenant_id + reason + reference_id): o crédito já foi lançado"""
