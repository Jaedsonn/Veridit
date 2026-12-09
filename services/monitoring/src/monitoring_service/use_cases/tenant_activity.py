"""Trilha de auditoria da organização (RF20, RF23, #110): o tenant vem do contexto"""

from dataclasses import dataclass

from monitoring_service.activity_labels import label_for
from monitoring_service.domain import StoredAuditEvent
from monitoring_service.ports import AuditEventRepository


@dataclass(frozen=True, slots=True)
class TenantActivityPage:
    items: list[tuple[StoredAuditEvent, str]]
    next_cursor: int | None


class ListTenantActivity:
    def __init__(self, events: AuditEventRepository) -> None:
        self._events = events

    async def execute(
        self, tenant_id: int, *, cursor: int | None, action: str | None, limit: int
    ) -> TenantActivityPage:
        # Uma linha a mais diz se há próxima página sem um COUNT
        rows = await self._events.recent_for_tenant(
            tenant_id, before_id=cursor, action=action, limit=limit + 1
        )
        items = rows[:limit]
        return TenantActivityPage(
            items=[(row, label_for(row.action, row.outcome.value)) for row in items],
            next_cursor=items[-1].id if len(rows) > limit else None,
        )
