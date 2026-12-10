"""Processamento dos avisos do provedor (#23): consulta o pagamento e aplica ao pedido"""

from typing import Final

from payment_service.domain import ProviderError
from payment_service.ports import Clock, PaymentProvider, UnitOfWork
from payment_service.use_cases.orders import ConfirmPayment, NoticeOutcome
from veriditi_common.logging import get_logger

log = get_logger(__name__)

MAX_ATTEMPTS: Final = 10


class ProcessPaymentNotice:
    """Uma linha da fila de avisos por vez.

    A linha é travada com SKIP LOCKED: duas réplicas (ou a tarefa adiada e o reconciliador) não
    consultam o mesmo aviso juntas. O `ConfirmPayment` comita no meio e solta a trava, então a
    garantia de crédito único continua sendo a dele (transição condicional + UNIQUE do ledger).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        provider: PaymentProvider,
        confirm: ConfirmPayment,
        clock: Clock,
        *,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self._uow = uow
        self._provider = provider
        self._confirm = confirm
        self._clock = clock
        self._max_attempts = max_attempts

    async def execute(self, event_id: int) -> NoticeOutcome | None:
        """None quando não havia o que fazer (já processado, travado por outro) ou falhou"""
        event = await self._uow.webhooks.claim(event_id)
        if event is None:
            return None
        try:
            payment = await self._provider.fetch_payment(event.provider_payment_id)
            outcome = await self._confirm.execute_from_provider(payment, source=event.provider)
        except Exception as exc:
            await self._uow.rollback()
            attempts = await self._uow.webhooks.mark_failed(
                event.id, f"{type(exc).__name__}: {exc}"
            )
            if isinstance(exc, ProviderError):
                log.warning("payment_notice_provider_failed", event_id=event.id, attempts=attempts)
            else:
                log.exception("payment_notice_failed", event_id=event.id, attempts=attempts)
            if attempts >= self._max_attempts:
                log.error("payment_notice_gave_up", event_id=event.id, attempts=attempts)
            return None
        await self._uow.webhooks.mark_processed(event, now=self._clock())
        log.info("payment_notice_processed", event_id=event.id, outcome=outcome.value)
        return outcome
