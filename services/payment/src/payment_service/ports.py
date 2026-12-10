"""Portas do pagamento: os casos de uso só conhecem estas interfaces (DIP)"""

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from payment_service.domain import (
    BillingSnapshot,
    CheckoutRequest,
    CheckoutSession,
    CreditPackage,
    LedgerEntry,
    LedgerReason,
    Order,
    OrderStatus,
    PaymentMethod,
    PixCharge,
    PixChargeRequest,
    ProviderPayment,
    WebhookNotice,
)
from veriditi_common.audit import AuditEvent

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
        payment_method: PaymentMethod = PaymentMethod.PIX,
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

    async def attach_checkout(
        self, tenant_id: int, order_id: uuid.UUID, session: CheckoutSession
    ) -> None: ...

    async def set_provider_payment_id(
        self, tenant_id: int, order_id: uuid.UUID, provider_payment_id: str
    ) -> bool:
        """Grava o id do pagamento num pedido que ainda não tinha (Checkout Pro: ele só existe
        depois que a pessoa paga); False se já havia um"""
        ...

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


@dataclass(frozen=True, slots=True)
class WebhookEvent:
    id: int
    provider: str
    provider_payment_id: str
    received_at: datetime
    attempts: int


class WebhookEventRepository(Protocol):
    """Fila durável dos avisos do provedor; a linha não tem dado de cliente (sem tenant)"""

    async def record(self, provider: str, provider_payment_id: str, *, now: datetime) -> int:
        """Grava o aviso e devolve o id da linha; um aviso novo do mesmo pagamento reabre a linha"""
        ...

    async def claim(self, event_id: int) -> WebhookEvent | None:
        """Trava a linha pendente (SKIP LOCKED); None se já processada ou travada por outro"""
        ...

    async def pending_ids(
        self, *, received_before: datetime, limit: int, max_attempts: int
    ) -> list[int]:
        """Avisos por processar, do mais antigo; os que esgotaram as tentativas ficam de fora"""
        ...

    async def mark_processed(self, event: WebhookEvent, *, now: datetime) -> None:
        """Só fecha se nenhum aviso novo reabriu a linha desde o `claim` (compara received_at)"""
        ...

    async def mark_failed(self, event_id: int, error: str) -> int:
        """Conta a tentativa e guarda o erro; devolve o total de tentativas"""
        ...


class TxOutbox(Protocol):
    """Outbox na MESMA transação da sessão (D3, ADR-031): o evento de dinheiro só existe se o
    movimento existir, e some junto se a transação desfizer"""

    async def add_audit(self, event: AuditEvent) -> None: ...


class UnitOfWork(Protocol):
    """Pedidos, carteira e catálogo na mesma sessão: a confirmação é uma transação só"""

    # None com `EVENTS_TRANSPORT=http` (ou nos testes): os eventos saem depois do commit
    outbox: TxOutbox | None
    packages: PackageRepository
    orders: OrderRepository
    wallets: WalletRepository
    webhooks: WebhookEventRepository

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class PaymentProvider(Protocol):
    """Provedor de PIX (ADR-013); o sandbox e o real são trocados só na composição"""

    name: str

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        """Levanta ProviderError quando o provedor falha"""
        ...

    async def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        """Página de pagamento do provedor (Checkout Pro); ProviderError quando ele falha"""
        ...

    def verify_webhook(
        self, headers: Mapping[str, str], query: Mapping[str, str]
    ) -> WebhookNotice | None:
        """None quando a assinatura não confere (o sandbox não recebe webhook: sempre None)"""
        ...

    async def fetch_payment(self, provider_payment_id: str) -> ProviderPayment:
        """Estado atual do pagamento no provedor; ProviderError se ele não responde"""
        ...


class QrRenderer(Protocol):
    def svg(self, payload: str) -> str: ...


class DuplicateOrderError(Exception):
    """Mesma chave de idempotência, no mesmo tenant, gravada por uma requisição concorrente"""


class DuplicateLedgerEntryError(Exception):
    """Movimento repetido (UNIQUE tenant_id + reason + reference_id): o crédito já foi lançado"""
