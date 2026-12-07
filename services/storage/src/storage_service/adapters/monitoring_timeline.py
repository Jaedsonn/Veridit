"""Linha do tempo da prova lida do monitoring (#34): GET /internal/events por recurso"""

from datetime import datetime
from typing import Final

import httpx
from pydantic import SecretStr

from storage_service.ports import TimelineEntry
from veriditi_common.logging import get_logger
from veriditi_common.security import INTERNAL_TOKEN_HEADER

log = get_logger(__name__)
# Uma prova tem poucos eventos; o limite só evita uma resposta sem fim
MAX_EVENTS: Final = 200


class MonitoringTimeline:
    """Sem o monitoring, a linha do tempo vem vazia: o download da prova não depende dela"""

    def __init__(self, client: httpx.AsyncClient, base_url: str, token: SecretStr) -> None:
        self._client = client
        self._url = f"{base_url.rstrip('/')}/internal/events"
        self._token = token

    async def events_for(self, resource_type: str, resource_id: str) -> list[TimelineEntry]:
        try:
            res = await self._client.get(
                self._url,
                params={
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                    "limit": MAX_EVENTS,
                },
                headers={INTERNAL_TOKEN_HEADER: self._token.get_secret_value()},
                timeout=3.0,
            )
            res.raise_for_status()
            items = res.json()["items"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning("timeline_unavailable", error_type=type(exc).__name__)
            return []
        return [
            TimelineEntry(
                occurred_at=datetime.fromisoformat(item["occurred_at"]),
                action=item["action"],
                outcome=item["outcome"],
                service=item["service"],
            )
            for item in items
        ]
