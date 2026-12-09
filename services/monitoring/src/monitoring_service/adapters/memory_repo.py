import copy
from datetime import datetime
from uuid import UUID

from monitoring_service.chain import GENESIS, canonical_event, chain_hash
from monitoring_service.domain import AuditEventFilter, ChainHead, StoredAuditEvent
from veriditi_common.audit import AuditEvent


class InMemoryAuditEventRepository:
    """Fake com a semântica do adapter SQL: UNIQUE por event_id e id sequencial"""

    def __init__(self) -> None:
        self.rows: list[StoredAuditEvent] = []

    async def add(self, event: AuditEvent, *, received_at: datetime) -> bool:
        if any(row.event_id == event.event_id for row in self.rows):
            return False
        prev_hash = self.rows[-1].hash if self.rows else GENESIS
        metadata = copy.deepcopy(event.metadata)
        actor_ip = str(event.actor_ip) if event.actor_ip is not None else None
        canonical = canonical_event(
            event_id=event.event_id,
            occurred_at=event.occurred_at,
            received_at=received_at,
            service=event.service,
            action=event.action,
            outcome=event.outcome.value,
            actor_id=event.actor_id,
            actor_ip=actor_ip,
            request_id=event.request_id,
            resource_type=event.resource_type,
            resource_id=event.resource_id,
            metadata=metadata,
            tenant_id=event.tenant_id,
        )
        self.rows.append(
            StoredAuditEvent(
                id=len(self.rows) + 1,
                event_id=event.event_id,
                occurred_at=event.occurred_at,
                received_at=received_at,
                service=event.service,
                action=event.action,
                outcome=event.outcome,
                tenant_id=event.tenant_id,
                actor_id=event.actor_id,
                actor_ip=actor_ip,
                request_id=event.request_id,
                resource_type=event.resource_type,
                resource_id=event.resource_id,
                metadata=metadata,
                prev_hash=prev_hash,
                hash=chain_hash(prev_hash, canonical),
            )
        )
        return True

    async def get(self, event_id: UUID) -> StoredAuditEvent | None:
        return next((row for row in self.rows if row.event_id == event_id), None)

    async def search(
        self, filters: AuditEventFilter, *, after_id: int | None, limit: int
    ) -> list[StoredAuditEvent]:
        found = [row for row in self.rows if _matches(row, filters, after_id)]
        return sorted(found, key=lambda row: row.id)[:limit]

    async def hash_before(self, event_id: int) -> str | None:
        earlier = [row for row in self.rows if row.id < event_id]
        return earlier[-1].hash if earlier else None

    async def head(self) -> ChainHead:
        if not self.rows:
            return ChainHead(last_event_id=0, last_hash=GENESIS)
        return ChainHead(last_event_id=self.rows[-1].id, last_hash=self.rows[-1].hash)

    async def recent_for_actor(
        self, actor_id: int, *, before_id: int | None, action: str | None, limit: int
    ) -> list[StoredAuditEvent]:
        found = [
            row
            for row in self.rows
            if row.actor_id == actor_id
            and (before_id is None or row.id < before_id)
            and (action is None or row.action == action)
        ]
        return sorted(found, key=lambda row: row.id, reverse=True)[:limit]

    async def recent_for_tenant(
        self, tenant_id: int, *, before_id: int | None, action: str | None, limit: int
    ) -> list[StoredAuditEvent]:
        found = [
            row
            for row in self.rows
            if row.tenant_id == tenant_id
            and (before_id is None or row.id < before_id)
            and (action is None or row.action == action)
        ]
        return sorted(found, key=lambda row: row.id, reverse=True)[:limit]


def _matches(row: StoredAuditEvent, filters: AuditEventFilter, after_id: int | None) -> bool:
    return (
        (after_id is None or row.id > after_id)
        and (filters.actor_id is None or row.actor_id == filters.actor_id)
        and (filters.tenant_id is None or row.tenant_id == filters.tenant_id)
        and (filters.action is None or row.action == filters.action)
        and (filters.resource_type is None or row.resource_type == filters.resource_type)
        and (filters.resource_id is None or row.resource_id == filters.resource_id)
        and (filters.occurred_from is None or row.occurred_at >= filters.occurred_from)
        and (filters.occurred_to is None or row.occurred_at < filters.occurred_to)
    )
