from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from monitoring_service.domain import AuditEventFilter, ChainHead, StoredAuditEvent
from veriditi_common.audit import AuditEvent

Clock = Callable[[], datetime]


def system_clock() -> datetime:
    return datetime.now(UTC)


class AuditEventRepository(Protocol):
    async def add(self, event: AuditEvent, *, received_at: datetime) -> bool:
        """Encadeia no último evento sob o lock da cabeça (#34)

        False quando o event_id já existe: o reenvio não duplica nem sobrescreve
        """
        ...

    async def get(self, event_id: UUID) -> StoredAuditEvent | None:
        """Só no caminho raro da duplicata, para comparar o reenvio com o que foi gravado"""
        ...

    async def search(
        self, filters: AuditEventFilter, *, after_id: int | None, limit: int
    ) -> list[StoredAuditEvent]:
        """Em ordem de id crescente, só com id maior que after_id"""
        ...

    async def hash_before(self, event_id: int) -> str | None:
        """Hash do evento imediatamente anterior a `event_id`; None se ele é o 1º"""
        ...

    async def head(self) -> ChainHead: ...

    async def recent_for_actor(
        self, actor_id: int, *, before_id: int | None, action: str | None, limit: int
    ) -> list[StoredAuditEvent]:
        """Mais recentes primeiro (id decrescente), só com id menor que before_id"""
        ...

    async def recent_for_tenant(
        self, tenant_id: int, *, before_id: int | None, action: str | None, limit: int
    ) -> list[StoredAuditEvent]:
        """Trilha do tenant (#110), no mesmo formato de recent_for_actor"""
        ...
