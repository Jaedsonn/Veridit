"""Carteira de créditos do tenant ativo (RF10, RF25): saldo e extrato paginado (#73, #24, #108)"""

from typing import Annotated

from fastapi import APIRouter, Query

from payment_service.dependencies import GetBalanceDep, GetStatementDep, ViewActorDep
from payment_service.schemas import BalanceOut, LedgerEntryOut, StatementOut

router = APIRouter(prefix="/credits", tags=["credits"])


@router.get("/balance", response_model=BalanceOut)
async def balance(actor: ViewActorDep, use_case: GetBalanceDep) -> BalanceOut:
    return BalanceOut(balance=await use_case.execute(actor.tenant_id))


@router.get("/statement", response_model=StatementOut)
async def statement(
    actor: ViewActorDep,
    use_case: GetStatementDep,
    balance_use_case: GetBalanceDep,
    cursor: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> StatementOut:
    """Do mais recente para o mais antigo; next_cursor vai em ?cursor= da próxima página"""
    entries = await use_case.execute(actor.tenant_id, limit=limit, before_id=cursor)
    return StatementOut(
        balance=await balance_use_case.execute(actor.tenant_id),
        entries=[LedgerEntryOut.of(e) for e in entries],
        next_cursor=entries[-1].id if len(entries) == limit else None,
    )
