"""Provedor PIX do Mercado Pago (#23): cobrança, consulta e webhook assinado

Referências (documentação oficial): `POST /v1/payments` com `payment_method_id: "pix"` e
`X-Idempotency-Key`; `GET /v1/payments/{id}`; webhook com `x-signature` (`ts=<ms>,v1=<hex>`),
`x-request-id` e `data.id` na query, assinado com HMAC-SHA256 sobre o manifesto
`id:<data.id>;request-id:<x-request-id>;ts:<ts>;` (par ausente é omitido).

O corpo do webhook nunca é lido: o aviso só diz qual pagamento mudou, e o estado vem de
`fetch_payment`, com o nosso token.
"""

import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Final

import httpx

from payment_service.domain import (
    CheckoutRequest,
    CheckoutSession,
    PixCharge,
    PixChargeRequest,
    ProviderError,
    ProviderPayment,
    ProviderPaymentStatus,
    WebhookNotice,
)
from payment_service.ports import Clock, system_clock
from veriditi_common.logging import get_logger

log = get_logger(__name__)

# Contra replay: um aviso assinado só vale por alguns minutos
SIGNATURE_TOLERANCE_SECONDS: Final = 300
_TIMEOUT: Final = httpx.Timeout(10.0, connect=3.0)

_STATUS: Final[dict[str, ProviderPaymentStatus]] = {
    "approved": ProviderPaymentStatus.APPROVED,
    "pending": ProviderPaymentStatus.PENDING,
    "in_process": ProviderPaymentStatus.PENDING,
    "authorized": ProviderPaymentStatus.PENDING,
    "rejected": ProviderPaymentStatus.REJECTED,
    "cancelled": ProviderPaymentStatus.CANCELLED,
    "refunded": ProviderPaymentStatus.REFUNDED,
    "charged_back": ProviderPaymentStatus.REFUNDED,
}


def _format_expiration(moment: datetime) -> str:
    """ISO 8601 com milissegundos e fuso, o formato dos exemplos do Mercado Pago"""
    utc = moment.astimezone(UTC)
    return f"{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}+00:00"


def _to_cents(amount: Decimal) -> int:
    """Reais (Decimal, nunca float) para centavos"""
    return int((amount * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


class MercadoPagoProvider:
    name = "mercadopago"

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        access_token: str,
        webhook_secret: str,
        api_url: str = "https://api.mercadopago.com",
        notification_url: str | None = None,
        public_base_url: str | None = None,
        use_sandbox_checkout: bool = False,
        clock: Clock = system_clock,
    ) -> None:
        self._public_base_url = public_base_url.rstrip("/") if public_base_url else None
        self._use_sandbox_checkout = use_sandbox_checkout
        self._client = client
        self._token = access_token
        self._secret = webhook_secret.encode()
        self._api_url = api_url.rstrip("/")
        self._notification_url = notification_url
        self._clock = clock

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}", **(extra or {})}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Rede, 429, 5xx e qualquer não-2xx viram ProviderError (sem o token na mensagem)"""
        try:
            response = await self._client.request(
                method,
                f"{self._api_url}{path}",
                json=body,
                headers=self._headers(headers),
                timeout=_TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"mercadopago inacessível: {type(exc).__name__}") from exc
        if not response.is_success:
            raise ProviderError(f"mercadopago respondeu {response.status_code} em {method} {path}")
        try:
            # parse_float=Decimal: o valor em reais nunca passa por float
            data = json.loads(response.text, parse_float=Decimal)
        except ValueError as exc:
            raise ProviderError("mercadopago devolveu um corpo que não é JSON") from exc
        if not isinstance(data, dict):
            raise ProviderError("mercadopago devolveu um JSON inesperado")
        return data

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        body: dict[str, Any] = {
            "transaction_amount": float(Decimal(request.amount_cents) / 100),
            "description": request.description,
            "payment_method_id": "pix",
            "payer": {"email": request.payer.email},
            "external_reference": request.external_reference,
            "date_of_expiration": _format_expiration(request.expires_at),
        }
        if self._notification_url:
            body["notification_url"] = self._notification_url
        data = await self._request(
            "POST",
            "/v1/payments",
            body=body,
            # O mesmo pedido reenviado não cria dois PIX
            headers={"X-Idempotency-Key": str(request.order_id)},
        )
        try:
            payment_id = str(data["id"])
            qr_code = str(data["point_of_interaction"]["transaction_data"]["qr_code"])
        except (KeyError, TypeError) as exc:
            raise ProviderError("mercadopago não devolveu o PIX copia-e-cola") from exc
        return PixCharge(provider_payment_id=payment_id, copy_paste=qr_code)

    async def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        """Checkout Pro: uma preference com um item, e a pessoa paga na página do Mercado Pago.

        O valor vem do pacote no banco (`request.amount_cents`), nunca do cliente. O retorno pela
        `back_url` só leva a pessoa de volta ao pedido: quem credita é o webhook.
        """
        if self._public_base_url is None:
            raise ProviderError("PUBLIC_BASE_URL é necessário para as back_urls do Checkout Pro")
        back_url = f"{self._public_base_url}/creditos/pedidos/{request.order_id}"
        body: dict[str, Any] = {
            "items": [
                {
                    "id": str(request.order_id),
                    "title": request.title,
                    "quantity": 1,
                    "unit_price": float(Decimal(request.amount_cents) / 100),
                    "currency_id": "BRL",
                }
            ],
            "payer": {"email": request.payer_email},
            "external_reference": request.external_reference,
            "back_urls": {"success": back_url, "pending": back_url, "failure": back_url},
            "auto_return": "approved",
            "expires": True,
            "expiration_date_to": _format_expiration(request.expires_at),
        }
        if self._notification_url:
            body["notification_url"] = self._notification_url
        data = await self._request("POST", "/checkout/preferences", body=body)
        key = "sandbox_init_point" if self._use_sandbox_checkout else "init_point"
        try:
            return CheckoutSession(checkout_url=str(data[key]), preference_id=str(data["id"]))
        except KeyError as exc:
            raise ProviderError(f"mercadopago não devolveu {key}") from exc

    async def fetch_payment(self, provider_payment_id: str) -> ProviderPayment:
        if not provider_payment_id.isascii() or not provider_payment_id.isalnum():
            raise ProviderError("id de pagamento inválido")
        data = await self._request("GET", f"/v1/payments/{provider_payment_id}")
        try:
            amount = Decimal(str(data["transaction_amount"]))
            raw_status = str(data["status"])
            reference = data.get("external_reference")
        except (KeyError, InvalidOperation) as exc:
            raise ProviderError("mercadopago devolveu um pagamento incompleto") from exc
        return ProviderPayment(
            provider_payment_id=str(data.get("id", provider_payment_id)),
            status=_STATUS.get(raw_status, ProviderPaymentStatus.OTHER),
            amount_cents=_to_cents(amount),
            external_reference=str(reference) if reference else None,
        )

    def verify_webhook(
        self, headers: Mapping[str, str], query: Mapping[str, str]
    ) -> WebhookNotice | None:
        lowered = {key.lower(): value for key, value in headers.items()}
        signature = lowered.get("x-signature")
        data_id = query.get("data.id")
        if not signature or not data_id:
            return None
        parts = dict(part.strip().split("=", 1) for part in signature.split(",") if "=" in part)
        ts, received = parts.get("ts"), parts.get("v1")
        if not ts or not received or not ts.isascii() or not ts.isdigit():
            return None

        age = self._clock().timestamp() - int(ts) / 1000
        if abs(age) > SIGNATURE_TOLERANCE_SECONDS:
            log.warning("webhook_signature_stale", age_seconds=int(age))
            return None

        manifest = f"id:{data_id.lower()};"
        # Atrás do gateway, o x-request-id é o do gateway; o do provedor chega com outro nome
        if request_id := lowered.get("x-provider-request-id") or lowered.get("x-request-id"):
            manifest += f"request-id:{request_id};"
        manifest += f"ts:{ts};"
        expected = hmac.new(self._secret, manifest.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), received.lower().encode()):
            return None
        return WebhookNotice(provider_payment_id=data_id)
