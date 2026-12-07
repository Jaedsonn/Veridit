"""Débito e estorno de créditos usados pela captura (RF10, #24)

A captura (#29) chama estes casos de uso pela rede interna. A referência de ambos é o
id da captura: repetir a chamada devolve o mesmo movimento, sem lançar de novo.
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
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.notifications import NotificationRequest, NotificationTemplate, Notifier


@dataclass(frozen=True, slots=True)
class CreditMovement:
    entry: LedgerEntry
    balance: int
    # True quando a referência já tinha sido lançada e nada mudou agora
    replayed: bool


async def _audit(
    audit: AuditLogger,
    action: str,
    *,
    user_id: int,
    reference_id: str,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    metadata: dict[str, str | int] | None = None,
) -> None:
    # Chamada interna: o ator é a pessoa dona dos créditos, sem IP (não veio do navegador)
    await audit.record(
        AuditEvent(
            service="payment",
            action=action,
            outcome=outcome,
            actor_id=user_id,
            actor_ip=None,
            resource_type="capture",
            resource_id=reference_id,
            metadata=dict(metadata or {}),
        )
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

    async def _replay(self, entry: LedgerEntry, user_id: int, amount: int) -> CreditMovement:
        if entry.user_id != user_id or -entry.delta != amount:
            raise LedgerReferenceConflictError()
        balance = await self._uow.wallets.balance(user_id)
        return CreditMovement(entry=entry, balance=balance, replayed=True)

    async def execute(
        self, *, user_id: int, amount: int, reference_id: str, notify_email: str | None = None
    ) -> CreditMovement:
        wallets = self._uow.wallets
        existing = await wallets.find_entry(LedgerReason.CAPTURE, reference_id)
        if existing is not None:
            return await self._replay(existing, user_id, amount)

        try:
            entry = await wallets.debit(
                user_id, amount, reason=LedgerReason.CAPTURE, reference_id=reference_id
            )
        except DuplicateLedgerEntryError:
            # Outra chamada com a mesma referência lançou primeiro
            raced = await wallets.find_entry(LedgerReason.CAPTURE, reference_id)
            if raced is None:
                raise
            return await self._replay(raced, user_id, amount)

        if entry is None:
            await self._uow.rollback()
            balance = await wallets.balance(user_id)
            await _audit(
                self._audit,
                "payment.credits.debited",
                user_id=user_id,
                reference_id=reference_id,
                outcome=AuditOutcome.FAILURE,
                metadata={"reason": "insufficient_credits", "amount": amount, "balance": balance},
            )
            raise InsufficientCreditsError()

        await self._uow.commit()
        await _audit(
            self._audit,
            "payment.credits.debited",
            user_id=user_id,
            reference_id=reference_id,
            metadata={"amount": amount, "balance_after": entry.balance_after},
        )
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
    """Devolve exatamente o que o débito tirou; um estorno por débito"""

    def __init__(self, uow: UnitOfWork, audit: AuditLogger) -> None:
        self._uow = uow
        self._audit = audit

    async def execute(self, *, reference_id: str) -> CreditMovement:
        wallets = self._uow.wallets
        debit = await wallets.find_entry(LedgerReason.CAPTURE, reference_id)
        if debit is None:
            raise DebitNotFoundError()

        existing = await wallets.find_entry(LedgerReason.REFUND, reference_id)
        if existing is not None:
            balance = await wallets.balance(debit.user_id)
            return CreditMovement(entry=existing, balance=balance, replayed=True)

        try:
            entry = await wallets.credit(
                debit.user_id, -debit.delta, reason=LedgerReason.REFUND, reference_id=reference_id
            )
        except DuplicateLedgerEntryError:
            raced = await wallets.find_entry(LedgerReason.REFUND, reference_id)
            if raced is None:
                raise
            balance = await wallets.balance(debit.user_id)
            return CreditMovement(entry=raced, balance=balance, replayed=True)

        await self._uow.commit()
        await _audit(
            self._audit,
            "payment.credits.refunded",
            user_id=debit.user_id,
            reference_id=reference_id,
            metadata={"amount": entry.delta, "balance_after": entry.balance_after},
        )
        return CreditMovement(entry=entry, balance=entry.balance_after, replayed=False)
