"""Conferência da cadeia de hash da trilha (#34): aponta o primeiro evento adulterado"""

from typing import Final

from monitoring_service.chain import GENESIS, canonical_event, chain_hash
from monitoring_service.domain import AuditEventFilter, ChainVerification, StoredAuditEvent
from monitoring_service.ports import AuditEventRepository

BATCH: Final = 500


def recompute(event: StoredAuditEvent) -> str:
    return chain_hash(
        event.prev_hash,
        canonical_event(
            event_id=event.event_id,
            occurred_at=event.occurred_at,
            received_at=event.received_at,
            service=event.service,
            action=event.action,
            outcome=event.outcome.value,
            actor_id=event.actor_id,
            actor_ip=event.actor_ip,
            request_id=event.request_id,
            resource_type=event.resource_type,
            resource_id=event.resource_id,
            metadata=event.metadata,
            tenant_id=event.tenant_id,
        ),
    )


class VerifyChain:
    def __init__(self, events: AuditEventRepository, *, batch: int = BATCH) -> None:
        self._events = events
        self._batch = batch

    async def execute(self, *, from_id: int | None = None) -> ChainVerification:
        start = from_id or 1
        # A partir do meio: o elo anterior vem do evento que ficou antes de from_id
        expected_prev = (await self._events.hash_before(start)) or GENESIS
        checked = 0
        last: StoredAuditEvent | None = None
        after = start - 1
        while True:
            rows = await self._events.search(AuditEventFilter(), after_id=after, limit=self._batch)
            for row in rows:
                if row.prev_hash != expected_prev:
                    # Evento anterior alterado ou apagado
                    return self._broken(checked, last, row.id, "prev_hash")
                if recompute(row) != row.hash:
                    # O próprio evento foi alterado
                    return self._broken(checked, last, row.id, "hash")
                expected_prev = row.hash
                checked += 1
                last = row
            if len(rows) < self._batch:
                break
            after = rows[-1].id

        head = await self._events.head()
        if from_id is None or last is not None:
            tail_id = last.id if last is not None else 0
            tail_hash = last.hash if last is not None else GENESIS
            if (head.last_event_id, head.last_hash) != (tail_id, tail_hash):
                # O fim da trilha foi cortado (ou a cabeça mexida): nenhum prev_hash denuncia
                return self._broken(checked, last, head.last_event_id, "head")
        return ChainVerification(
            valid=True,
            checked=checked,
            last_id=last.id if last is not None else None,
            last_hash=last.hash if last is not None else None,
        )

    @staticmethod
    def _broken(
        checked: int, last: StoredAuditEvent | None, broken_id: int, reason: str
    ) -> ChainVerification:
        return ChainVerification(
            valid=False,
            checked=checked,
            last_id=last.id if last is not None else None,
            last_hash=last.hash if last is not None else None,
            broken_id=broken_id,
            reason=reason,
        )
