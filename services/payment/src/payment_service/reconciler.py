"""Fila dos avisos do provedor: tarefa adiada depois da resposta e reconciliador periódico (#23)

Sem fila nova (D2): a tabela `payment_webhook_events` é a fila. O webhook grava a linha e agenda o
processamento para depois da resposta; se o processo cair ou o provedor estiver fora, o
reconciliador pega o que ficou pendente.
"""

import asyncio
from datetime import timedelta
from typing import Final

from fastapi import FastAPI

from payment_service.adapters.sqlalchemy_repo import SqlAlchemyUnitOfWork
from payment_service.ports import Clock
from payment_service.use_cases.orders import ConfirmPayment
from payment_service.use_cases.webhooks import MAX_ATTEMPTS, ProcessPaymentNotice
from veriditi_common.logging import get_logger

log = get_logger(__name__)

RECONCILE_INTERVAL_SECONDS: Final = 30.0
# Dá tempo da tarefa adiada terminar antes de o reconciliador disputar a mesma linha
GRACE_SECONDS: Final = 10
BATCH_SIZE: Final = 50


async def process_notice(app: FastAPI, event_id: int) -> None:
    """Sessão própria: a da requisição já foi fechada quando a tarefa adiada roda"""
    async for session in app.state.db.session():
        uow = SqlAlchemyUnitOfWork(session)
        confirm = ConfirmPayment(uow, app.state.audit_logger, app.state.clock, app.state.notifier)
        await ProcessPaymentNotice(
            uow, app.state.payment_provider, confirm, app.state.clock
        ).execute(event_id)


async def reconcile_once(app: FastAPI) -> int:
    """Processa até BATCH_SIZE avisos pendentes e devolve quantos tentou"""
    clock: Clock = app.state.clock
    async for session in app.state.db.session():
        ids = await SqlAlchemyUnitOfWork(session).webhooks.pending_ids(
            received_before=clock() - timedelta(seconds=GRACE_SECONDS),
            limit=BATCH_SIZE,
            max_attempts=MAX_ATTEMPTS,
        )
    for event_id in ids:
        try:
            await process_notice(app, event_id)
        except Exception:
            log.exception("payment_reconcile_failed", event_id=event_id)
    return len(ids)


async def reconcile_loop(app: FastAPI, interval: float = RECONCILE_INTERVAL_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await reconcile_once(app)
        except Exception:
            log.exception("payment_reconcile_cycle_failed")
