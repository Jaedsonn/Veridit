"""Relay, consumidor, redelivery e DLQ contra um Redis real (make redis-test, ADR-031)"""

import asyncio
import importlib.util
import json
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from redis.asyncio import Redis

from veriditi_common.audit import AuditEvent, AuditOutcome, InMemoryAuditLogger
from veriditi_common.db import Database, make_metadata
from veriditi_common.outbox import OutboxAuditLogger, OutboxRelay, OutboxWriter, outbox_table
from veriditi_common.streams import StreamConsumer, dlq_name

pytestmark = pytest.mark.redis

URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6390/0")
METADATA = make_metadata()
TABLE = outbox_table(METADATA, "demo")


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(URL, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


@pytest.fixture
async def db() -> AsyncIterator[Database]:
    database = Database("sqlite+aiosqlite:///:memory:")
    async with database.engine.begin() as conn:
        await conn.run_sync(METADATA.create_all)
    yield database
    await database.dispose()


def _consumer(redis: Redis, stream: str, handler, **options) -> StreamConsumer:  # type: ignore[no-untyped-def]
    return StreamConsumer(
        redis,
        stream=stream,
        group="g",
        consumer=f"c-{uuid.uuid4().hex[:6]}",
        handler=handler,
        block_ms=50,
        **options,
    )


async def _add(redis: Redis, stream: str, n: int = 1) -> None:
    for i in range(n):
        await redis.xadd(stream, {"event_id": str(uuid.uuid4()), "payload": json.dumps({"i": i})})


async def test_processed_messages_are_acked(redis: Redis) -> None:
    seen: list[str] = []

    async def handler(payload: str) -> None:
        seen.append(payload)

    consumer = _consumer(redis, "s", handler)
    await consumer.ensure_group()
    await consumer.ensure_group()  # idempotente
    await _add(redis, "s", 3)

    stats = await consumer.run_once()

    assert stats.processed == 3
    assert len(seen) == 3
    assert (await redis.xpending("s", "g"))["pending"] == 0


async def test_failed_message_is_redelivered_after_it_goes_idle(redis: Redis) -> None:
    calls = 0

    async def handler(payload: str) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("banco fora")

    consumer = _consumer(redis, "s", handler, min_idle_ms=0)
    await consumer.ensure_group()
    await _add(redis, "s")

    first = await consumer.run_once()
    assert (first.processed, first.failed) == (0, 1)
    assert (await redis.xpending("s", "g"))["pending"] == 1

    second = await consumer.reclaim_once()

    assert second.processed == 1
    assert (await redis.xpending("s", "g"))["pending"] == 0


async def test_message_goes_to_the_dlq_after_too_many_deliveries(redis: Redis) -> None:
    async def handler(payload: str) -> None:
        raise RuntimeError("sempre falha")

    consumer = _consumer(redis, "s", handler, min_idle_ms=0, max_deliveries=5)
    await consumer.ensure_group()
    await _add(redis, "s")
    await consumer.run_once()  # 1ª entrega
    for _ in range(4):  # 2ª a 5ª
        stats = await consumer.reclaim_once()
        assert stats.dead_lettered == 0
    assert await redis.xlen(dlq_name("s")) == 0

    final = await consumer.reclaim_once()  # 6ª tentativa

    assert final.dead_lettered == 1
    [(_, fields)] = await redis.xrange(dlq_name("s"))
    assert fields["error"]
    assert fields["original_id"]
    assert (await redis.xpending("s", "g"))["pending"] == 0


async def test_relay_to_consumer_end_to_end_and_duplicates_are_harmless(
    redis: Redis, db: Database
) -> None:
    logger = OutboxAuditLogger(db, OutboxWriter(TABLE), InMemoryAuditLogger())
    event = AuditEvent(service="demo", action="demo.x.y", outcome=AuditOutcome.SUCCESS)
    await logger.record(event)
    await OutboxRelay(db, TABLE, redis).run_once()
    # Duplicata: o mesmo evento publicado de novo (relay caiu entre o XADD e o UPDATE)
    await redis.xadd(
        "events.audit", {"event_id": str(event.event_id), "payload": event.model_dump_json()}
    )
    ingested: set[str] = set()

    async def handler(payload: str) -> None:
        ingested.add(json.loads(payload)["event_id"])  # idempotente, como o IngestAuditEvent

    consumer = _consumer(redis, "events.audit", handler)
    await consumer.ensure_group()
    await consumer.run_once()

    assert ingested == {str(event.event_id)}
    assert (await redis.xpending("events.audit", "g"))["pending"] == 0


async def test_two_relay_replicas_never_publish_the_same_row(redis: Redis, db: Database) -> None:
    # SQLite não tem SKIP LOCKED: a exclusão entre réplicas vale no MySQL (tests/mysql dos
    # serviços). Aqui, duas réplicas em sequência não republicam o que já foi marcado.
    logger = OutboxAuditLogger(db, OutboxWriter(TABLE), InMemoryAuditLogger())
    for i in range(5):
        await logger.record(
            AuditEvent(service="demo", action=f"demo.x.s{i}", outcome=AuditOutcome.SUCCESS)
        )
    a, b = OutboxRelay(db, TABLE, redis), OutboxRelay(db, TABLE, redis)

    first = await a.run_once()
    second = await b.run_once()

    assert (first.published, second.published) == (5, 0)
    assert await redis.xlen("events.audit") == 5


def _load_replay():  # type: ignore[no-untyped-def]
    path = Path(__file__).resolve().parents[4] / "scripts" / "dlq_replay.py"
    spec = importlib.util.spec_from_file_location("dlq_replay", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_dlq_replay_moves_only_the_resent_messages(redis: Redis) -> None:
    for i in range(3):
        await redis.xadd(
            "events.audit.dlq",
            {
                "event_id": f"e{i}",
                "payload": "{}",
                "error": "x",
                "original_id": "1-0",
                "deliveries": "6",
            },
        )

    resent = await _load_replay().replay(redis, "events.audit", count=2)

    assert resent == 2
    assert await redis.xlen("events.audit.dlq") == 1
    back = await redis.xrange("events.audit")
    assert [f["event_id"] for _, f in back] == ["e0", "e1"]
    assert set(back[0][1]) == {"event_id", "payload"}  # sem os campos da DLQ


async def test_consumer_loop_runs_and_stops(redis: Redis) -> None:
    done = asyncio.Event()

    async def handler(payload: str) -> None:
        done.set()

    consumer = _consumer(redis, "s", handler)
    task = asyncio.create_task(consumer.run())
    await asyncio.sleep(0.1)
    await _add(redis, "s")
    await asyncio.wait_for(done.wait(), 3)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
