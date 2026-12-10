"""POST/GET /captures (#29, #109): as capturas são do tenant ativo (X-Tenant-Id) do gateway"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response, status

from capture_service.dependencies import (
    CreatorDep,
    QueriesDep,
    RequestCaptureDep,
    SettingsDep,
    ViewerDep,
    prices,
)
from capture_service.domain import CaptureType
from capture_service.schemas import (
    CaptureCreate,
    CaptureOut,
    CapturePageOut,
    IdempotencyKey,
    PricesOut,
)
from capture_service.use_cases.captures import RequestCaptureCommand
from veriditi_common.middleware import client_ip
from veriditi_common.security import CurrentUserDep

router = APIRouter(prefix="/captures", tags=["captures"])


@router.post("", response_model=CaptureOut, status_code=status.HTTP_202_ACCEPTED)
async def request_capture(
    payload: CaptureCreate,
    request: Request,
    response: Response,
    user: CreatorDep,
    use_case: RequestCaptureDep,
    idempotency_key: Annotated[IdempotencyKey, Header(alias="Idempotency-Key")],
) -> CaptureOut:
    """Debita a carteira do tenant e enfileira (evidence:create); 402 sem saldo, 422 blocked_url"""
    capture, created = await use_case.execute(
        RequestCaptureCommand(
            user_id=user.id,
            tenant_id=user.tenant_id,
            email=user.email,
            ip=client_ip(request),
            type=payload.type,
            title=payload.title,
            url=str(payload.url),
            notes=payload.notes or None,
            idempotency_key=idempotency_key,
            device=payload.device,
            duration_seconds=payload.duration_seconds,
        )
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return CaptureOut.of(capture)


@router.get("/prices", response_model=PricesOut)
async def capture_prices(_user: CurrentUserDep, settings: SettingsDep) -> PricesOut:
    table = prices(settings)
    return PricesOut(screenshot=table[CaptureType.SCREENSHOT], video=table[CaptureType.VIDEO])


@router.get("", response_model=CapturePageOut)
async def list_captures(
    user: ViewerDep,
    queries: QueriesDep,
    cursor: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CapturePageOut:
    """Capturas do tenant ativo, de qualquer membro (evidence:view)"""
    page = await queries.list_for_tenant(user.tenant_id, cursor=cursor, limit=limit)
    return CapturePageOut(
        items=[CaptureOut.of(c) for c in page.items], next_cursor=page.next_cursor
    )


@router.get("/{capture_id}", response_model=CaptureOut)
async def get_capture(capture_id: uuid.UUID, user: ViewerDep, queries: QueriesDep) -> CaptureOut:
    """O acompanhamento da web consulta aqui (queued → processing → storing → completed).

    Captura de outro tenant: 404, igual à inexistente
    """
    return CaptureOut.of(await queries.get(user.tenant_id, capture_id))
