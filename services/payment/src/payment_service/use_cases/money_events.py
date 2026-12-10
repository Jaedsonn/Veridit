"""Eventos de dinheiro do payment (D3, ADR-031): na transação do movimento, se houver outbox"""

from payment_service.ports import UnitOfWork
from veriditi_common.audit import AuditEvent, AuditLogger


class MoneyEvents:
    """`stage` antes do `commit`, `flush` depois.

    Com a outbox, o evento entra na transação do crédito/débito: se ela desfizer, o evento some
    junto, e se ela comitar, o evento está no banco (nenhuma queda entre os dois). Sem a outbox
    (`EVENTS_TRANSPORT=http`, testes), o evento espera o commit e sai pelo logger, como antes.
    """

    def __init__(self, uow: UnitOfWork, audit: AuditLogger) -> None:
        self._uow = uow
        self._audit = audit
        self._after_commit: list[AuditEvent] = []

    async def stage(self, event: AuditEvent) -> None:
        if self._uow.outbox is not None:
            await self._uow.outbox.add_audit(event)
        else:
            self._after_commit.append(event)

    async def flush(self) -> None:
        events, self._after_commit = self._after_commit, []
        for event in events:
            await self._audit.record(event)
