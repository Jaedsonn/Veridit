"""App factory da API de captura e tradução dos erros de domínio para HTTP"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Final

import httpx
from arq import create_pool
from arq.connections import RedisSettings
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from capture_service.adapters.arq_queue import ArqCaptureQueue
from capture_service.adapters.payment_client import HttpCredits
from capture_service.adapters.sqlalchemy_repo import InvalidCursorError
from capture_service.adapters.url_guard import DnsUrlGuard
from capture_service.api import captures, interactive
from capture_service.config import Settings, get_settings
from capture_service.dependencies import get_session
from capture_service.domain import (
    BlockedUrlError,
    CaptureError,
    CaptureNotFoundError,
    DependencyUnavailableError,
    IdempotencyKeyReusedError,
    InsufficientCreditsError,
)
from capture_service.models import OUTBOX
from capture_service.ports import CaptureQueue, Clock, Credits, UrlGuard, system_clock
from veriditi_common.audit import AuditLogger, HttpAuditLogger
from veriditi_common.db import Database
from veriditi_common.errors import error_body, install_error_handlers
from veriditi_common.health import build_health_router
from veriditi_common.interactive_capture import MAX_INTERACTIVE_BODY_BYTES
from veriditi_common.logging import configure_logging
from veriditi_common.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from veriditi_common.outbox import compose_events
from veriditi_common.security import install_internal_auth

MAX_BODY_BYTES: Final = 16 * 1024

_STATUS: Final[dict[type[CaptureError], int]] = {
    BlockedUrlError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidCursorError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InsufficientCreditsError: status.HTTP_402_PAYMENT_REQUIRED,
    CaptureNotFoundError: status.HTTP_404_NOT_FOUND,
    IdempotencyKeyReusedError: status.HTTP_409_CONFLICT,
    DependencyUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def create_app(
    settings: Settings | None = None,
    db: Database | None = None,
    audit_logger: AuditLogger | None = None,
    *,
    credits: Credits | None = None,
    queue: CaptureQueue | None = None,
    url_guard: UrlGuard | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """App factory: os testes injetam banco, auditoria, carteira, fila e a checagem de URL"""
    resolved = settings or get_settings()
    configure_logging(resolved.service_name, level=resolved.log_level)
    token = resolved.internal_token

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            app.state.db = db or Database(resolved.database_url, echo=resolved.debug)
            stack.push_async_callback(app.state.db.dispose)
            app.state.http = await stack.enter_async_context(httpx.AsyncClient())
            events = compose_events(
                transport=resolved.events_transport,
                redis_url=resolved.redis_url,
                db=app.state.db,
                table=OUTBOX,
                service="capture",
                http_audit=HttpAuditLogger(app.state.http, resolved.monitoring_url, token),
                injected_audit=audit_logger,
            )
            stack.push_async_callback(events.stop)
            app.state.audit_logger = events.audit
            app.state.credits = credits or HttpCredits(app.state.http, resolved.payment_url, token)
            if queue is None:
                # O compose só sobe a API com o Redis saudável; se ele cair depois, o pedido
                # responde 503 e os créditos voltam
                pool = await create_pool(RedisSettings.from_dsn(resolved.redis_url))
                stack.push_async_callback(pool.aclose)
                app.state.queue = ArqCaptureQueue(pool)
            else:
                app.state.queue = queue
            yield

    app = FastAPI(title=f"{resolved.service_name} service", lifespan=lifespan)
    app.state.settings = resolved
    app.state.clock = clock or system_clock
    app.state.url_guard = url_guard or DnsUrlGuard()
    install_error_handlers(app)
    install_internal_auth(app, token)

    @app.exception_handler(CaptureError)
    async def handle_capture_error(_request: Request, exc: CaptureError) -> JSONResponse:
        return JSONResponse(
            status_code=_STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST),
            content=error_body(exc.code, exc.message),
        )

    app.include_router(build_health_router(get_session))
    app.include_router(captures.router)
    app.include_router(interactive.router)
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=MAX_BODY_BYTES,
        path_limits={"/captures/interactive": MAX_INTERACTIVE_BODY_BYTES},
    )
    app.add_middleware(RequestContextMiddleware)
    return app
