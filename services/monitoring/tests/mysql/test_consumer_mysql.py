"""Consumidor do stream (ADR-031) contra MySQL real: réplicas concorrentes, uma cadeia só"""

import asyncio
import json
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config

from monitoring_service.consumer import audit_handler
from veriditi_common.audit import AuditEvent, AuditOutcome
from veriditi_common.db import Database

from .test_hash_chain_mysql import (  # noqa: F401
    _settings,
    _verify,
    _with_client,
    alembic_cfg,  # noqa: F401
)

pytestmark = pytest.mark.mysql


def _payload(service: str, n: int) -> str:
    event = AuditEvent(
        service=service,
        action=f"{service}.thing.done",
        outcome=AuditOutcome.SUCCESS,
        request_id=None,
        metadata={"n": n},
    )
    return json.dumps(event.model_dump(mode="json"))


def test_500_events_from_3_producers_through_concurrent_consumers(alembic_cfg: Config) -> None:  # noqa: F811
    command.upgrade(alembic_cfg, "head")
    payloads = [_payload(s, i) for i in range(167) for s in ("auth", "payment", "capture")][:500]

    async def scenario(client: object) -> dict[str, object]:
        db = Database(_settings().database_url)
        try:
            handle = audit_handler(db, lambda: datetime.now(UTC))

            async def replica(batch: list[str]) -> None:
                for p in batch:
                    await handle(p)

            # 4 réplicas do consumidor + reentrega de uma parte
            await asyncio.gather(*(replica(payloads[i::4]) for i in range(4)))
            await asyncio.gather(*(replica(payloads[i::40]) for i in range(4)))
        finally:
            await db.dispose()
        return await _verify(client)  # type: ignore[arg-type]

    result = asyncio.run(_with_client(scenario))

    assert (result["valid"], result["checked"]) == (True, 500)
