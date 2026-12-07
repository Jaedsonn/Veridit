"""Débito e estorno de créditos pela rede interna (#24): só a captura (#29) chama"""

from fastapi import status

from payment_service.dependencies import DebitCreditsDep, RefundCreditsDep
from payment_service.schemas import CreditMovementOut, DebitIn, LedgerEntryOut, RefundIn
from payment_service.use_cases.credits import CreditMovement
from veriditi_common.security import internal_router

router = internal_router(tags=["credits"])


def _out(movement: CreditMovement) -> CreditMovementOut:
    return CreditMovementOut(
        entry=LedgerEntryOut.of(movement.entry),
        balance=movement.balance,
        replayed=movement.replayed,
    )


@router.post("/credits/debit", status_code=status.HTTP_200_OK, response_model=CreditMovementOut)
async def debit(payload: DebitIn, use_case: DebitCreditsDep) -> CreditMovementOut:
    """402 insufficient_credits sem saldo; repetir a referência devolve o mesmo débito"""
    movement = await use_case.execute(
        user_id=payload.user_id,
        amount=payload.amount,
        reference_id=payload.reference_id,
        notify_email=str(payload.notify_email) if payload.notify_email else None,
    )
    return _out(movement)


@router.post("/credits/refund", status_code=status.HTTP_200_OK, response_model=CreditMovementOut)
async def refund(payload: RefundIn, use_case: RefundCreditsDep) -> CreditMovementOut:
    """404 debit_not_found sem débito com a referência; repetir devolve o mesmo estorno"""
    return _out(await use_case.execute(reference_id=payload.reference_id))
