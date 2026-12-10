"""Adapter do Mercado Pago contra HTTP simulado (`httpx.MockTransport`): nenhum teste usa rede"""

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest

from payment_service.adapters.mercadopago_provider import MercadoPagoProvider
from payment_service.config import Settings
from payment_service.domain import (
    Billing,
    CheckoutRequest,
    PixChargeRequest,
    ProviderError,
    ProviderPaymentStatus,
    parse_external_reference,
)

SECRET = "segredo-do-webhook"
TOKEN = "TEST-token-de-teste"
NOW = datetime(2026, 12, 10, 15, 0, 0, tzinfo=UTC)
TS = str(int(NOW.timestamp() * 1000))


def _provider(handler: Any, *, now: datetime = NOW) -> MercadoPagoProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return MercadoPagoProvider(
        client,
        access_token=TOKEN,
        webhook_secret=SECRET,
        notification_url="https://app.example/api/webhooks/payments/mercadopago",
        clock=lambda: now,
    )


def _request(order_id: uuid.UUID, *, cents: int = 4990) -> PixChargeRequest:
    billing = Billing(
        name="Ana", email="ana@example.com", phone="71998765432", cpf="52998224725",
        cep="40110100", street="Rua", number="1", complement=None, district="Centro",
        city="Salvador", state="BA",
    )  # fmt: skip
    return PixChargeRequest(
        order_id=order_id,
        amount_cents=cents,
        description="Pacote",
        payer=billing,
        external_reference=f"7:{order_id}",
        # Um fuso que não é UTC: o adapter normaliza
        expires_at=datetime(2026, 12, 10, 12, 30, 0, 123000, tzinfo=timezone(timedelta(hours=-3))),
    )


def _sign(
    data_id: str, request_id: str | None = "req-1", ts: str = TS, secret: str = SECRET
) -> str:
    manifest = f"id:{data_id};"
    if request_id:
        manifest += f"request-id:{request_id};"
    manifest += f"ts:{ts};"
    digest = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return f"ts={ts},v1={digest}"


# --- criação do PIX ---


async def test_create_pix_charge_sends_the_documented_body_and_reads_the_qr_code() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "id": 123456789,
                "status": "pending",
                "point_of_interaction": {
                    "transaction_data": {"qr_code": "00020126...", "qr_code_base64": "x"}
                },
            },
        )

    order_id = uuid.uuid4()
    charge = await _provider(handler).create_pix_charge(_request(order_id))

    assert (charge.provider_payment_id, charge.copy_paste) == ("123456789", "00020126...")
    [req] = seen
    assert (req.method, str(req.url)) == ("POST", "https://api.mercadopago.com/v1/payments")
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    assert req.headers["x-idempotency-key"] == str(order_id)
    body = json.loads(req.content)
    assert body["transaction_amount"] == 49.9
    assert body["payment_method_id"] == "pix"
    assert body["payer"] == {"email": "ana@example.com"}
    assert body["external_reference"] == f"7:{order_id}"
    assert body["date_of_expiration"] == "2026-12-10T15:30:00.123+00:00"
    assert body["notification_url"].endswith("/api/webhooks/payments/mercadopago")


@pytest.mark.parametrize("status", [400, 401, 429, 500, 503])
async def test_http_errors_become_provider_error_without_the_token(status: int) -> None:
    provider = _provider(lambda _r: httpx.Response(status, json={"message": "x"}))
    with pytest.raises(ProviderError) as info:
        await provider.create_pix_charge(_request(uuid.uuid4()))
    assert TOKEN not in str(info.value)
    assert str(status) in str(info.value)


async def test_network_failure_becomes_provider_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout")

    with pytest.raises(ProviderError):
        await _provider(handler).fetch_payment("1")


async def test_response_without_qr_code_is_a_provider_error() -> None:
    provider = _provider(lambda _r: httpx.Response(201, json={"id": 1, "status": "pending"}))
    with pytest.raises(ProviderError):
        await provider.create_pix_charge(_request(uuid.uuid4()))


# --- consulta ---


@pytest.mark.parametrize(
    ("amount_json", "cents"), [("49.9", 4990), ("25", 2500), ("0.1", 10), ("1234.56", 123456)]
)
async def test_fetch_payment_converts_reais_to_cents_without_float_error(
    amount_json: str, cents: int
) -> None:
    body = (
        '{"id": 55, "status": "approved", "external_reference": "7:abc", '
        f'"transaction_amount": {amount_json}}}'
    )
    provider = _provider(lambda _r: httpx.Response(200, content=body.encode()))

    payment = await provider.fetch_payment("55")

    assert payment.amount_cents == cents
    assert payment.status is ProviderPaymentStatus.APPROVED
    assert payment.external_reference == "7:abc"
    assert payment.provider_payment_id == "55"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("approved", ProviderPaymentStatus.APPROVED),
        ("pending", ProviderPaymentStatus.PENDING),
        ("in_process", ProviderPaymentStatus.PENDING),
        ("rejected", ProviderPaymentStatus.REJECTED),
        ("cancelled", ProviderPaymentStatus.CANCELLED),
        ("refunded", ProviderPaymentStatus.REFUNDED),
        ("charged_back", ProviderPaymentStatus.REFUNDED),
        ("algo-novo", ProviderPaymentStatus.OTHER),
    ],
)
async def test_status_mapping(raw: str, expected: ProviderPaymentStatus) -> None:
    provider = _provider(
        lambda _r: httpx.Response(200, json={"id": 1, "status": raw, "transaction_amount": 1})
    )
    assert (await provider.fetch_payment("1")).status is expected


async def test_fetch_payment_refuses_a_path_injection_in_the_id() -> None:
    provider = _provider(lambda _r: httpx.Response(200, json={}))
    with pytest.raises(ProviderError):
        await provider.fetch_payment("1/../../users")


# --- assinatura do webhook ---


def test_valid_signature_returns_the_notice() -> None:
    headers = {"X-Signature": _sign("123"), "X-Request-Id": "req-1"}
    notice = _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, {"data.id": "123"})
    assert notice is not None
    assert notice.provider_payment_id == "123"


def test_request_id_forwarded_by_the_gateway_under_another_name_is_used_in_the_manifest() -> None:
    # O gateway sobrescreve o x-request-id e repassa o do provedor como x-provider-request-id
    headers = {
        "x-signature": _sign("123", request_id="req-do-provedor"),
        "x-request-id": "id-do-gateway",
        "x-provider-request-id": "req-do-provedor",
    }
    assert _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, {"data.id": "123"})


def test_signature_without_request_id_omits_that_pair_of_the_manifest() -> None:
    headers = {"x-signature": _sign("123", request_id=None)}
    assert _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, {"data.id": "123"})


def test_signature_of_another_payment_id_is_rejected() -> None:
    headers = {"x-signature": _sign("123"), "x-request-id": "req-1"}
    assert (
        _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, {"data.id": "124"})
        is None
    )


def test_signature_with_the_wrong_secret_is_rejected() -> None:
    headers = {"x-signature": _sign("123", secret="outro"), "x-request-id": "req-1"}
    assert (
        _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, {"data.id": "123"})
        is None
    )


def test_old_timestamp_is_rejected_as_replay() -> None:
    old = str(int((NOW - timedelta(minutes=6)).timestamp() * 1000))
    headers = {"x-signature": _sign("123", ts=old), "x-request-id": "req-1"}
    assert (
        _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, {"data.id": "123"})
        is None
    )


def test_timestamp_within_five_minutes_is_accepted() -> None:
    recent = str(int((NOW - timedelta(minutes=4)).timestamp() * 1000))
    headers = {"x-signature": _sign("123", ts=recent), "x-request-id": "req-1"}
    assert _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, {"data.id": "123"})


@pytest.mark.parametrize(
    ("headers", "query"),
    [
        ({}, {"data.id": "123"}),  # sem x-signature
        ({"x-signature": "lixo"}, {"data.id": "123"}),
        ({"x-signature": "ts=abc,v1=00"}, {"data.id": "123"}),
        ({"x-signature": f"ts={TS}"}, {"data.id": "123"}),  # sem v1
        ({"x-signature": _sign("123")}, {}),  # sem data.id
    ],
)
def test_missing_or_malformed_signature_is_rejected(
    headers: dict[str, str], query: dict[str, str]
) -> None:
    assert _provider(lambda _r: httpx.Response(200)).verify_webhook(headers, query) is None


# --- referência e configuração ---


def test_external_reference_round_trip_and_rejection_of_other_formats() -> None:
    order_id = uuid.uuid4()
    assert parse_external_reference(f"7:{order_id}") == (7, order_id)
    for bad in (None, "", "7", "x:abc", f"-1:{order_id}", f"7:{order_id}:extra", "7:nao-uuid"):
        assert parse_external_reference(bad) is None


def _settings(**env: Any) -> Settings:
    return Settings(_env_file=None, db_password="x", internal_api_token="t" * 20, **env)  # type: ignore[call-arg,arg-type]


def test_mercadopago_without_credentials_fails_at_startup() -> None:
    with pytest.raises(ValueError, match="MERCADOPAGO_ACCESS_TOKEN"):
        _settings(payment_provider="mercadopago", public_base_url="https://x")


def test_mercadopago_requires_a_ttl_of_at_least_thirty_minutes() -> None:
    with pytest.raises(ValueError, match="ORDER_TTL_MINUTES"):
        _settings(
            payment_provider="mercadopago",
            mercadopago_access_token="t",
            mercadopago_webhook_secret="s",
            public_base_url="https://x",
            order_ttl_minutes=29,
        )


def test_mercadopago_settings_build_the_webhook_url() -> None:
    settings = _settings(
        payment_provider="mercadopago",
        mercadopago_access_token="t",
        mercadopago_webhook_secret="s",
        public_base_url="https://app.example/",
    )
    assert settings.webhook_url == "https://app.example/api/webhooks/payments/mercadopago"
    assert not settings.sandbox


def test_sandbox_needs_no_credentials() -> None:
    settings = _settings()
    assert settings.sandbox
    assert settings.webhook_url is None


# --- Checkout Pro ---


def _checkout_request(order_id: uuid.UUID) -> CheckoutRequest:
    return CheckoutRequest(
        order_id=order_id,
        amount_cents=2500,
        title="Veriditi – pacote Básico (5 créditos)",
        payer_email="ana@example.com",
        external_reference=f"7:{order_id}",
        expires_at=datetime(2026, 12, 10, 16, 0, 0, tzinfo=UTC),
    )


def _checkout_provider(handler: Any, **kwargs: Any) -> MercadoPagoProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return MercadoPagoProvider(
        client,
        access_token=TOKEN,
        webhook_secret=SECRET,
        notification_url="https://app.example/api/webhooks/payments/mercadopago",
        public_base_url="https://app.example/",
        clock=lambda: NOW,
        **kwargs,
    )


_PREFERENCE = {
    "id": "pref-123",
    "init_point": "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=pref-123",
    "sandbox_init_point": "https://sandbox.mercadopago.com.br/checkout/v1/redirect?pref_id=pref-123",
}


async def test_create_checkout_sends_the_preference_documented_by_mercadopago() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json=_PREFERENCE)

    order_id = uuid.uuid4()
    session = await _checkout_provider(handler).create_checkout(_checkout_request(order_id))

    assert session.preference_id == "pref-123"
    assert session.checkout_url == _PREFERENCE["init_point"]
    [req] = seen
    assert (req.method, str(req.url)) == (
        "POST",
        "https://api.mercadopago.com/checkout/preferences",
    )
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    body = json.loads(req.content)
    assert body["items"] == [
        {
            "id": str(order_id),
            "title": "Veriditi – pacote Básico (5 créditos)",
            "quantity": 1,
            "unit_price": 25.0,
            "currency_id": "BRL",
        }
    ]
    assert body["payer"] == {"email": "ana@example.com"}
    assert body["external_reference"] == f"7:{order_id}"
    back = f"https://app.example/creditos/pedidos/{order_id}"
    assert body["back_urls"] == {"success": back, "pending": back, "failure": back}
    assert body["auto_return"] == "approved"
    assert body["notification_url"] == "https://app.example/api/webhooks/payments/mercadopago"
    assert body["expires"] is True
    assert body["expiration_date_to"] == "2026-12-10T16:00:00.000+00:00"


async def test_create_checkout_uses_the_sandbox_init_point_when_configured() -> None:
    provider = _checkout_provider(
        lambda _r: httpx.Response(201, json=_PREFERENCE), use_sandbox_checkout=True
    )
    session = await provider.create_checkout(_checkout_request(uuid.uuid4()))
    assert session.checkout_url == _PREFERENCE["sandbox_init_point"]


async def test_create_checkout_needs_the_public_base_url_for_the_back_urls() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(201)))
    provider = MercadoPagoProvider(client, access_token=TOKEN, webhook_secret=SECRET)
    with pytest.raises(ProviderError, match="PUBLIC_BASE_URL"):
        await provider.create_checkout(_checkout_request(uuid.uuid4()))


async def test_create_checkout_without_init_point_is_a_provider_error() -> None:
    provider = _checkout_provider(lambda _r: httpx.Response(201, json={"id": "p"}))
    with pytest.raises(ProviderError):
        await provider.create_checkout(_checkout_request(uuid.uuid4()))


async def test_sandbox_checkout_points_to_the_simulated_payment_page() -> None:
    from payment_service.adapters.sandbox_provider import SandboxPixProvider

    provider = SandboxPixProvider(
        pix_key="k", merchant_name="Veriditi", merchant_city="Salvador",
        checkout_base_url="https://app.example/",
    )  # fmt: skip
    order_id = uuid.uuid4()
    session = await provider.create_checkout(_checkout_request(order_id))
    assert session.checkout_url == f"https://app.example/creditos/pedidos/{order_id}/pagar-simulado"
