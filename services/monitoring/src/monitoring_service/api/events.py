from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, status
from fastapi.exceptions import RequestValidationError

from monitoring_service.dependencies import (
    IngestDep,
    ListDep,
    MyActivityDep,
    TenantActivityDep,
    VerifyChainDep,
)
from monitoring_service.domain import AuditEventFilter
from monitoring_service.schemas import (
    AcceptedResponse,
    ActivityOut,
    ActivityPageOut,
    AuditEventIn,
    AuditEventOut,
    AuditEventsPage,
    ChainVerificationOut,
    TenantActivityOut,
    TenantActivityPageOut,
)
from veriditi_common.audit import StorableDatetime
from veriditi_common.security import (
    CurrentUser,
    CurrentUserDep,
    internal_router,
    require_permission,
)
from veriditi_common.tenancy import Permission

DEFAULT_LIMIT: Final = 50
MAX_LIMIT: Final = 200
_MAX_BIGINT: Final = 2**63 - 1

# Só POST e GET: a trilha é append-only e não tem rota de edição nem de remoção
router = internal_router(tags=["audit"])


@router.post("/events", status_code=status.HTTP_202_ACCEPTED, response_model=AcceptedResponse)
async def ingest_event(event: AuditEventIn, use_case: IngestDep) -> AcceptedResponse:
    """Mesma resposta para evento novo e reenvio, só depois do COMMIT"""
    await use_case.execute(event)
    return AcceptedResponse()


def _filters(
    actor_id: Annotated[int | None, Query(ge=1, le=_MAX_BIGINT)] = None,
    tenant_id: Annotated[int | None, Query(ge=1, le=_MAX_BIGINT)] = None,
    action: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    resource_type: Annotated[str | None, Query(min_length=1, max_length=40)] = None,
    resource_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    occurred_from: Annotated[StorableDatetime | None, Query(alias="from")] = None,
    occurred_to: Annotated[StorableDatetime | None, Query(alias="to")] = None,
) -> AuditEventFilter:
    """Janela invertida é erro de entrada, no mesmo formato dos demais 422"""
    if occurred_from is not None and occurred_to is not None and occurred_from > occurred_to:
        raise RequestValidationError(
            [
                {
                    "type": "invalid_time_range",
                    "loc": ("query", "from"),
                    "msg": "from precisa ser anterior ou igual a to",
                }
            ]
        )
    return AuditEventFilter(
        actor_id=actor_id,
        tenant_id=tenant_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
    )


@router.get("/events", response_model=AuditEventsPage)
async def list_events(
    use_case: ListDep,
    filters: Annotated[AuditEventFilter, Depends(_filters)],
    after_id: Annotated[int | None, Query(ge=0, le=_MAX_BIGINT)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> AuditEventsPage:
    """Ordem do id com cursor after_id; use Z ou %2B no fuso, um + cru vira espaço"""
    page = await use_case.execute(filters, after_id=after_id, limit=limit)
    return AuditEventsPage(
        items=[AuditEventOut.model_validate(item) for item in page.items],
        next_cursor=page.next_cursor,
    )


@router.get("/audit/verify-chain", response_model=ChainVerificationOut)
async def verify_chain(
    use_case: VerifyChainDep,
    from_id: Annotated[int | None, Query(ge=1, le=_MAX_BIGINT)] = None,
) -> ChainVerificationOut:
    """Percorre a cadeia desde from_id (ou do início) e devolve o 1º id quebrado"""
    result = await use_case.execute(from_id=from_id)
    return ChainVerificationOut(
        valid=result.valid,
        checked=result.checked,
        last_id=result.last_id,
        last_hash=result.last_hash,
        broken_id=result.broken_id,
        reason=result.reason,  # type: ignore[arg-type]
    )


# Pelo gateway (GET /api/audit/me): o token interno e o X-User-Id vêm do CurrentUserDep
me_router = APIRouter(prefix="/audit", tags=["audit"])


@me_router.get("/me", response_model=ActivityPageOut)
async def my_activity(
    user: CurrentUserDep,
    use_case: MyActivityDep,
    cursor: Annotated[int | None, Query(ge=1, le=_MAX_BIGINT)] = None,
    action: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = DEFAULT_LIMIT,
) -> ActivityPageOut:
    """Mais recentes primeiro; o cursor é o next_cursor da página anterior"""
    page = await use_case.execute(user.id, cursor=cursor, action=action, limit=limit)
    return ActivityPageOut(
        items=[
            ActivityOut(
                id=event.id,
                occurred_at=event.occurred_at,
                action=event.action,
                label=label,
                outcome=event.outcome,
                ip=event.actor_ip,
                resource_type=event.resource_type,
                resource_id=event.resource_id,
            )
            for event, label in page.items
        ],
        next_cursor=page.next_cursor,
    )


@me_router.get("/tenant", response_model=TenantActivityPageOut)
async def tenant_activity(
    # O tenant é o do contexto injetado pelo gateway; a rota não lê tenant_id da query (IDOR)
    user: Annotated[CurrentUser, Depends(require_permission(Permission.MEMBERS_MANAGE))],
    use_case: TenantActivityDep,
    cursor: Annotated[int | None, Query(ge=1, le=_MAX_BIGINT)] = None,
    action: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = DEFAULT_LIMIT,
) -> TenantActivityPageOut:
    """Eventos do tenant ativo, mais recentes primeiro; só quem gerencia membros (admin)"""
    page = await use_case.execute(user.tenant_id, cursor=cursor, action=action, limit=limit)
    return TenantActivityPageOut(
        items=[
            TenantActivityOut(
                id=event.id,
                occurred_at=event.occurred_at,
                action=event.action,
                label=label,
                outcome=event.outcome,
                ip=event.actor_ip,
                resource_type=event.resource_type,
                resource_id=event.resource_id,
                actor_id=event.actor_id,
            )
            for event, label in page.items
        ],
        next_cursor=page.next_cursor,
    )
