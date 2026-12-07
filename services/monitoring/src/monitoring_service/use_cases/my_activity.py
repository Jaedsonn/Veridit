"""Histórico do próprio usuário (RF20, #34): o gateway injeta o X-User-Id"""

from dataclasses import dataclass

from monitoring_service.activity_labels import label_for
from monitoring_service.domain import StoredAuditEvent
from monitoring_service.ports import AuditEventRepository


@dataclass(frozen=True, slots=True)
class ActivityPage:
    items: list[tuple[StoredAuditEvent, str]]
    next_cursor: int | None


class ListMyActivity:
    def __init__(self, events: AuditEventRepository) -> None:
        self._events = events

    async def execute(
        self, user_id: int, *, cursor: int | None, action: str | None, limit: int
    ) -> ActivityPage:
        rows = await self._events.recent_for_actor(
            user_id, before_id=cursor, action=action, limit=limit + 1
        )
        items = rows[:limit]
        return ActivityPage(
            items=[(row, label_for(row.action, row.outcome.value)) for row in items],
            next_cursor=items[-1].id if len(rows) > limit else None,
        )
