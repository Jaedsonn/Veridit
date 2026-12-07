"""Linha do tempo em memória para os testes"""

from storage_service.ports import TimelineEntry


class InMemoryTimeline:
    def __init__(self) -> None:
        self.events: dict[tuple[str, str], list[TimelineEntry]] = {}

    async def events_for(self, resource_type: str, resource_id: str) -> list[TimelineEntry]:
        return list(self.events.get((resource_type, resource_id), []))
