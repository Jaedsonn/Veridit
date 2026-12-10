"""Devolve ao stream as mensagens da DLQ (make dlq-replay stream=events.audit)

Cada mensagem reenviada é apagada da DLQ; as demais ficam. Rode depois de corrigir a causa:
o consumidor é idempotente, então reenviar algo que já foi gravado é inofensivo.
"""

import argparse
import asyncio
import os
import sys

from redis.asyncio import Redis

DLQ_FIELDS_TO_DROP = ("error", "original_id", "deliveries")


async def replay(redis: Redis, stream: str, *, count: int) -> int:
    dlq = f"{stream}.dlq"
    resent = 0
    last = "-"
    while resent < count:
        batch = await redis.xrange(dlq, min=last, max="+", count=min(100, count - resent) + 1)
        if last != "-":
            batch = [m for m in batch if m[0] != last]
        if not batch:
            break
        for message_id, fields in batch[: count - resent]:
            original = {k: v for k, v in fields.items() if k not in DLQ_FIELDS_TO_DROP}
            await redis.xadd(stream, original)
            # Só apaga depois do XADD: uma queda no meio duplica (idempotente), nunca perde
            await redis.xdel(dlq, message_id)
            resent += 1
            last = message_id
    return resent


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("stream", choices=["events.audit", "events.notifications"])
    parser.add_argument("--count", type=int, default=1000, help="máximo de mensagens")
    parser.add_argument("--url", default=os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0"))
    args = parser.parse_args(argv)
    redis = Redis.from_url(args.url, decode_responses=True)
    try:
        resent = await replay(redis, args.stream, count=args.count)
        left = await redis.xlen(f"{args.stream}.dlq")
    finally:
        await redis.aclose()
    print(f"{args.stream}: {resent} reenviadas, {left} ainda na DLQ")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
