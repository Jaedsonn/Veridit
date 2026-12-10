"""Débito e estorno de créditos usados pela captura (RF10, #24), na carteira do tenant (#108)

A captura (#29) chama estes casos de uso pela rede interna, informando o tenant do contexto da
requisição e o usuário que agiu. A referência de ambos é o id da captura: repetir a chamada devolve
o mesmo movimento, sem lançar de novo. A idempotência é por `(tenant_id, reason, reference_id)`.
"""

from dataclasses import dataclass

from payment_service.domain import (
    DebitNotFoundError,
    InsufficientCreditsError,
    LedgerEntry,
    LedgerReason,
    LedgerReferenceConflictError,
)
from payment_service.ports import DuplicateLedgerEntryError, UnitOfWork
from payment_service.use_cases.money_events import MoneyEvents
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.notifications import NotificationRequest, NotificationTemplate, Notifier


@dataclass(frozen=True, slots=True)
class CreditMovement:
    entry: LedgerEntry
    balance: int
    # True quando a referência já tinha sido lançada e nada mudou agora
    replayed: bool


def _event(
    action: str,
    *,
    tenant_id: int,
    actor_user_id: int,
    reference_id: str,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    metadata: dict[str, str | int] | None = None,
) -> AuditEvent:
    # Chamada interna: não há contexto de requisição, então o tenant vai explícito. O ator é quem
    # gastou, sem IP (não veio do navegador); o metadata nunca leva dado pessoal
    return AuditEvent(
        service="payment",
        action=action,
        outcome=outcome,
        actor_id=actor_user_id,
        actor_ip=None,
        tenant_id=tenant_id,
        resource_type="capture",
        resource_id=reference_id,
        metadata=dict(metadata or {}),
    )


class DebitCredits:
    def __init__(
        self,
        uow: UnitOfWork,
        audit: AuditLogger,
        notifier: Notifier,
        *,
        low_threshold: int,
    ) -> None:
        self._uow = uow
        self._audit = audit
        self._notifier = notifier
        # Saldo igual ou abaixo dele depois do débito dispara o aviso credits_low
        self._low_threshold = low_threshold

    async def _replay(
        self, entry: LedgerEntry, tenant_id: int, actor_user_id: int, amount: int
    ) -> CreditMovement:
        if entry.actor_user_id != actor_user_id or -entry.delta != amount:
            raise LedgerReferenceConflictError()
        balance = await self._uow.wallets.balance(tenant_id)
        return CreditMovement(entry=entry, balance=balance, replayed=True)

    async def execute(
        self,
        *,
        tenant_id: int,
        actor_user_id: int,
        amount: int,
        reference_id: str,
        notify_email: str | None = None,
    ) -> CreditMovement:
        wallets = self._uow.wallets
        existing = await wallets.find_entry(tenant_id, LedgerReason.CAPTURE, reference_id)
        if existing is not None:
            return await self._replay(existing, tenant_id, actor_user_id, amount)

        try:
            entry = await wallets.debit(
                tenant_id,
                amount,
                actor_user_id=actor_user_id,
                reason=LedgerReason.CAPTURE,
                reference_id=reference_id,
            )
        except DuplicateLedgerEntryError:
            # Outra chamada com a mesma referência lançou primeiro
            raced = await wallets.find_entry(tenant_id, LedgerReason.CAPTURE, reference_id)
            if raced is None:
                raise
            return await self._replay(raced, tenant_id, actor_user_id, amount)

        if entry is None:
            await self._uow.rollback()
            balance = await wallets.balance(tenant_id)
            await self._audit.record(
                _event(
                    "payment.credits.debited",
                    tenant_id=tenant_id,
                    actor_user_id=actor_user_id,
                    reference_id=reference_id,
                    outcome=AuditOutcome.FAILURE,
                    metadata={
                        "reason": "insufficient_credits",
                        "amount": amount,
                        "balance": balance,
                    },
                )
            )
            raise InsufficientCreditsError()

        # Evento de dinheiro (D3): na mesma transação do débito quando há outbox
        events = MoneyEvents(self._uow, self._audit)
        await events.stage(
            _event(
                "payment.credits.debited",
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                reference_id=reference_id,
                metadata={"amount": amount, "balance_after": entry.balance_after},
            )
        )
        await self._uow.commit()
        await events.flush()
        # O link de compra o notification monta com o WEB_URL dele
        if notify_email and entry.balance_after <= self._low_threshold:
            await self._notifier.send(
                NotificationRequest(
                    idempotency_key=f"credits_low:{reference_id}",
                    template=NotificationTemplate.CREDITS_LOW.value,
                    to=notify_email,
                    data={"balance": entry.balance_after},
                )
            )
        return CreditMovement(entry=entry, balance=entry.balance_after, replayed=False)


class RefundCredits:
    """Devolve exatamente o que o débito tirou, à carteira do mesmo tenant; um estorno por débito"""

    def __init__(self, uow: UnitOfWork, audit: AuditLogger) -> None:
        self._uow = uow
        self._audit = audit

    async def execute(self, *, tenant_id: int, reference_id: str) -> CreditMovement:
        wallets = self._uow.wallets
        debit = await wallets.find_entry(tenant_id, LedgerReason.CAPTURE, reference_id)
        if debit is None:
            raise DebitNotFoundError()

        existing = await wallets.find_entry(tenant_id, LedgerReason.REFUND, reference_id)
        if existing is not None:
            balance = await wallets.balance(tenant_id)
            return CreditMovement(entry=existing, balance=balance, replayed=True)

        try:
            entry = await wallets.credit(
                tenant_id,
                -debit.delta,
                actor_user_id=debit.actor_user_id,
                reason=LedgerReason.REFUND,
                reference_id=reference_id,
            )
        except DuplicateLedgerEntryError:
            raced = await wallets.find_entry(tenant_id, LedgerReason.REFUND, reference_id)
            if raced is None:
                raise
            balance = await wallets.balance(tenant_id)
            return CreditMovement(entry=raced, balance=balance, replayed=True)

        events = MoneyEvents(self._uow, self._audit)
        await events.stage(
            _event(
                "payment.credits.refunded",
                tenant_id=tenant_id,
                actor_user_id=debit.actor_user_id,
                reference_id=reference_id,
                metadata={"amount": entry.delta, "balance_after": entry.balance_after},
            )
        )
        await self._uow.commit()
        await events.flush()
        return CreditMovement(entry=entry, balance=entry.balance_after, replayed=False)
