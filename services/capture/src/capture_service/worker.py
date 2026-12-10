"""capture-worker (#29): consome capture:jobs com arq; o mesmo código da API, outro entrypoint

Uso: `arq capture_service.worker.WorkerSettings`. Com o worker parado, os jobs esperam no
Redis e a API segue aceitando pedidos (a captura fica `queued`).
"""

import uuid
from typing import Any, ClassVar

import httpx
from arq import Retry
from arq.connections import RedisSettings
from arq.worker import func

from capture_service.adapters.arq_queue import JOB_FUNCTION, QUEUE_NAME
from capture_service.adapters.payment_client import HttpCredits
from capture_service.adapters.sqlalchemy_repo import SqlAlchemyCaptureRepository
from capture_service.adapters.storage_client import HttpEvidenceStore
from capture_service.adapters.url_guard import DnsUrlGuard
from capture_service.config import get_settings
from capture_service.domain import CaptureType
from capture_service.ports import system_clock
from capture_service.strategies import build_registry
from capture_service.strategies.browser import BrowserProvider
from capture_service.use_cases.captures import ProcessCapture, RetryLater
from veriditi_common.audit import HttpAuditLogger
from veriditi_common.db import Database
from veriditi_common.logging import configure_logging
from veriditi_common.notifications import HttpNotifier

settings = get_settings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(f"{settings.service_name}-worker", level=settings.log_level)
    token = settings.internal_token
    http = httpx.AsyncClient()
    ctx["http"] = http
    ctx["db"] = Database(settings.database_url)
    # Um Chromium por worker, aberto na 1ª captura; um contexto novo por captura
    ctx["browsers"] = BrowserProvider()
    ctx["registry"] = build_registry(
        ctx["browsers"],
        egress_ip=settings.capture_egress_ip,
        max_video_mb=settings.max_video_mb,
    )
    ctx["credits"] = HttpCredits(http, settings.payment_url, token)
    ctx["store"] = HttpEvidenceStore(http, settings.storage_url, token)
    ctx["notifier"] = HttpNotifier(http, settings.notification_url, token)
    ctx["audit"] = HttpAuditLogger(http, settings.monitoring_url, token)
    ctx["guard"] = DnsUrlGuard()


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["browsers"].close()
    await ctx["http"].aclose()
    await ctx["db"].dispose()


async def process_capture(
    ctx: dict[str, Any],
    capture_id: str,
    notify_email: str | None,
    tenant_id: int | None = None,
) -> None:
    """`tenant_id` None: job enfileirado antes do #108, da conta pessoal (tenant = usuário)"""
    db: Database = ctx["db"]
    async for session in db.session():
        use_case = ProcessCapture(
            SqlAlchemyCaptureRepository(session),
            ctx["registry"],
            ctx["store"],
            ctx["credits"],
            ctx["guard"],
            ctx["notifier"],
            ctx["audit"],
            system_clock,
            timeouts={
                CaptureType.SCREENSHOT: settings.screenshot_timeout_seconds,
                CaptureType.VIDEO: settings.video_timeout_seconds,
            },
        )
        try:
            await use_case.execute(
                uuid.UUID(capture_id),
                attempt=int(ctx.get("job_try", 1)),
                max_tries=settings.capture_max_tries,
                notify_email=notify_email,
                tenant_id=tenant_id,
            )
        except RetryLater:
            raise Retry(defer=settings.capture_retry_delay_seconds) from None


class WorkerSettings:
    functions: ClassVar = [
        # O teto do arq é a rede de segurança; o tempo de cada tipo é o asyncio.wait_for
        func(  # type: ignore[arg-type]
            process_capture,
            name=JOB_FUNCTION,
            timeout=settings.video_timeout_seconds + 120,
            max_tries=settings.capture_max_tries,
        )
    ]
    on_startup = startup
    on_shutdown = shutdown
    queue_name = QUEUE_NAME
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = settings.capture_concurrency
