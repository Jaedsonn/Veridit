"""Outbox (ADR-031): escrita, relay em ordem, falha do Redis, limpeza e queda para o fallback"""

import json
import uuid
from collections.abc import AsyncIterator, Mapping
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from starlette.requests import Request

from veriditi_common.audit import (
    AuditEvent,
    AuditOutcome,
    InMemoryAuditLogger,
    get_audit_logger,
)
from veriditi_common.db import Database, make_metadata
from veriditi_common.db_types import utcnow
from veriditi_common.notifications import InMemoryNotifier, NotificationRequest, get_notifier
from veriditi_common.outbox import (
    AUDIT_STREAM,
    NOTIFICATION_STREAM,
    OutboxAuditLogger,
    OutboxNotifier,
    OutboxRelay,
    OutboxWriter,
    outbox_table,
)

METADATA = make_metadata()
TABLE = outbox_table(METADATA, "demo")


class FakeRedis:
    def __init__(self) -> None:
        self.entries: list[tuple[str, dict[str, str]]] = []
        self.down = False
        self.fail_on: int | None = None

    async def xadd(
        self,
        name: str,
        fields: Mapping[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        if self.down or (self.fail_on is not None and len(self.entries) == self.fail_on):
            raise ConnectionError("redis fora")
        self.entries.append((name, dict(fields)))
        return f"{len(self.entries)}-0"


@pytest.fixture
async def db() -> AsyncIterator[Database]:
    database = Database("sqlite+aiosqlite:///:memory:")
    async with database.engine.begin() as conn:
        await conn.run_sync(METADATA.create_all)
    yield database
    await database.dispose()


def _event(action: str = "demo.thing.done") -> AuditEvent:
    return AuditEvent(service="demo", action=action, outcome=AuditOutcome.SUCCESS)


async def _rows(db: Database) -> list[Any]:
    async with db.session_factory() as session:
        return list((await session.execute(sa.select(TABLE).order_by(TABLE.c.id))).all())


def _audit(db: Database, fallback: InMemoryAuditLogger | None = None) -> OutboxAuditLogger:
    return OutboxAuditLogger(db, OutboxWriter(TABLE), fallback or InMemoryAuditLogger())


async def test_audit_logger_writes_the_event_to_the_outbox(db: Database) -> None:
    event = _event()

    await _audit(db).record(event)

    [row] = await _rows(db)
    assert (row.event_id, row.stream, row.published_at, row.attempts) == (
        str(event.event_id),
        AUDIT_STREAM,
        None,
        0,
    )
    assert row.payload == event.model_dump(mode="json")


async def test_notifier_writes_the_request_to_the_outbox(db: Database) -> None:
    request = NotificationRequest(
        idempotency_key="k-1", template="welcome", to="ana@example.com", data={"name": "Ana"}
    )

    await OutboxNotifier(db, OutboxWriter(TABLE), InMemoryNotifier()).send(request)

    [row] = await _rows(db)
    assert row.stream == NOTIFICATION_STREAM
    assert row.payload["idempotency_key"] == "k-1"
    assert row.payload["to"] == "ana@example.com"


async def test_database_failure_falls_back_instead_of_losing_the_event() -> None:
    broken = Database("sqlite+aiosqlite:///:memory:")  # sem a tabela
    fallback = InMemoryAuditLogger()
    try:
        await _audit(broken, fallback).record(_event())
    finally:
        await broken.dispose()

    assert fallback.actions() == ["demo.thing.done"]


async def test_relay_publishes_in_order_and_marks_the_rows(db: Database) -> None:
    logger = _audit(db)
    events = [_event(f"demo.thing.step{c}") for c in "abc"]
    for event in events:
        await logger.record(event)
    redis = FakeRedis()
    relay = OutboxRelay(db, TABLE, redis)

    stats = await relay.run_once()

    assert (stats.published, stats.failed) == (3, 0)
    assert [fields["event_id"] for _, fields in redis.entries] == [str(e.event_id) for e in events]
    assert json.loads(redis.entries[0][1]["payload"])["action"] == "demo.thing.stepa"
    assert all(row.published_at is not None for row in await _rows(db))
    assert (await relay.run_once()).published == 0


async def test_redis_down_keeps_the_rows_and_a_later_run_delivers_everything(
    db: Database,
) -> None:
    logger = _audit(db)
    for c in "ab":
        await logger.record(_event(f"demo.thing.step{c}"))
    redis = FakeRedis()
    redis.down = True
    relay = OutboxRelay(db, TABLE, redis)

    stats = await relay.run_once()

    assert (stats.published, stats.failed) == (0, 1)
    rows = await _rows(db)
    assert [r.published_at for r in rows] == [None, None]
    assert rows[0].attempts == 1

    redis.down = False
    assert (await relay.run_once()).published == 2


async def test_a_failure_in_the_middle_keeps_the_order_for_the_rest(db: Database) -> None:
    logger = _audit(db)
    for c in "abc":
        await logger.record(_event(f"demo.thing.step{c}"))
    redis = FakeRedis()
    redis.fail_on = 1  # a 2ª publicação falha
    relay = OutboxRelay(db, TABLE, redis)

    stats = await relay.run_once()

    assert (stats.published, stats.failed) == (1, 1)
    redis.fail_on = None
    await relay.run_once()
    actions = [json.loads(f["payload"])["action"] for _, f in redis.entries]
    assert actions == ["demo.thing.stepa", "demo.thing.stepb", "demo.thing.stepc"]


async def test_cleanup_deletes_only_old_published_rows(db: Database) -> None:
    logger = _audit(db)
    for c in "abc":
        await logger.record(_event(f"demo.thing.step{c}"))
    relay = OutboxRelay(db, TABLE, FakeRedis(), batch=2)
    await relay.run_once()  # publica a e b; c fica pendente
    async with db.session_factory() as session:
        old = utcnow() - timedelta(days=8)
        await session.execute(sa.update(TABLE).where(TABLE.c.id == 1).values(published_at=old))
        await session.commit()

    deleted = await relay.cleanup()

    assert deleted == 1
    remaining = await _rows(db)
    assert [json.loads(json.dumps(r.payload))["action"] for r in remaining] == [
        "demo.thing.stepb",
        "demo.thing.stepc",
    ]


async def test_oldest_pending_age(db: Database) -> None:
    relay = OutboxRelay(db, TABLE, FakeRedis())
    assert await relay.oldest_pending_age() is None
    await _audit(db).record(_event())
    age = await relay.oldest_pending_age()
    assert age is not None
    assert age < timedelta(seconds=5)


async def test_event_id_is_unique_per_outbox(db: Database) -> None:
    writer = OutboxWriter(TABLE)
    event_id = uuid.uuid4()
    async with db.session_factory() as session:
        await writer.add(session, AUDIT_STREAM, event_id, {"a": 1})
        await session.commit()
    async with db.session_factory() as session:
        with pytest.raises(sa.exc.IntegrityError):
            await writer.add(session, AUDIT_STREAM, event_id, {"a": 2})
            await session.commit()


def _request(app: FastAPI) -> Request:
    return Request({"type": "http", "app": app, "headers": [], "state": {}})


async def test_outbox_loggers_are_not_deferred_after_the_response(db: Database) -> None:
    app = FastAPI()
    app.state.audit_logger = _audit(db)
    app.state.notifier = OutboxNotifier(db, OutboxWriter(TABLE), InMemoryNotifier())
    # Sem o RequestContextMiddleware, um logger adiado levantaria: o outbox é devolvido direto
    assert get_audit_logger(_request(app)) is app.state.audit_logger
    assert get_notifier(_request(app)) is app.state.notifier
