"""Composition root: liga as portas aos adapters; os testes trocam via create_app/app.state"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from payment_service.adapters.sqlalchemy_repo import SqlAlchemyUnitOfWork
from payment_service.config import Settings
from payment_service.ports import Clock, PaymentProvider, QrRenderer, UnitOfWork
from payment_service.use_cases.catalog import GetBalance, GetStatement, ListPackages
from payment_service.use_cases.credits import DebitCredits, RefundCredits
from payment_service.use_cases.orders import Actor, ConfirmPayment, CreateOrder, GetOrder
from veriditi_common.audit import AuditLoggerDep
from veriditi_common.middleware import client_ip
from veriditi_common.notifications import NotifierDep
from veriditi_common.outbox import OutboxWriter
from veriditi_common.security import CurrentUser, require_permission
from veriditi_common.tenancy import Permission


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """O Database vive em app.state (criado no lifespan) para os testes poderem trocá-lo"""
    async for session in request.app.state.db.session():
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_clock(request: Request) -> Clock:
    clock: Clock = request.app.state.clock
    return clock


def get_provider(request: Request) -> PaymentProvider:
    provider: PaymentProvider = request.app.state.payment_provider
    return provider


def get_qr_renderer(request: Request) -> QrRenderer:
    renderer: QrRenderer = request.app.state.qr_renderer
    return renderer


def get_uow(request: Request, session: SessionDep) -> UnitOfWork:
    # Só com a outbox ligada no lifespan: os eventos de dinheiro entram na transação do negócio
    writer: OutboxWriter | None = getattr(request.app.state, "outbox_writer", None)
    return SqlAlchemyUnitOfWork(session, writer)


def _actor(request: Request, user: CurrentUser) -> Actor:
    return Actor(user_id=user.id, tenant_id=user.tenant_id, ip=client_ip(request))


# Permissão, nunca papel (ADR-026): 401 sem sessão ou contexto válido, 403 sem a permissão
_require_purchase = require_permission(Permission.CREDITS_PURCHASE)
_require_view = require_permission(Permission.CREDITS_VIEW)


def get_purchase_actor(
    request: Request, user: Annotated[CurrentUser, Depends(_require_purchase)]
) -> Actor:
    return _actor(request, user)


def get_view_actor(request: Request, user: Annotated[CurrentUser, Depends(_require_view)]) -> Actor:
    return _actor(request, user)


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
ClockDep = Annotated[Clock, Depends(get_clock)]
ProviderDep = Annotated[PaymentProvider, Depends(get_provider)]
QrRendererDep = Annotated[QrRenderer, Depends(get_qr_renderer)]
UowDep = Annotated[UnitOfWork, Depends(get_uow)]
# Compra, consulta e confirmação de pedido exigem credits:purchase (o pedido tem o faturamento);
# saldo e extrato, credits:view
PurchaseActorDep = Annotated[Actor, Depends(get_purchase_actor)]
ViewActorDep = Annotated[Actor, Depends(get_view_actor)]


def get_list_packages(uow: UowDep) -> ListPackages:
    return ListPackages(uow.packages)


def get_balance(uow: UowDep) -> GetBalance:
    return GetBalance(uow.wallets)


def get_statement(uow: UowDep) -> GetStatement:
    return GetStatement(uow.wallets)


def get_create_order(
    uow: UowDep,
    provider: ProviderDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> CreateOrder:
    return CreateOrder(uow, provider, audit, clock, ttl_minutes=settings.order_ttl_minutes)


def get_get_order(uow: UowDep, audit: AuditLoggerDep, clock: ClockDep) -> GetOrder:
    return GetOrder(uow, audit, clock)


def get_confirm_payment(
    uow: UowDep, audit: AuditLoggerDep, clock: ClockDep, notifier: NotifierDep
) -> ConfirmPayment:
    return ConfirmPayment(uow, audit, clock, notifier)


def get_debit_credits(
    uow: UowDep, audit: AuditLoggerDep, notifier: NotifierDep, settings: SettingsDep
) -> DebitCredits:
    return DebitCredits(uow, audit, notifier, low_threshold=settings.credits_low_threshold)


def get_refund_credits(uow: UowDep, audit: AuditLoggerDep) -> RefundCredits:
    return RefundCredits(uow, audit)


ListPackagesDep = Annotated[ListPackages, Depends(get_list_packages)]
GetBalanceDep = Annotated[GetBalance, Depends(get_balance)]
GetStatementDep = Annotated[GetStatement, Depends(get_statement)]
CreateOrderDep = Annotated[CreateOrder, Depends(get_create_order)]
GetOrderDep = Annotated[GetOrder, Depends(get_get_order)]
ConfirmPaymentDep = Annotated[ConfirmPayment, Depends(get_confirm_payment)]
DebitCreditsDep = Annotated[DebitCredits, Depends(get_debit_credits)]
RefundCreditsDep = Annotated[RefundCredits, Depends(get_refund_credits)]
