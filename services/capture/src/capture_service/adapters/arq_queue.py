"""Fila capture:jobs no Redis com arq (#40): o job leva o id, o e-mail do aviso e o tenant"""

import uuid
from typing import Final

from arq.connections import ArqRedis
from redis.exceptions import RedisError

from capture_service.domain import DependencyUnavailableError

QUEUE_NAME: Final = "capture:jobs"
JOB_FUNCTION: Final = "process_capture"


class ArqCaptureQueue:
    def __init__(self, redis: ArqRedis) -> None:
        self._redis = redis

    async def enqueue(
        self, capture_id: uuid.UUID, *, tenant_id: int, notify_email: str | None
    ) -> None:
        try:
            # _job_id: o mesmo capture_id nunca vira dois jobs
            await self._redis.enqueue_job(
                JOB_FUNCTION,
                str(capture_id),
                notify_email,
                # O worker estorna na carteira do tenant da requisição; a captura só ganha a coluna
                # na #109, então o tenant viaja no job
                tenant_id,
                _job_id=f"capture:{capture_id}",
                _queue_name=QUEUE_NAME,
            )
        except (RedisError, OSError) as exc:
            raise DependencyUnavailableError() from exc
