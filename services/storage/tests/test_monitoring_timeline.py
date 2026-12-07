"""Linha do tempo lida do monitoring: sem ele, vem vazia e o resto segue"""

import httpx
import respx
from pydantic import SecretStr

from storage_service.adapters.monitoring_timeline import MonitoringTimeline

URL = "http://monitoring.test/internal/events"
TOKEN = SecretStr("test-internal-token-0123456789")


async def test_reads_the_events_of_the_resource() -> None:
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        route = mock.get(URL).respond(
            200,
            json={
                "items": [
                    {
                        "occurred_at": "2026-12-07T12:00:00Z",
                        "action": "storage.evidence.stored",
                        "outcome": "success",
                        "service": "storage",
                    }
                ],
                "next_cursor": None,
            },
        )
        events = await MonitoringTimeline(client, "http://monitoring.test/", TOKEN).events_for(
            "evidence", "abc"
        )

    sent = route.calls.last.request
    assert sent.url.params["resource_type"] == "evidence"
    assert sent.url.params["resource_id"] == "abc"
    assert sent.headers["X-Internal-Token"] == TOKEN.get_secret_value()
    assert [e.action for e in events] == ["storage.evidence.stored"]


async def test_monitoring_down_gives_an_empty_timeline() -> None:
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        mock.get(URL).mock(side_effect=httpx.ConnectError("recusado"))
        timeline = MonitoringTimeline(client, "http://monitoring.test", TOKEN)
        assert await timeline.events_for("evidence", "abc") == []
        mock.get(URL).respond(500)
        assert await timeline.events_for("evidence", "abc") == []
