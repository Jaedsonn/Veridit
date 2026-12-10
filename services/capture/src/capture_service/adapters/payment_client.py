"""Carteira do tenant no payment pela rede interna (#24, #108): débito e estorno da captura"""

import httpx
from pydantic import SecretStr

from capture_service.domain import DependencyUnavailableError, InsufficientCreditsError
from veriditi_common.logging import get_logger
from veriditi_common.security import INTERNAL_TOKEN_HEADER

log = get_logger(__name__)


class HttpCredits:
    def __init__(self, client: httpx.AsyncClient, base_url: str, token: SecretStr) -> None:
        self._client = client
        self._base = f"{base_url.rstrip('/')}/internal/credits"
        self._token = token

    def _headers(self) -> dict[str, str]:
        return {INTERNAL_TOKEN_HEADER: self._token.get_secret_value()}

    async def debit(
        self,
        *,
        tenant_id: int,
        actor_user_id: int,
        amount: int,
        reference_id: str,
        notify_email: str | None,
    ) -> None:
        body: dict[str, object] = {
            "tenant_id": tenant_id,
            "actor_user_id": actor_user_id,
            "amount": amount,
            "reference_id": reference_id,
        }
        if notify_email:
            body["notify_email"] = notify_email
        try:
            res = await self._client.post(
                f"{self._base}/debit", json=body, headers=self._headers(), timeout=5.0
            )
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError() from exc
        if res.status_code == 402:
            raise InsufficientCreditsError()
        if res.status_code != 200:
            log.error("capture_debit_rejected", status_code=res.status_code)
            raise DependencyUnavailableError()

    async def refund(self, *, tenant_id: int, reference_id: str) -> bool:
        try:
            res = await self._client.post(
                f"{self._base}/refund",
                json={"tenant_id": tenant_id, "reference_id": reference_id},
                headers=self._headers(),
                timeout=5.0,
            )
        except httpx.HTTPError as exc:
            log.error(
                "capture_refund_failed", reference_id=reference_id, error_type=type(exc).__name__
            )
            return False
        # 404: nunca houve débito com essa referência; não há o que devolver
        if res.status_code in (200, 404):
            return res.status_code == 200
        # Fica no log para devolver à mão até o outbox (#37) reprocessar
        log.error("capture_refund_failed", reference_id=reference_id, status_code=res.status_code)
        return False
