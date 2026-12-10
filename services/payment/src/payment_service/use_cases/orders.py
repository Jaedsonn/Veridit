"""Compra de créditos (REQ05): pedido com faturamento, cobrança PIX e confirmação"""

import enum
import ipaddress
import uuid
from dataclasses import dataclass
from datetime import timedelta

from payment_service.domain import (
    Billing,
    BillingSnapshot,
    CheckoutRequest,
    IdempotencyKeyReusedError,
    LedgerReason,
    Order,
    OrderNotFoundError,
    OrderNotPayableError,
    OrderStatus,
    PackageNotFoundError,
    PaymentMethod,
    PixChargeRequest,
    ProviderError,
    ProviderPayment,
    ProviderPaymentStatus,
    ProviderUnavailableError,
    make_external_reference,
    parse_external_reference,
)
from payment_service.ports import (
    Clock,
    DuplicateLedgerEntryError,
    DuplicateOrderError,
    PaymentProvider,
    UnitOfWork,
)
from payment_service.use_cases.money_events import MoneyEvents
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.logging import get_logger
from veriditi_common.notifications import NotificationRequest, NotificationTemplate, Notifier

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Actor:
    """Quem pede (o usuário do gateway) e em qual tenant: o pedido e os créditos são do tenant"""

    user_id: int
    tenant_id: int
    ip: str | None

    @property
    def origin(self) -> "Origin":
        return Origin(tenant_id=self.tenant_id, actor_id=self.user_id, ip=self.ip)


@dataclass(frozen=True, slots=True)
class Origin:
    """De onde vem a ação, para a auditoria. O tenant é sempre explícito: a confirmação do PIX
    chega sem usuário nem contexto (`actor_id` None = sistema) e herdaria o tenant errado"""

    tenant_id: int
    actor_id: int | None
    ip: str | None


def _event(
    origin: Origin,
    action: str,
    *,
    resource_type: str,
    resource_id: str,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    metadata: dict[str, str | int] | None = None,
) -> AuditEvent:
    return AuditEvent(
        service="payment",
        action=action,
        outcome=outcome,
        actor_id=origin.actor_id,
        actor_ip=ipaddress.ip_address(origin.ip) if origin.ip else None,
        tenant_id=origin.tenant_id,
        resource_type=resource_type,
        resource_id=resource_id,
        metadata=dict(metadata or {}),
    )


async def _audit(
    audit: AuditLogger,
    origin: Origin,
    action: str,
    *,
    resource_type: str,
    resource_id: str,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    metadata: dict[str, str | int] | None = None,
) -> None:
    await audit.record(
        _event(
            origin,
            action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            metadata=metadata,
        )
    )


def _order_metadata(order: Order) -> dict[str, str | int]:
    return {
        "package": order.package_code,
        "credits": order.credits,
        "amount_cents": order.amount_cents,
        "provider": order.provider,
        "payment_method": order.payment_method.value,
    }


async def _load(uow: UnitOfWork, tenant_id: int, order_id: uuid.UUID) -> Order:
    """Pedido de outro tenant é 404, sem revelar que existe (IDOR): a consulta já leva o tenant"""
    order = await uow.orders.get(tenant_id, order_id)
    if order is None:
        raise OrderNotFoundError()
    return order


async def _expire_if_overdue(
    uow: UnitOfWork, audit: AuditLogger, clock: Clock, origin: Origin, order: Order
) -> Order:
    """Expiração preguiçosa: quem lê o pedido vencido o marca, sem job"""
    if not order.is_overdue(clock()):
        return order
    if await uow.orders.transition(
        order.tenant_id, order.id, from_status=OrderStatus.PENDING, to_status=OrderStatus.EXPIRED
    ):
        await uow.commit()
        await _audit(
            audit,
            origin,
            "payment.order.expired",
            resource_type="order",
            resource_id=str(order.id),
            metadata=_order_metadata(order),
        )
    else:
        await uow.rollback()
    return await _load(uow, order.tenant_id, order.id)


class CreateOrder:
    def __init__(
        self,
        uow: UnitOfWork,
        provider: PaymentProvider,
        audit: AuditLogger,
        clock: Clock,
        *,
        ttl_minutes: int,
    ) -> None:
        self._uow = uow
        self._provider = provider
        self._audit = audit
        self._clock = clock
        self._ttl = timedelta(minutes=ttl_minutes)

    async def _replay(
        self, actor: Actor, key: str, package_code: str, method: PaymentMethod
    ) -> Order | None:
        existing = await self._uow.orders.get_by_idempotency_key(actor.tenant_id, key)
        if existing is None:
            return None
        # A mesma chave com outro pacote ou outro método é outro pedido: nunca devolve o antigo
        if existing.package_code != package_code or existing.payment_method is not method:
            raise IdempotencyKeyReusedError()
        return existing

    async def execute(
        self,
        actor: Actor,
        *,
        package_code: str,
        billing: Billing,
        idempotency_key: str,
        payment_method: PaymentMethod = PaymentMethod.PIX,
    ) -> tuple[Order, bool]:
        """(pedido, criado agora); repetir a chave devolve o mesmo pedido sem nova cobrança"""
        if replay := await self._replay(actor, idempotency_key, package_code, payment_method):
            return replay, False

        package = await self._uow.packages.get_active_by_code(package_code)
        if package is None:
            raise PackageNotFoundError()

        order_id = uuid.uuid4()
        try:
            order = await self._uow.orders.add(
                order_id=order_id,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                package=package,
                provider=self._provider.name,
                idempotency_key=idempotency_key,
                billing=BillingSnapshot.of(billing),
                expires_at=self._clock() + self._ttl,
                payment_method=payment_method,
            )
        except DuplicateOrderError:
            # Clique duplo: a outra requisição gravou a mesma chave primeiro
            replay = await self._replay(actor, idempotency_key, package_code, payment_method)
            if replay is None:
                raise
            return replay, False
        await self._uow.commit()

        reference = make_external_reference(actor.tenant_id, order.id)
        description = f"Veriditi – pacote {package.name} ({package.credits} créditos)"
        try:
            if payment_method is PaymentMethod.MERCADOPAGO:
                session = await self._provider.create_checkout(
                    CheckoutRequest(
                        order_id=order.id,
                        amount_cents=order.amount_cents,
                        title=description,
                        payer_email=billing.email,
                        external_reference=reference,
                        expires_at=order.expires_at,
                    )
                )
            else:
                charge = await self._provider.create_pix_charge(
                    PixChargeRequest(
                        order_id=order.id,
                        amount_cents=order.amount_cents,
                        description=description,
                        payer=billing,
                        external_reference=reference,
                        expires_at=order.expires_at,
                    )
                )
        except ProviderError as exc:
            log.error("payment_provider_failed", order_id=str(order.id), error=str(exc))
            await self._uow.orders.transition(
                actor.tenant_id,
                order.id,
                from_status=OrderStatus.PENDING,
                to_status=OrderStatus.FAILED,
            )
            await self._uow.commit()
            await _audit(
                self._audit,
                actor.origin,
                "payment.order.failed",
                outcome=AuditOutcome.FAILURE,
                resource_type="order",
                resource_id=str(order.id),
                metadata={**_order_metadata(order), "reason": "provider_unavailable"},
            )
            raise ProviderUnavailableError() from exc

        if payment_method is PaymentMethod.MERCADOPAGO:
            await self._uow.orders.attach_checkout(actor.tenant_id, order.id, session)
        else:
            await self._uow.orders.attach_charge(actor.tenant_id, order.id, charge)
        await self._uow.commit()
        await _audit(
            self._audit,
            actor.origin,
            "payment.order.created",
            resource_type="order",
            resource_id=str(order.id),
            metadata=_order_metadata(order),
        )
        return await _load(self._uow, actor.tenant_id, order.id), True


class GetOrder:
    def __init__(self, uow: UnitOfWork, audit: AuditLogger, clock: Clock) -> None:
        self._uow = uow
        self._audit = audit
        self._clock = clock

    async def execute(self, actor: Actor, order_id: uuid.UUID) -> Order:
        order = await _load(self._uow, actor.tenant_id, order_id)
        return await _expire_if_overdue(self._uow, self._audit, self._clock, actor.origin, order)


class NoticeOutcome(enum.StrEnum):
    """O que um aviso do provedor resultou no pedido (testes e log do reconciliador)"""

    CREDITED = "credited"
    ALREADY_PAID = "already_paid"
    FAILED = "failed"
    AMOUNT_MISMATCH = "amount_mismatch"
    REFERENCE_MISMATCH = "reference_mismatch"
    REFUNDED = "refunded"
    UNKNOWN_ORDER = "unknown_order"
    IGNORED = "ignored"


# Pedidos que o provedor ainda pode creditar: o dinheiro entrou, mesmo com o pedido vencido (D1) ou
# marcado como falho por um aviso fora de ordem. Só a confirmação do provedor faz estas transições
_PAYABLE_BY_PROVIDER = (OrderStatus.PENDING, OrderStatus.EXPIRED, OrderStatus.FAILED)


@dataclass(frozen=True, slots=True)
class Confirmation:
    order: Order
    balance: int
    credited_now: bool


class ConfirmPayment:
    """Pedido pago e créditos lançados na mesma transação, uma vez só (#73).

    Os créditos vão para a carteira do tenant do pedido (`order.tenant_id`): a da organização
    quando o admin comprou no contexto dela, nunca a pessoal de quem comprou. O ledger guarda o
    comprador como `actor_user_id`, o mesmo para quem quer que confirme.

    Só quem de fato creditou manda o comprovante (REQ07): uma confirmação repetida
    ou concorrente não reenvia o e-mail.
    """

    def __init__(
        self, uow: UnitOfWork, audit: AuditLogger, clock: Clock, notifier: Notifier
    ) -> None:
        self._uow = uow
        self._audit = audit
        self._clock = clock
        self._notifier = notifier

    async def execute(self, actor: Actor, order_id: uuid.UUID, *, source: str) -> Confirmation:
        """Confirmação com usuário (sandbox): só enxerga pedidos do tenant ativo"""
        return await self._confirm(actor.origin, order_id, source=source)

    async def execute_by_provider_payment_id(
        self, provider_payment_id: str, *, source: str
    ) -> Confirmation:
        """Confirmação do provedor sem passar pelas regras de status (testes e reprocessamento).

        O tenant vem da própria linha do pedido, achada pelo id do provedor (varre as 8
        partições; o spike da #101 não mediu diferença no volume previsto, então não há tabela
        de roteamento). O evento de auditoria leva esse tenant explícito e nenhum ator.
        """
        located = await self._uow.orders.locate_by_provider_payment_id(provider_payment_id)
        if located is None:
            raise OrderNotFoundError()
        origin = Origin(tenant_id=located.tenant_id, actor_id=None, ip=None)
        return await self._confirm(origin, located.order_id, source=source)

    async def execute_from_provider(
        self, payment: ProviderPayment, *, source: str
    ) -> NoticeOutcome:
        """Aplica ao pedido o estado do pagamento consultado no provedor (webhook, #23).

        O que vale é o status de agora, não a ordem dos avisos. Nada é confiado do corpo do aviso:
        o pedido vem do `external_reference` (nosso formato, uma partição) ou, sem ele, do id do
        provedor.
        """
        order = await self._find_order(payment)
        if order is None:
            log.warning("provider_payment_without_order", payment_status=payment.status.value)
            return NoticeOutcome.UNKNOWN_ORDER
        origin = Origin(tenant_id=order.tenant_id, actor_id=None, ip=None)
        if order.provider_payment_id and order.provider_payment_id != payment.provider_payment_id:
            # A referência aponta para um pedido que pertence a outro pagamento: forjada ou trocada
            log.error("webhook_reference_mismatch", order_id=str(order.id))
            await _audit(
                self._audit,
                origin,
                "payment.webhook.reference_mismatch",
                outcome=AuditOutcome.FAILURE,
                resource_type="order",
                resource_id=str(order.id),
                metadata={"provider": order.provider},
            )
            return NoticeOutcome.REFERENCE_MISMATCH

        match payment.status:
            case ProviderPaymentStatus.APPROVED:
                return await self._apply_approved(origin, order, payment, source=source)
            case ProviderPaymentStatus.REJECTED | ProviderPaymentStatus.CANCELLED:
                return await self._fail_pending(origin, order, payment)
            case ProviderPaymentStatus.REFUNDED:
                if order.status is OrderStatus.PAID:
                    log.error("provider_refunded_paid_order", order_id=str(order.id))
                    await _audit(
                        self._audit,
                        origin,
                        "payment.order.refunded_by_provider",
                        outcome=AuditOutcome.FAILURE,
                        resource_type="order",
                        resource_id=str(order.id),
                        metadata=_order_metadata(order),
                    )
                    return NoticeOutcome.REFUNDED
                return NoticeOutcome.IGNORED
            case _:
                return NoticeOutcome.IGNORED

    async def _find_order(self, payment: ProviderPayment) -> Order | None:
        parsed = parse_external_reference(payment.external_reference)
        if parsed is not None:
            return await self._uow.orders.get(*parsed)
        located = await self._uow.orders.locate_by_provider_payment_id(payment.provider_payment_id)
        if located is None:
            return None
        return await self._uow.orders.get(located.tenant_id, located.order_id)

    async def _apply_approved(
        self, origin: Origin, order: Order, payment: ProviderPayment, *, source: str
    ) -> NoticeOutcome:
        if order.status is OrderStatus.PAID:
            return NoticeOutcome.ALREADY_PAID
        if payment.amount_cents != order.amount_cents:
            # Dinheiro de outro valor entrou: não credita, falha o pedido e deixa o rastro
            log.error(
                "payment_amount_mismatch",
                order_id=str(order.id),
                expected=order.amount_cents,
                received=payment.amount_cents,
            )
            if await self._uow.orders.transition(
                order.tenant_id,
                order.id,
                from_status=order.status,
                to_status=OrderStatus.FAILED,
            ):
                await self._uow.commit()
            else:
                await self._uow.rollback()
            await _audit(
                self._audit,
                origin,
                "payment.order.amount_mismatch",
                outcome=AuditOutcome.FAILURE,
                resource_type="order",
                resource_id=str(order.id),
                metadata={
                    **_order_metadata(order),
                    "expected_cents": order.amount_cents,
                    "received_cents": payment.amount_cents,
                },
            )
            return NoticeOutcome.AMOUNT_MISMATCH
        # Checkout Pro: o pedido não tinha id de pagamento (ele só existe depois que a pessoa paga).
        # Grava agora; um segundo pagamento diferente passa a cair no reference_mismatch
        if order.provider_payment_id is None and await self._uow.orders.set_provider_payment_id(
            order.tenant_id, order.id, payment.provider_payment_id
        ):
            await self._uow.commit()
        try:
            confirmation = await self._confirm(origin, order.id, source=source, from_provider=True)
        except OrderNotPayableError:
            return NoticeOutcome.IGNORED
        return NoticeOutcome.CREDITED if confirmation.credited_now else NoticeOutcome.ALREADY_PAID

    async def _fail_pending(
        self, origin: Origin, order: Order, payment: ProviderPayment
    ) -> NoticeOutcome:
        if order.status is not OrderStatus.PENDING:
            return NoticeOutcome.IGNORED
        if order.payment_method is PaymentMethod.MERCADOPAGO:
            # No Checkout Pro uma tentativa recusada não encerra a preference: a pessoa pode tentar
            # outro cartão. O pedido só vence por tempo ou é creditado quando alguma tentativa passa
            return NoticeOutcome.IGNORED
        if not await self._uow.orders.transition(
            order.tenant_id,
            order.id,
            from_status=OrderStatus.PENDING,
            to_status=OrderStatus.FAILED,
        ):
            await self._uow.rollback()
            return NoticeOutcome.IGNORED
        await self._uow.commit()
        await _audit(
            self._audit,
            origin,
            "payment.order.failed",
            outcome=AuditOutcome.FAILURE,
            resource_type="order",
            resource_id=str(order.id),
            metadata={**_order_metadata(order), "reason": f"provider_{payment.status.value}"},
        )
        return NoticeOutcome.FAILED

    async def _already_paid(self, tenant_id: int, order_id: uuid.UUID) -> Confirmation:
        order = await _load(self._uow, tenant_id, order_id)
        if order.status is not OrderStatus.PAID:
            raise OrderNotPayableError()
        balance = await self._uow.wallets.balance(tenant_id)
        return Confirmation(order=order, balance=balance, credited_now=False)

    async def _confirm(
        self, origin: Origin, order_id: uuid.UUID, *, source: str, from_provider: bool = False
    ) -> Confirmation:
        tenant_id = origin.tenant_id
        order = await _load(self._uow, tenant_id, order_id)
        if order.status is OrderStatus.PAID:
            return await self._already_paid(tenant_id, order_id)
        if from_provider:
            # O dinheiro já entrou: pedido vencido (só preguiça) ou falho também é creditado (D1)
            if order.status not in _PAYABLE_BY_PROVIDER:
                raise OrderNotPayableError()
        else:
            order = await _expire_if_overdue(self._uow, self._audit, self._clock, origin, order)
            if order.status is not OrderStatus.PENDING:
                raise OrderNotPayableError()
        from_status = order.status
        late = from_provider and (
            from_status is not OrderStatus.PENDING or order.is_overdue(self._clock())
        )

        await self._uow.wallets.ensure(tenant_id)
        paid_at = self._clock()
        paid = await self._uow.orders.transition(
            tenant_id,
            order.id,
            from_status=from_status,
            to_status=OrderStatus.PAID,
            paid_at=paid_at,
        )
        if not paid:
            # Outra confirmação chegou antes e já creditou
            await self._uow.rollback()
            return await self._already_paid(tenant_id, order_id)
        try:
            entry = await self._uow.wallets.credit(
                tenant_id,
                order.credits,
                actor_user_id=order.user_id,
                reason=LedgerReason.PURCHASE,
                reference_id=str(order.id),
            )
        except DuplicateLedgerEntryError:
            return await self._already_paid(tenant_id, order_id)
        # Eventos de dinheiro (D3): na mesma transação do crédito quando há outbox
        events = MoneyEvents(self._uow, self._audit)
        await events.stage(
            _event(
                origin,
                "payment.order.paid",
                resource_type="order",
                resource_id=str(order.id),
                metadata={**_order_metadata(order), "source": source},
            )
        )
        if late:
            await events.stage(
                _event(
                    origin,
                    "payment.order.paid_after_expiry",
                    resource_type="order",
                    resource_id=str(order.id),
                    metadata={**_order_metadata(order), "previous_status": from_status.value},
                )
            )
        await events.stage(
            _event(
                origin,
                "payment.credits.credited",
                resource_type="wallet",
                resource_id=str(tenant_id),
                metadata={
                    "delta": entry.delta,
                    "balance_after": entry.balance_after,
                    "reason": entry.reason.value,
                    "order_id": str(order.id),
                },
            )
        )
        await self._uow.commit()
        await events.flush()
        # Comprovante para o e-mail de faturamento informado na compra (Apêndice A)
        await self._notifier.send(
            NotificationRequest(
                idempotency_key=f"payment_receipt:{order.id}",
                template=NotificationTemplate.PAYMENT_RECEIPT.value,
                to=order.billing.email,
                data={
                    "name": order.billing.name,
                    "package": order.package_name,
                    "credits": order.credits,
                    "amount_cents": order.amount_cents,
                    "paid_at": paid_at.isoformat(),
                    "order_id": str(order.id),
                },
            )
        )
        return Confirmation(
            order=await _load(self._uow, tenant_id, order.id),
            balance=entry.balance_after,
            credited_now=True,
        )
