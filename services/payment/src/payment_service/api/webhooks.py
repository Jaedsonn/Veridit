"""Webhook do provedor de pagamento (#23): público, autenticado pela assinatura do provedor"""

from fastapi import APIRouter, Request

from payment_service.dependencies import ClockDep, ProviderDep, UowDep
from payment_service.reconciler import process_notice
from veriditi_common.errors import AppError
from veriditi_common.logging import get_logger
from veriditi_common.middleware import try_defer

log = get_logger(__name__)

router = APIRouter(prefix="/webhooks/payments", tags=["webhooks"])


@router.post("/{provider_name}")
async def receive_notice(
    provider_name: str, request: Request, provider: ProviderDep, uow: UowDep, clock: ClockDep
) -> dict[str, str]:
    """Sem `X-Internal-Token` nem usuário: quem prova a origem é a assinatura do provedor.

    O corpo é ignorado (não é confiável); o aviso só grava qual pagamento mudou. A consulta do
    pagamento e o crédito rodam depois da resposta, e o reconciliador cobre o que falhar.
    """
    if provider_name != provider.name:
        raise AppError(404, "webhook_not_found", "Provedor desconhecido.")
    notice = provider.verify_webhook(request.headers, request.query_params)
    if notice is None:
        log.warning("webhook_signature_rejected", provider=provider.name)
        raise AppError(401, "invalid_signature", "Assinatura inválida.")
    event_id = await uow.webhooks.record(provider.name, notice.provider_payment_id, now=clock())
    if not try_defer(request, process_notice, request.app, event_id):
        log.warning("payment_notice_not_deferred", event_id=event_id)
    return {}
