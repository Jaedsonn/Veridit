"""Consumidor de Redis Streams com grupo, reentrega e DLQ (ADR-031).

`XACK` só depois de o handler gravar. Mensagem que o handler recusa fica pendente e volta pelo
`XAUTOCLAIM` depois de `min_idle_ms`; passou de `max_deliveries` entregas, vai para
`<stream>.dlq` com o erro e é confirmada no original (`make dlq-replay` a devolve).
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final

from veriditi_common.logging import get_logger

log = get_logger(__name__)

DEFAULT_BLOCK_MS: Final = 5000
DEFAULT_COUNT: Final = 50
DEFAULT_MIN_IDLE_MS: Final = 60_000
DEFAULT_MAX_DELIVERIES: Final = 5
RECLAIM_EVERY_SECONDS: Final = 30.0


def dlq_name(stream: str) -> str:
    return f"{stream}.dlq"


class PoisonMessageError(Exception):
    """Mensagem que nunca vai ser aceita (ex.: payload inválido): vai direto para a DLQ"""


Handler = Callable[[str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ConsumerStats:
    processed: int = 0
    dead_lettered: int = 0
    failed: int = 0


class StreamConsumer:
    """Um consumidor de um grupo; `handler` recebe o `payload` (JSON em texto) e é idempotente"""

    def __init__(
        self,
        redis: Any,
        *,
        stream: str,
        group: str,
        consumer: str,
        handler: Handler,
        block_ms: int = DEFAULT_BLOCK_MS,
        count: int = DEFAULT_COUNT,
        min_idle_ms: int = DEFAULT_MIN_IDLE_MS,
        max_deliveries: int = DEFAULT_MAX_DELIVERIES,
    ) -> None:
        self._redis = redis
        self._stream = stream
        self._group = group
        self._consumer = consumer
        self._handler = handler
        self._block_ms = block_ms
        self._count = count
        self._min_idle_ms = min_idle_ms
        self._max_deliveries = max_deliveries

    async def ensure_group(self) -> None:
        """Idempotente: `BUSYGROUP` quer dizer que o grupo já existe"""
        try:
            await self._redis.xgroup_create(self._stream, self._group, id="0", mkstream=True)
        except Exception as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def _handle(self, message_id: str, fields: dict[str, str]) -> bool | None:
        """True: processada e confirmada; False: foi para a DLQ; None: falhou, fica pendente"""
        try:
            await self._handler(fields["payload"])
        except PoisonMessageError as exc:
            await self._dead_letter(message_id, fields, f"poison: {exc}", deliveries=1)
            return False
        except Exception as exc:
            log.warning(
                "stream_message_failed",
                stream=self._stream,
                message_id=message_id,
                error_type=type(exc).__name__,
            )
            return None
        await self._redis.xack(self._stream, self._group, message_id)
        return True

    async def _dead_letter(
        self, message_id: str, fields: dict[str, str], error: str, *, deliveries: int
    ) -> None:
        await self._redis.xadd(
            dlq_name(self._stream),
            {
                **fields,
                "error": error[:500],
                "original_id": message_id,
                "deliveries": str(deliveries),
            },
        )
        await self._redis.xack(self._stream, self._group, message_id)
        log.error(
            "stream_message_dead_lettered",
            stream=self._stream,
            message_id=message_id,
            event_id=fields.get("event_id"),
            deliveries=deliveries,
        )

    async def run_once(self) -> ConsumerStats:
        """Lê até `count` mensagens novas (bloqueia até `block_ms`) e as processa"""
        response = await self._redis.xreadgroup(
            self._group,
            self._consumer,
            {self._stream: ">"},
            count=self._count,
            block=self._block_ms,
        )
        return await self._process(response[0][1] if response else [])

    async def _process(self, messages: list[tuple[str, dict[str, str]]]) -> ConsumerStats:
        processed = dead = failed = 0
        for message_id, fields in messages:
            outcome = await self._handle(message_id, fields)
            if outcome is True:
                processed += 1
            elif outcome is False:
                dead += 1
            else:
                failed += 1
        return ConsumerStats(processed, dead, failed)

    async def reclaim_once(self) -> ConsumerStats:
        """Pega as pendentes paradas há mais de `min_idle_ms`: reprocessa ou manda para a DLQ"""
        _next, messages, *_ = await self._redis.xautoclaim(
            self._stream,
            self._group,
            self._consumer,
            min_idle_time=self._min_idle_ms,
            start_id="0-0",
            count=self._count,
        )
        processed = dead = failed = 0
        for message_id, fields in messages:
            if not fields:  # entrada apagada do stream (MAXLEN): só destrava a pendência
                await self._redis.xack(self._stream, self._group, message_id)
                continue
            pending = await self._redis.xpending_range(
                self._stream, self._group, min=message_id, max=message_id, count=1
            )
            deliveries = int(pending[0]["times_delivered"]) if pending else 1
            if deliveries > self._max_deliveries:
                await self._dead_letter(
                    message_id, fields, "entregas esgotadas", deliveries=deliveries
                )
                dead += 1
                continue
            outcome = await self._handle(message_id, fields)
            if outcome is True:
                processed += 1
            elif outcome is False:
                dead += 1
            else:
                failed += 1
        return ConsumerStats(processed, dead, failed)

    async def run(self, *, reclaim_every: float = RECLAIM_EVERY_SECONDS) -> None:
        """Laço do lifespan; cancelar a task encerra"""
        await self.ensure_group()
        loop = asyncio.get_running_loop()
        next_reclaim = loop.time() + reclaim_every
        while True:
            try:
                await self.run_once()
                if loop.time() >= next_reclaim:
                    next_reclaim = loop.time() + reclaim_every
                    await self.reclaim_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("stream_consumer_failed", stream=self._stream)
                await asyncio.sleep(1.0)


def consumer_name(service: str) -> str:
    """Único por processo: o grupo distribui as mensagens entre réplicas"""
    import os
    import socket

    return f"{service}-{socket.gethostname()}-{os.getpid()}"
