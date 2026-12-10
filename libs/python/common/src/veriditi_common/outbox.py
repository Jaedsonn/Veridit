"""Outbox transacional (ADR-031): o evento é gravado no banco do produtor e um relay o publica.

Substitui o envio HTTP fire-and-forget (ADR-016): se o monitoring ou o notification estiverem
fora, o evento espera na tabela `<serviço>_outbox` em vez de ir só para o log.

Garantia: *pelo menos uma vez*. O relay pode publicar duas vezes depois de uma queda; os
consumidores deduplicam (`event_id` no monitoring, `idempotency_key` no notification).

Onde o evento é gravado (D3): numa transação própria e curta, logo depois da regra de negócio
(`OutboxAuditLogger`, `OutboxNotifier`), e, para os eventos de dinheiro do payment, na MESMA
transação do negócio, com `OutboxWriter.add` na sessão do caso de uso.
"""

import asyncio
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

import sqlalchemy as sa
from sqlalchemy import MetaData, Table, delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from veriditi_common.audit import AuditEvent, AuditLogger
from veriditi_common.db import Database
from veriditi_common.db_types import BigIntPK, UTCDateTime, UtcNow, ascii_string, utcnow
from veriditi_common.logging import get_logger
from veriditi_common.notifications import NotificationRequest, Notifier

log = get_logger(__name__)

AUDIT_STREAM: Final = "events.audit"
NOTIFICATION_STREAM: Final = "events.notifications"

RELAY_BATCH: Final = 100
# Passou disto sem publicar: o relay do produtor está parado ou o Redis, fora (risco da Fase 3)
STALE_AFTER: Final = timedelta(minutes=5)
RETENTION: Final = timedelta(days=7)
STREAM_MAXLEN: Final = 100_000
CLEANUP_BATCH: Final = 1000


def outbox_table(metadata: MetaData, service: str) -> Table:
    """`<serviço>_outbox`: uma por produtor, no banco do próprio serviço (docs/banco-de-dados.md)"""
    return Table(
        f"{service}_outbox",
        metadata,
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("event_id", ascii_string(36, fixed=True), nullable=False, unique=True),
        sa.Column("stream", ascii_string(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False, server_default=UtcNow()),
        sa.Column("published_at", UTCDateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Index(None, "published_at", "id"),
    )


class OutboxWriter:
    """Grava uma linha na outbox usando a sessão de quem chama (a transação é dele)"""

    def __init__(self, table: Table) -> None:
        self.table = table

    async def add(
        self, session: AsyncSession, stream: str, event_id: uuid.UUID, payload: Mapping[str, Any]
    ) -> None:
        await session.execute(
            insert(self.table).values(
                event_id=str(event_id), stream=stream, payload=dict(payload), created_at=utcnow()
            )
        )

    async def add_audit(self, session: AsyncSession, event: AuditEvent) -> None:
        await self.add(session, AUDIT_STREAM, event.event_id, event.model_dump(mode="json"))


class OutboxAuditLogger:
    """Transação própria e curta, dentro do pedido (sem adiar): é o que fecha a janela de perda.

    Se o banco falhar, cai no logger de fallback (HTTP): nunca perde em silêncio.
    """

    # O `get_audit_logger` não adia este logger para depois da resposta
    defers: Final = False

    def __init__(self, db: Database, writer: OutboxWriter, fallback: AuditLogger) -> None:
        self._db = db
        self._writer = writer
        self._fallback = fallback

    async def record(self, event: AuditEvent) -> None:
        try:
            async with self._db.session_factory() as session:
                await self._writer.add_audit(session, event)
                await session.commit()
        except Exception as exc:
            log.error("outbox_write_failed", kind="audit", error_type=type(exc).__name__)
            await self._fallback.record(event)


class OutboxNotifier:
    """Mesma ideia para e-mails; o `data` (códigos, links) fica só na tabela do próprio serviço"""

    defers: Final = False

    def __init__(self, db: Database, writer: OutboxWriter, fallback: Notifier) -> None:
        self._db = db
        self._writer = writer
        self._fallback = fallback

    async def send(self, request: NotificationRequest) -> None:
        try:
            async with self._db.session_factory() as session:
                await self._writer.add(
                    session,
                    NOTIFICATION_STREAM,
                    uuid.uuid4(),
                    request.model_dump(mode="json"),
                )
                await session.commit()
        except Exception as exc:
            log.error("outbox_write_failed", kind="notification", error_type=type(exc).__name__)
            await self._fallback.send(request)


class StreamPublisher(Protocol):
    """O que o relay usa do Redis (`redis.asyncio.Redis` satisfaz)"""

    async def xadd(
        self,
        name: str,
        fields: Mapping[str, str],
        *,
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> Any: ...


@dataclass(frozen=True, slots=True)
class RelayStats:
    published: int
    failed: int


class OutboxRelay:
    """Publica as linhas pendentes da outbox no Redis Streams, na ordem do `id`.

    `FOR UPDATE SKIP LOCKED`: várias réplicas do produtor rodam relays sem publicar a mesma
    linha ao mesmo tempo. Publicar duas vezes depois de uma queda é aceitável: o consumidor
    é idempotente.
    """

    def __init__(
        self,
        db: Database,
        table: Table,
        redis: StreamPublisher,
        *,
        batch: int = RELAY_BATCH,
        maxlen: int = STREAM_MAXLEN,
    ) -> None:
        self._db = db
        self._table = table
        self._redis = redis
        self._batch = batch
        self._maxlen = maxlen

    async def run_once(self) -> RelayStats:
        t = self._table
        published: list[int] = []
        failed = 0
        async with self._db.session_factory() as session:
            rows = (
                await session.execute(
                    select(t.c.id, t.c.event_id, t.c.stream, t.c.payload)
                    .where(t.c.published_at.is_(None))
                    .order_by(t.c.id)
                    .limit(self._batch)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for row in rows:
                try:
                    await self._redis.xadd(
                        row.stream,
                        {"event_id": row.event_id, "payload": json.dumps(row.payload)},
                        maxlen=self._maxlen,
                        approximate=True,
                    )
                except Exception as exc:
                    # Para na primeira falha: a ordem importa e o Redis provavelmente está fora
                    failed = 1
                    log.warning(
                        "outbox_publish_failed", row_id=row.id, error_type=type(exc).__name__
                    )
                    await session.execute(
                        update(t).where(t.c.id == row.id).values(attempts=t.c.attempts + 1)
                    )
                    break
                published.append(row.id)
            if published:
                await session.execute(
                    update(t).where(t.c.id.in_(published)).values(published_at=utcnow())
                )
            await session.commit()
        return RelayStats(published=len(published), failed=failed)

    async def oldest_pending_age(self) -> timedelta | None:
        t = self._table
        async with self._db.session_factory() as session:
            oldest = await session.scalar(
                select(func.min(t.c.created_at)).where(t.c.published_at.is_(None))
            )
        if oldest is None:
            return None
        return datetime.now(UTC) - oldest

    async def cleanup(self, *, older_than: timedelta = RETENTION) -> int:
        """Apaga publicadas há mais de `older_than`, em lotes (o payload do e-mail não fica)"""
        t = self._table
        cutoff = utcnow() - older_than
        total = 0
        while True:
            async with self._db.session_factory() as session:
                ids = (
                    await session.scalars(
                        select(t.c.id)
                        .where(t.c.published_at.is_not(None), t.c.published_at < cutoff)
                        .order_by(t.c.id)
                        .limit(CLEANUP_BATCH)
                    )
                ).all()
                if not ids:
                    return total
                await session.execute(delete(t).where(t.c.id.in_(ids)))
                await session.commit()
            total += len(ids)

    async def run(
        self,
        *,
        interval: float = 1.0,
        cleanup_every: float = 600.0,
        alarm_every: float = 30.0,
    ) -> None:
        """Laço do lifespan: publica a cada `interval`; cancelar a task encerra"""
        loop = asyncio.get_running_loop()
        next_cleanup = next_alarm = loop.time()
        while True:
            try:
                await self.run_once()
                now = loop.time()
                if now >= next_alarm:
                    next_alarm = now + alarm_every
                    age = await self.oldest_pending_age()
                    if age is not None and age > STALE_AFTER:
                        log.error("outbox_stale", oldest_pending_seconds=int(age.total_seconds()))
                if now >= next_cleanup:
                    next_cleanup = now + cleanup_every
                    await self.cleanup()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("outbox_relay_failed")
            await asyncio.sleep(interval)


class OutboxRuntime:
    """Liga a outbox de um produtor no lifespan: loggers, relay em segundo plano e o Redis.

    `start` falha na partida sem `redis_url`: com a outbox e sem relay, os eventos ficariam
    parados na tabela (o risco que o alarme `outbox_stale` também cobre).
    """

    def __init__(
        self,
        *,
        writer: OutboxWriter,
        audit: OutboxAuditLogger,
        notifier: OutboxNotifier | None,
        relay: OutboxRelay,
        redis: Any,
    ) -> None:
        self.writer = writer
        self.audit = audit
        self.notifier = notifier
        self.relay = relay
        self._redis = redis
        self._task: asyncio.Task[None] | None = None

    @classmethod
    def start(
        cls,
        *,
        db: Database,
        table: Table,
        redis_url: str | None,
        http_audit: AuditLogger,
        http_notifier: Notifier | None = None,
        interval: float = 1.0,
        service: str = "outbox",
    ) -> "OutboxRuntime":
        if not redis_url:
            raise RuntimeError("EVENTS_TRANSPORT=outbox exige REDIS_URL (o relay publica no Redis)")
        from redis.asyncio import Redis

        redis = Redis.from_url(redis_url, decode_responses=True)
        writer = OutboxWriter(table)
        runtime = cls(
            writer=writer,
            audit=OutboxAuditLogger(db, writer, http_audit),
            notifier=OutboxNotifier(db, writer, http_notifier) if http_notifier else None,
            relay=OutboxRelay(db, table, redis),
            redis=redis,
        )
        runtime._task = asyncio.create_task(
            runtime.relay.run(interval=interval), name=f"{service}-outbox-relay"
        )
        return runtime

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        await self._redis.aclose()


@dataclass(frozen=True, slots=True)
class EventsComposition:
    audit: AuditLogger
    notifier: Notifier | None
    runtime: OutboxRuntime | None

    async def stop(self) -> None:
        if self.runtime is not None:
            await self.runtime.stop()


def compose_events(
    *,
    transport: str,
    redis_url: str | None,
    db: Database,
    table: Table,
    service: str,
    http_audit: AuditLogger,
    http_notifier: Notifier | None = None,
    injected_audit: AuditLogger | None = None,
    injected_notifier: Notifier | None = None,
) -> EventsComposition:
    """Escolhe, no lifespan do produtor, entre a outbox e o HTTP da ADR-016 (`EVENTS_TRANSPORT`).

    Logger injetado (testes) vale como está e não liga o relay.
    """
    if transport == "outbox" and injected_audit is None:
        runtime = OutboxRuntime.start(
            db=db,
            table=table,
            redis_url=redis_url,
            http_audit=http_audit,
            http_notifier=http_notifier,
            service=service,
        )
        return EventsComposition(
            audit=runtime.audit,
            notifier=injected_notifier or runtime.notifier,
            runtime=runtime,
        )
    return EventsComposition(
        audit=injected_audit or http_audit,
        notifier=injected_notifier or http_notifier,
        runtime=None,
    )
