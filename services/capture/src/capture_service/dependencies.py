"""Composition root da API; os testes trocam as peças via create_app/app.state"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from capture_service.adapters.sqlalchemy_repo import SqlAlchemyCaptureRepository
from capture_service.config import Settings
from capture_service.domain import CaptureType
from capture_service.ports import CaptureQueue, CaptureRepository, Clock, Credits, UrlGuard
from capture_service.use_cases.captures import CaptureQueries, RequestCapture
from veriditi_common.audit import AuditLoggerDep
from veriditi_common.security import CurrentUser, require_permission
from veriditi_common.tenancy import Permission


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in request.app.state.db.session():
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


def get_repository(session: SessionDep) -> CaptureRepository:
    return SqlAlchemyCaptureRepository(session)


RepositoryDep = Annotated[CaptureRepository, Depends(get_repository)]

# Permissão, nunca papel (ADR-026, #109): 401 sem sessão ou tenant, 403 sem a permissão
CreatorDep = Annotated[CurrentUser, Depends(require_permission(Permission.EVIDENCE_CREATE))]
ViewerDep = Annotated[CurrentUser, Depends(require_permission(Permission.EVIDENCE_VIEW))]


def prices(settings: Settings) -> dict[CaptureType, int]:
    return {
        CaptureType.SCREENSHOT: settings.capture_price_screenshot,
        CaptureType.VIDEO: settings.capture_price_video,
    }


def get_request_capture(
    request: Request, repository: RepositoryDep, audit: AuditLoggerDep, settings: SettingsDep
) -> RequestCapture:
    state = request.app.state
    credits: Credits = state.credits
    queue: CaptureQueue = state.queue
    guard: UrlGuard = state.url_guard
    clock: Clock = state.clock
    return RequestCapture(repository, credits, queue, guard, audit, clock, prices=prices(settings))


def get_queries(repository: RepositoryDep) -> CaptureQueries:
    return CaptureQueries(repository)


RequestCaptureDep = Annotated[RequestCapture, Depends(get_request_capture)]
QueriesDep = Annotated[CaptureQueries, Depends(get_queries)]
