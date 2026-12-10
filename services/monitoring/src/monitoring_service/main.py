import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from fastapi import FastAPI

from monitoring_service.api import events
from monitoring_service.config import Settings, get_settings
from monitoring_service.consumer import build_audit_consumer
from monitoring_service.dependencies import get_session
from monitoring_service.ports import Clock, system_clock
from veriditi_common.db import Database
from veriditi_common.errors import install_error_handlers
from veriditi_common.health import build_health_router
from veriditi_common.logging import configure_logging, get_logger
from veriditi_common.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from veriditi_common.security import install_internal_auth
from veriditi_common.streams import consumer_name

log = get_logger(__name__)

# Folga sobre o metadata de 16 KiB para os demais campos e o escape do JSON
MAX_BODY_BYTES: Final = 64 * 1024


def create_app(
    settings: Settings | None = None,
    db: Database | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """App factory para os testes injetarem config, banco e relógio"""
    settings = settings or get_settings()
    configure_logging(settings.service_name, level=settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.db = db or Database(settings.database_url, echo=settings.debug)
        consumer_task: asyncio.Task[None] | None = None
        redis = None
        if settings.redis_url:
            from redis.asyncio import Redis

            redis = Redis.from_url(settings.redis_url, decode_responses=True)
            consumer = build_audit_consumer(
                redis, app.state.db, app.state.clock, consumer=consumer_name(settings.service_name)
            )
            consumer_task = asyncio.create_task(consumer.run(), name="monitoring-audit-consumer")
        else:
            log.warning("audit_consumer_disabled", reason="REDIS_URL não definido")
        try:
            yield
        finally:
            if consumer_task is not None:
                consumer_task.cancel()
                await asyncio.gather(consumer_task, return_exceptions=True)
            if redis is not None:
                await redis.aclose()
            await app.state.db.dispose()

    app = FastAPI(title=f"{settings.service_name} service", lifespan=lifespan)
    app.state.clock = clock or system_clock
    install_error_handlers(app)
    # Fail-fast: sem INTERNAL_API_TOKEN o serviço não sobe
    install_internal_auth(app, settings.internal_token)
    app.include_router(build_health_router(get_session))
    app.include_router(events.router)
    app.include_router(events.me_router)
    # Dentro do RequestContextMiddleware: o 413 também leva X-Request-ID e entra no log
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BODY_BYTES)
    app.add_middleware(RequestContextMiddleware)
    return app
