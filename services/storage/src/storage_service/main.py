"""App factory do serviço de Armazenamento e tradução dos erros de domínio para HTTP"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Final

import httpx
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from storage_service.adapters.monitoring_timeline import MonitoringTimeline
from storage_service.adapters.report import AuthReportProfile
from storage_service.adapters.s3_store import S3ObjectStore, s3_client
from storage_service.api import evidences, queries
from storage_service.config import Settings, get_settings
from storage_service.dependencies import get_session
from storage_service.domain import (
    EvidenceAlreadyStoredError,
    EvidenceNotFoundError,
    FileNotInEvidenceError,
    FileTooLargeError,
    HashMismatchError,
    IntegrityViolationError,
    InvalidEvidenceError,
    ObjectStoreUnavailableError,
    ReportProfileUnavailableError,
    StorageError,
    UnsupportedMediaTypeError,
)
from storage_service.models import OUTBOX
from storage_service.ports import Clock, ObjectStore, ReportProfile, Timeline, system_clock
from veriditi_common.audit import AuditLogger, HttpAuditLogger
from veriditi_common.db import Database
from veriditi_common.errors import error_body, install_error_handlers
from veriditi_common.health import build_health_router
from veriditi_common.logging import configure_logging
from veriditi_common.middleware import RequestContextMiddleware
from veriditi_common.outbox import compose_events
from veriditi_common.security import install_internal_auth

_STATUS: Final[dict[type[StorageError], int]] = {
    InvalidEvidenceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    HashMismatchError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedMediaTypeError: status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
    FileTooLargeError: status.HTTP_413_CONTENT_TOO_LARGE,
    EvidenceAlreadyStoredError: status.HTTP_409_CONFLICT,
    ObjectStoreUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    EvidenceNotFoundError: status.HTTP_404_NOT_FOUND,
    FileNotInEvidenceError: status.HTTP_404_NOT_FOUND,
    IntegrityViolationError: status.HTTP_409_CONFLICT,
    ReportProfileUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def create_app(
    settings: Settings | None = None,
    db: Database | None = None,
    audit_logger: AuditLogger | None = None,
    *,
    object_store: ObjectStore | None = None,
    clock: Clock | None = None,
    timeline: Timeline | None = None,
    report_profile: ReportProfile | None = None,
) -> FastAPI:
    """App factory: os testes injetam config, banco, auditoria, Object Storage e relógio"""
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
                service="storage",
                http_audit=HttpAuditLogger(app.state.http, resolved.monitoring_url, token),
                injected_audit=audit_logger,
            )
            stack.push_async_callback(events.stop)
            app.state.audit_logger = events.audit
            app.state.report_profile = report_profile or AuthReportProfile(
                app.state.http, resolved.auth_url, token
            )
            app.state.timeline = timeline or MonitoringTimeline(
                app.state.http, resolved.monitoring_url, token
            )
            if object_store is None:
                client = await stack.enter_async_context(
                    s3_client(
                        endpoint=resolved.storage_s3_endpoint,
                        region=resolved.storage_s3_region,
                        access_key=resolved.storage_s3_access_key,
                        secret_key=resolved.s3_secret_key,
                    )
                )
                app.state.object_store = S3ObjectStore(client, resolved.evidence_bucket)
            else:
                app.state.object_store = object_store
            yield

    app = FastAPI(title=f"{resolved.service_name} service", lifespan=lifespan)
    app.state.settings = resolved
    app.state.clock = clock or system_clock
    install_error_handlers(app)
    install_internal_auth(app, token)

    @app.exception_handler(StorageError)
    async def handle_storage_error(_request: Request, exc: StorageError) -> JSONResponse:
        return JSONResponse(
            status_code=_STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST),
            content=error_body(exc.code, exc.message),
        )

    app.include_router(build_health_router(get_session))
    app.include_router(evidences.router)
    app.include_router(queries.router)
    app.include_router(queries.verify_router)
    # Sem BodySizeLimitMiddleware: o corpo é o vídeo; o teto é por arquivo (MAX_EVIDENCE_FILE_BYTES)
    app.add_middleware(RequestContextMiddleware)
    return app
