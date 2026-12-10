"""Checkout Pro (#115, ADR-029): pedido com redirecionamento, confirmado só pelo webhook"""

import uuid
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from payment_service.adapters.sandbox_provider import SandboxPixProvider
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
from payment_service.models import OrderRecord
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database

UserHeaders = Callable[..., dict[str, str]]
SIGNED = {"x-test-signature": "valid"}
HOOK = "/webhooks/payments/mercadopago"


class StubProvider:
    name = "mercadopago"

    def __init__(self) -> None:
        self.payments: dict[str, ProviderPayment] = {}
        self.down = False
        self.checkouts: list[CheckoutRequest] = []
        self._inner = SandboxPixProvider(
            pix_key="pagamentos@veriditi.app",
            merchant_name="Veriditi",
            merchant_city="Salvador",
            checkout_base_url="https://app.example",
        )

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        return await self._inner.create_pix_charge(request)

    async def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        self.checkouts.append(request)
        if self.down:
            raise ProviderError("fora do ar")
        return CheckoutSession(
            checkout_url=f"https://www.mercadopago.com.br/checkout/v1/redirect?pref-id={request.order_id}",
            preference_id="pref-1",
        )

    def verify_webhook(
        self, headers: Mapping[str, str], query: Mapping[str, str]
    ) -> WebhookNotice | None:
        if headers.get("x-test-signature") != "valid" or not query.get("data.id"):
            return None
        return WebhookNotice(provider_payment_id=query["data.id"])

    async def fetch_payment(self, provider_payment_id: str) -> ProviderPayment:
        return self.payments[provider_payment_id]


@pytest.fixture
def provider() -> StubProvider:  # type: ignore[override]
    return StubProvider()


def _body(
    billing: dict[str, Any], method: str | None = "mercadopago", **extra: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {"package_code": "basico", "billing": billing, **extra}
    if method is not None:
        body["payment_method"] = method
    return body


async def _create(
    client: AsyncClient, headers: dict[str, str], body: dict[str, Any], key: str = "key-00000001"
) -> Any:
    return await client.post("/orders", json=body, headers={**headers, "Idempotency-Key": key})


async def _row(db: Database, order_id: str) -> OrderRecord:
    async for session in db.session():
        record = await session.scalar(
            select(OrderRecord).where(OrderRecord.id == uuid.UUID(order_id))
        )
        assert record is not None
        return record
    raise AssertionError("sem sessão")


def _approved(pid: str, order_id: str, *, tenant: int = 7, cents: int = 2500) -> ProviderPayment:
    return ProviderPayment(pid, ProviderPaymentStatus.APPROVED, cents, f"{tenant}:{order_id}")


async def _notify(client: AsyncClient, pid: str) -> Any:
    return await client.post(f"{HOOK}?data.id={pid}", headers=SIGNED)


async def _balance(client: AsyncClient, headers: dict[str, str]) -> int:
    return int((await client.get("/credits/balance", headers=headers)).json()["balance"])


# --- criação ---


async def test_checkout_order_returns_the_redirect_url_and_no_pix(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    audit: InMemoryAuditLogger,
    db: Database,
) -> None:
    res = await _create(client, user_headers(7), _body(billing))

    assert res.status_code == 201, res.text
    order = res.json()
    assert order["payment_method"] == "mercadopago"
    assert order["checkout_url"].startswith("https://www.mercadopago.com.br/")
    assert order["pix_copy_paste"] is None
    assert order["pix_qr_svg"] is None
    assert order["status"] == "pending"
    [request] = provider.checkouts
    assert request.external_reference == f"7:{order['id']}"
    assert request.payer_email == "ana@example.com"
    assert audit.events[0].metadata["payment_method"] == "mercadopago"
    row = await _row(db, order["id"])
    assert (row.payment_method, row.provider_payment_id, row.pix_copy_paste) == (
        "mercadopago",
        None,
        None,
    )


async def test_amount_of_the_preference_comes_from_the_package_not_the_client(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
) -> None:
    res = await _create(
        client, user_headers(7), _body(billing, amount_cents=1, price_cents=1, credits=9999)
    )

    assert res.status_code == 201
    assert res.json()["amount_cents"] == 2500
    assert provider.checkouts[0].amount_cents == 2500


async def test_pix_stays_the_default_and_has_no_checkout_url(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    res = await _create(client, user_headers(7), _body(billing, method=None))

    assert res.status_code == 201
    assert res.json()["payment_method"] == "pix"
    assert res.json()["checkout_url"] is None
    assert res.json()["pix_copy_paste"]


async def test_unknown_payment_method_is_422(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    res = await _create(client, user_headers(7), _body(billing, method="boleto"))
    assert res.status_code == 422


async def test_same_key_replays_the_same_method_and_conflicts_with_another(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
) -> None:
    headers = user_headers(7)
    first = await _create(client, headers, _body(billing))
    again = await _create(client, headers, _body(billing))
    other = await _create(client, headers, _body(billing, method="pix"))

    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == first.json()["id"]
    assert len(provider.checkouts) == 1  # a repetição não cria outra preference
    assert other.status_code == 409
    assert other.json()["detail"]["code"] == "idempotency_key_reused"


async def test_provider_down_on_checkout_is_503_and_fails_the_order(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    audit: InMemoryAuditLogger,
) -> None:
    provider.down = True

    res = await _create(client, user_headers(7), _body(billing))

    assert res.status_code == 503
    assert "payment.order.failed" in audit.actions()


async def test_checkout_url_disappears_once_the_order_is_no_longer_pending(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    clock: Any,
) -> None:
    headers = user_headers(7)
    order = (await _create(client, headers, _body(billing))).json()
    clock.advance(minutes=31)

    got = (await client.get(f"/orders/{order['id']}", headers=headers)).json()

    assert got["status"] == "expired"
    assert got["checkout_url"] is None


# --- confirmação (só pelo webhook) ---


async def test_returning_from_the_back_url_does_not_credit(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    headers = user_headers(7)
    order = (await _create(client, headers, _body(billing))).json()

    got = await client.get(f"/orders/{order['id']}", headers=headers)  # o que a back_url abre

    assert got.json()["status"] == "pending"
    assert await _balance(client, headers) == 0


async def test_webhook_confirms_a_checkout_order_and_records_the_payment_id(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
) -> None:
    headers = user_headers(7)
    order = (await _create(client, headers, _body(billing))).json()
    provider.payments["777"] = _approved("777", order["id"])

    await _notify(client, "777")
    await _notify(client, "777")

    assert await _balance(client, headers) == 5
    got = (await client.get(f"/orders/{order['id']}", headers=headers)).json()
    assert got["status"] == "paid"
    assert (await _row(db, order["id"])).provider_payment_id == "777"


async def test_a_second_different_payment_for_the_same_order_does_not_credit_again(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    audit: InMemoryAuditLogger,
) -> None:
    headers = user_headers(7)
    order = (await _create(client, headers, _body(billing))).json()
    provider.payments["777"] = _approved("777", order["id"])
    provider.payments["888"] = _approved("888", order["id"])

    await _notify(client, "777")
    await _notify(client, "888")

    assert await _balance(client, headers) == 5
    assert "payment.webhook.reference_mismatch" in audit.actions()


async def test_a_rejected_attempt_does_not_end_the_checkout_but_a_later_approval_credits(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
) -> None:
    headers = user_headers(7)
    order = (await _create(client, headers, _body(billing))).json()
    provider.payments["700"] = ProviderPayment(
        "700", ProviderPaymentStatus.REJECTED, 2500, f"7:{order['id']}"
    )
    await _notify(client, "700")
    still = (await client.get(f"/orders/{order['id']}", headers=headers)).json()
    assert still["status"] == "pending"  # a pessoa ainda pode tentar outro cartão

    provider.payments["701"] = _approved("701", order["id"])
    await _notify(client, "701")

    assert await _balance(client, headers) == 5


async def test_approved_with_another_amount_fails_the_checkout_order(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
) -> None:
    headers = user_headers(7)
    order = (await _create(client, headers, _body(billing))).json()
    provider.payments["777"] = _approved("777", order["id"], cents=100)

    await _notify(client, "777")

    assert await _balance(client, headers) == 0
    assert (await client.get(f"/orders/{order['id']}", headers=headers)).json()[
        "status"
    ] == "failed"


async def test_forged_reference_of_another_tenant_does_not_credit_a_checkout_order(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
) -> None:
    mine, victim = user_headers(7), user_headers(8)
    order7 = (await _create(client, mine, _body(billing), "key-00000001")).json()
    order8 = (await _create(client, victim, _body(billing), "key-00000002")).json()
    # Um pagamento que o provedor já ligou ao pedido do 7, citando o pedido do 8
    provider.payments["900"] = _approved("900", order8["id"], tenant=8)
    await _notify(client, "900")  # credita o 8, que é de fato o dono da referência
    provider.payments["901"] = _approved("901", order7["id"], tenant=8)  # referência trocada

    await _notify(client, "901")

    assert await _balance(client, mine) == 0  # a referência manda: nada vai para o tenant 7
    assert await _balance(client, victim) == 5  # e o pedido do 8 só foi pago uma vez


async def test_sandbox_simulate_payment_still_confirms_a_checkout_order(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    headers = user_headers(7)
    order = (await _create(client, headers, _body(billing))).json()

    paid = await client.post(f"/orders/{order['id']}/simulate-payment", headers=headers)

    assert paid.status_code == 200
    assert paid.json()["order"]["payment_method"] == "mercadopago"
    assert await _balance(client, headers) == 5
