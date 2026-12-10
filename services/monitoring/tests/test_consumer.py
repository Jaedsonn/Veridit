"""Consumidor do stream de auditoria (ADR-031): mesmo caso de uso do POST /internal/events"""

import json
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient

from monitoring_service.consumer import audit_handler
from veriditi_common.audit import AuditEvent, AuditOutcome
from veriditi_common.db import Database
from veriditi_common.streams import PoisonMessageError

AT = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
VERIFY = "/internal/audit/verify-chain"


def _payload(service: str, n: int) -> str:
    event = AuditEvent(
        service=service,
        action=f"{service}.thing.done",
        outcome=AuditOutcome.SUCCESS,
        request_id=None,
        metadata={"n": n},
    )
    return json.dumps(event.model_dump(mode="json"))


async def test_duplicate_event_is_acked_without_error(db: Database) -> None:
    handle = audit_handler(db, lambda: AT)
    payload = _payload("auth", 1)

    await handle(payload)
    await handle(payload)  # reentrega: nenhuma exceção, nenhuma linha nova


async def test_invalid_payload_is_poison_and_does_not_leak_values(db: Database) -> None:
    handle = audit_handler(db, lambda: AT)

    with pytest.raises(PoisonMessageError) as info:
        await handle(json.dumps({"service": "auth", "metadata": {"cpf": "123.456.789-09"}}))

    assert "123.456" not in str(info.value)


async def test_chain_stays_valid_after_500_events_from_3_producers(
    db: Database, client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    handle = audit_handler(db, lambda: AT)
    payloads = [_payload(s, i) for i in range(167) for s in ("auth", "payment", "capture")][:500]

    # Os três produtores intercalados, com reentrega de parte deles. A corrida entre consumidores
    # de verdade (réplicas) é coberta no MySQL: tests/mysql/test_consumer_mysql.py
    for p in payloads:
        await handle(p)
    for p in payloads[::10]:
        await handle(p)

    res = await client.get(VERIFY, headers=auth_headers)

    body: dict[str, Any] = res.json()
    assert res.status_code == 200
    assert body["valid"] is True, body
    assert body["checked"] == 500
