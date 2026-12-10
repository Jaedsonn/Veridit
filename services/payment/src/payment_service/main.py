"""App factory do serviço de Pagamento e tradução dos erros de domínio para HTTP"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

import httpx
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from payment_service.adapters.mercadopago_provider import MercadoPagoProvider
from payment_service.adapters.qr import SegnoQrRenderer
from payment_service.adapters.sandbox_provider import SandboxPixProvider
from payment_service.api import credits, internal_credits, orders, packages, webhooks
from payment_service.config import Settings, get_settings
from payment_service.dependencies import get_session
from payment_service.domain import (
    DebitNotFoundError,
    IdempotencyKeyReusedError,
    InsufficientCreditsError,
    LedgerReferenceConflictError,
    OrderNotFoundError,
    OrderNotPayableError,
    PackageNotFoundError,
    PaymentError,
    ProviderUnavailableError,
)
from payment_service.models import OUTBOX
from payment_service.ports import Clock, PaymentProvider, QrRenderer, system_clock
from payment_service.reconciler import reconcile_loop
from veriditi_common.audit import AuditLogger, HttpAuditLogger
from veriditi_common.db import Database
from veriditi_common.errors import error_body, install_error_handlers
from veriditi_common.health import build_health_router
from veriditi_common.logging import configure_logging
from veriditi_common.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from veriditi_common.notifications import HttpNotifier, Notifier
from veriditi_common.outbox import compose_events
from veriditi_common.security import install_internal_auth

# O maior corpo é o pedido com o faturamento: 16 KiB sobram
MAX_BODY_BYTES: Final = 16 * 1024

_STATUS: Final[dict[type[PaymentError], int]] = {
    PackageNotFoundError: status.HTTP_404_NOT_FOUND,
    OrderNotFoundError: status.HTTP_404_NOT_FOUND,
    IdempotencyKeyReusedError: status.HTTP_409_CONFLICT,
    OrderNotPayableError: status.HTTP_409_CONFLICT,
    ProviderUnavailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    InsufficientCreditsError: status.HTTP_402_PAYMENT_REQUIRED,
    DebitNotFoundError: status.HTTP_404_NOT_FOUND,
    LedgerReferenceConflictError: status.HTTP_409_CONFLICT,
}


def _build_provider(settings: Settings, client: httpx.AsyncClient, clock: Clock) -> PaymentProvider:
    """Escolhido por PAYMENT_PROVIDER; o Settings já recusou o mercadopago sem credencial"""
    if settings.payment_provider == "mercadopago":
        assert settings.mercadopago_access_token and settings.mercadopago_webhook_secret  # noqa: S101
        return MercadoPagoProvider(
            client,
            access_token=settings.mercadopago_access_token.get_secret_value(),
            webhook_secret=settings.mercadopago_webhook_secret.get_secret_value(),
            api_url=settings.mercadopago_api_url,
            notification_url=settings.webhook_url,
            public_base_url=settings.public_base_url,
            use_sandbox_checkout=settings.mercadopago_use_sandbox_checkout,
            clock=clock,
        )
    return SandboxPixProvider(
        pix_key=settings.pix_key,
        merchant_name=settings.pix_merchant_name,
        merchant_city=settings.pix_merchant_city,
        checkout_base_url=settings.public_base_url or "http://localhost:3000",
    )


def create_app(
    settings: Settings | None = None,
    db: Database | None = None,
    audit_logger: AuditLogger | None = None,
    *,
    notifier: Notifier | None = None,
    clock: Clock | None = None,
    provider: PaymentProvider | None = None,
    qr_renderer: QrRenderer | None = None,
) -> FastAPI:
    """App factory: os testes injetam config, banco, auditoria, notificações, relógio e provedor"""
    resolved = settings or get_settings()
    configure_logging(resolved.service_name, level=resolved.log_level)
    token = resolved.internal_token
    resolved_clock = clock or system_clock
    # Cliente do provedor, separado do cliente interno (outro destino, outro timeout)
    provider_http = httpx.AsyncClient()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.db = db or Database(resolved.database_url, echo=resolved.debug)
        app.state.http = httpx.AsyncClient()
        events = compose_events(
            transport=resolved.events_transport,
            redis_url=resolved.redis_url,
            db=app.state.db,
            table=OUTBOX,
            service="payment",
            http_audit=HttpAuditLogger(app.state.http, resolved.monitoring_url, token),
            http_notifier=HttpNotifier(app.state.http, resolved.notification_url, token),
            injected_audit=audit_logger,
            injected_notifier=notifier,
        )
        app.state.audit_logger = events.audit
        app.state.outbox_writer = events.runtime.writer if events.runtime else None
        app.state.notifier = events.notifier
        reconciler = asyncio.create_task(reconcile_loop(app), name="payment-reconciler")
        try:
            yield
        finally:
            await events.stop()
            reconciler.cancel()
            await asyncio.gather(reconciler, return_exceptions=True)
            await app.state.http.aclose()
            await provider_http.aclose()
            await app.state.db.dispose()

    app = FastAPI(title=f"{resolved.service_name} service", lifespan=lifespan)
    app.state.settings = resolved
    app.state.clock = resolved_clock
    app.state.payment_provider = provider or _build_provider(
        resolved, provider_http, resolved_clock
    )
    app.state.qr_renderer = qr_renderer or SegnoQrRenderer()
    install_error_handlers(app)
    install_internal_auth(app, token)

    @app.exception_handler(PaymentError)
    async def handle_payment_error(_request: Request, exc: PaymentError) -> JSONResponse:
        return JSONResponse(
            status_code=_STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST),
            content=error_body(exc.code, exc.message),
        )

    app.include_router(build_health_router(get_session))
    app.include_router(packages.router)
    app.include_router(orders.router)
    app.include_router(credits.router)
    app.include_router(internal_credits.router)
    app.include_router(webhooks.router)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BODY_BYTES)
    # Último add_middleware para envolver toda a pilha e drenar tarefas adiadas no finally
    app.add_middleware(RequestContextMiddleware)
    return app
