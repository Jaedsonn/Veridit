"""Webhook do provedor (#23): assinatura, fila durável, regras por status e reconciliador"""

import asyncio
import time
import uuid
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from payment_service.adapters.sandbox_provider import SandboxPixProvider
from payment_service.domain import (
    CheckoutRequest,
    CheckoutSession,
    OrderStatus,
    PixCharge,
    PixChargeRequest,
    ProviderError,
    ProviderPayment,
    ProviderPaymentStatus,
    WebhookNotice,
)
from payment_service.models import CreditLedgerRecord, OrderRecord, WebhookEventRecord
from payment_service.reconciler import reconcile_once
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier

UserHeaders = Callable[..., dict[str, str]]
FakeClock = Any
SIGNED = {"x-test-signature": "valid"}
HOOK = "/webhooks/payments/mercadopago"


class StubProvider:
    """Provedor com nome de real, assinatura simples e pagamentos que o teste controla"""

    name = "mercadopago"

    def __init__(self) -> None:
        self.payments: dict[str, ProviderPayment] = {}
        self.down = False
        self.delay = 0.0
        self.fetched: list[str] = []
        self._inner = SandboxPixProvider(
            pix_key="pagamentos@veriditi.app", merchant_name="Veriditi", merchant_city="Salvador"
        )

    async def create_pix_charge(self, request: PixChargeRequest) -> PixCharge:
        return await self._inner.create_pix_charge(request)

    async def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        return await self._inner.create_checkout(request)

    def verify_webhook(
        self, headers: Mapping[str, str], query: Mapping[str, str]
    ) -> WebhookNotice | None:
        if headers.get("x-test-signature") != "valid" or not query.get("data.id"):
            return None
        return WebhookNotice(provider_payment_id=query["data.id"])

    async def fetch_payment(self, provider_payment_id: str) -> ProviderPayment:
        self.fetched.append(provider_payment_id)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.down:
            raise ProviderError("fora do ar")
        return self.payments[provider_payment_id]


@pytest.fixture
def provider() -> StubProvider:  # type: ignore[override]
    return StubProvider()


async def _buy(
    client: AsyncClient,
    headers: dict[str, str],
    billing: dict[str, Any],
    db: Database,
    *,
    key: str = "key-00000001",
    package: str = "basico",
) -> tuple[str, str]:
    """(id do pedido, id do pagamento no provedor)"""
    created = await client.post(
        "/orders",
        json={"package_code": package, "billing": billing},
        headers={**headers, "Idempotency-Key": key},
    )
    assert created.status_code == 201, created.text
    order_id = created.json()["id"]
    async for session in db.session():
        pid = await session.scalar(
            select(OrderRecord.provider_payment_id).where(OrderRecord.id == uuid.UUID(order_id))
        )
        assert pid
        return order_id, str(pid)
    raise AssertionError("sem sessão")


def _pay(
    provider: StubProvider,
    pid: str,
    *,
    status: ProviderPaymentStatus = ProviderPaymentStatus.APPROVED,
    cents: int = 2500,
    reference: str | None = None,
) -> None:
    provider.payments[pid] = ProviderPayment(pid, status, cents, reference)


def _ref(tenant: int, order_id: str) -> str:
    return f"{tenant}:{order_id}"


async def _notify(client: AsyncClient, pid: str, headers: dict[str, str] | None = None) -> Any:
    return await client.post(
        f"{HOOK}?data.id={pid}", headers=SIGNED if headers is None else headers
    )


async def _balance(client: AsyncClient, headers: dict[str, str]) -> int:
    return int((await client.get("/credits/balance", headers=headers)).json()["balance"])


async def _status(db: Database, order_id: str) -> OrderStatus:
    async for session in db.session():
        value = await session.scalar(
            select(OrderRecord.status).where(OrderRecord.id == uuid.UUID(order_id))
        )
        assert value is not None
        return value
    raise AssertionError("sem sessão")


async def _events(db: Database) -> list[WebhookEventRecord]:
    async for session in db.session():
        return list((await session.scalars(select(WebhookEventRecord))).all())
    raise AssertionError("sem sessão")


# --- a rota ---


async def test_unsigned_notice_is_401_and_leaves_no_trace(
    client: AsyncClient, db: Database
) -> None:
    res = await client.post(f"{HOOK}?data.id=1001")
    assert res.status_code == 401
    assert res.json()["detail"]["code"] == "invalid_signature"
    assert await _events(db) == []


async def test_unknown_provider_is_404(client: AsyncClient) -> None:
    assert (await client.post("/webhooks/payments/paypal", headers=SIGNED)).status_code == 404


async def test_webhook_needs_no_internal_token_or_user(client: AsyncClient) -> None:
    # Nenhum header do gateway: quem autentica é a assinatura do provedor
    res = await client.post(f"{HOOK}?data.id=1001", headers=SIGNED)
    assert res.status_code == 200
    assert res.json() == {}


async def test_signed_approved_notice_credits_once_even_if_repeated(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    audit: InMemoryAuditLogger,
    notifier: InMemoryNotifier,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    _pay(provider, pid, reference=_ref(7, order_id))

    assert (await _notify(client, pid)).status_code == 200
    assert (await _notify(client, pid)).status_code == 200

    assert await _balance(client, headers) == 5
    assert await _status(db, order_id) is OrderStatus.PAID
    assert audit.actions().count("payment.order.paid") == 1
    assert len(notifier.sent) == 1
    [event] = await _events(db)
    assert event.processed_at is not None


async def test_response_does_not_wait_for_the_provider(
    app: FastAPI,
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
) -> None:
    order_id, pid = await _buy(client, user_headers(7), billing, db)
    _pay(provider, pid, reference=_ref(7, order_id))
    provider.delay = 1.0

    sent_at: list[float] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.body" and not message.get("more_body"):
            sent_at.append(time.monotonic())

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": HOOK,
        "raw_path": HOOK.encode(),
        "root_path": "",
        "query_string": f"data.id={pid}".encode(),
        "headers": [(b"x-test-signature", b"valid")],
        "client": ("203.0.113.5", 1234),
        "server": ("test", 80),
    }
    started = time.monotonic()
    await app(scope, receive, send)  # type: ignore[arg-type]
    finished = time.monotonic()

    assert sent_at[0] - started < 0.5
    assert finished - started >= 1.0  # o processamento rodou, mas depois da resposta
    assert await _status(db, order_id) is OrderStatus.PAID


# --- regras por status (T1.5) ---


async def test_approved_notice_of_an_expired_order_still_credits_it(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    audit: InMemoryAuditLogger,
    clock: FakeClock,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    clock.advance(minutes=31)
    # Alguém leu o pedido e o marcou como vencido antes do aviso chegar
    assert (await client.get(f"/orders/{order_id}", headers=headers)).json()["status"] == "expired"
    _pay(provider, pid, reference=_ref(7, order_id))

    await _notify(client, pid)

    assert await _balance(client, headers) == 5
    assert await _status(db, order_id) is OrderStatus.PAID
    assert "payment.order.paid_after_expiry" in audit.actions()


async def test_approved_notice_of_an_overdue_but_unread_order_credits_and_flags_it(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    audit: InMemoryAuditLogger,
    clock: FakeClock,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    clock.advance(minutes=31)
    _pay(provider, pid, reference=_ref(7, order_id))

    await _notify(client, pid)

    assert await _balance(client, headers) == 5
    assert "payment.order.paid_after_expiry" in audit.actions()


async def test_simulate_payment_still_refuses_an_expired_order(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    db: Database,
    clock: FakeClock,
) -> None:
    headers = user_headers(7)
    order_id, _ = await _buy(client, headers, billing, db)
    clock.advance(minutes=31)

    res = await client.post(f"/orders/{order_id}/simulate-payment", headers=headers)

    assert res.status_code == 409
    assert await _balance(client, headers) == 0


async def test_approved_with_a_different_amount_fails_the_order_without_crediting(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    audit: InMemoryAuditLogger,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    _pay(provider, pid, cents=100, reference=_ref(7, order_id))

    await _notify(client, pid)

    assert await _balance(client, headers) == 0
    assert await _status(db, order_id) is OrderStatus.FAILED
    mismatch = [e for e in audit.events if e.action == "payment.order.amount_mismatch"]
    assert mismatch[0].metadata["expected_cents"] == 2500
    assert mismatch[0].metadata["received_cents"] == 100


@pytest.mark.parametrize(
    "status", [ProviderPaymentStatus.REJECTED, ProviderPaymentStatus.CANCELLED]
)
async def test_rejected_or_cancelled_fails_a_pending_order(
    status: ProviderPaymentStatus,
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    audit: InMemoryAuditLogger,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    _pay(provider, pid, status=status, reference=_ref(7, order_id))

    await _notify(client, pid)

    assert await _status(db, order_id) is OrderStatus.FAILED
    assert await _balance(client, headers) == 0
    assert "payment.order.failed" in audit.actions()


@pytest.mark.parametrize("status", [ProviderPaymentStatus.PENDING, ProviderPaymentStatus.OTHER])
async def test_pending_or_other_changes_nothing(
    status: ProviderPaymentStatus,
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
) -> None:
    order_id, pid = await _buy(client, user_headers(7), billing, db)
    _pay(provider, pid, status=status, reference=_ref(7, order_id))

    await _notify(client, pid)

    assert await _status(db, order_id) is OrderStatus.PENDING


async def test_refund_of_a_paid_order_only_audits_it(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    audit: InMemoryAuditLogger,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    _pay(provider, pid, reference=_ref(7, order_id))
    await _notify(client, pid)
    _pay(provider, pid, status=ProviderPaymentStatus.REFUNDED, reference=_ref(7, order_id))

    await _notify(client, pid)

    assert "payment.order.refunded_by_provider" in audit.actions()
    assert await _status(db, order_id) is OrderStatus.PAID
    assert await _balance(client, headers) == 5  # o estorno do crédito fica fora do escopo


async def test_status_queried_now_wins_over_the_order_of_the_notices(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    _pay(provider, pid, status=ProviderPaymentStatus.CANCELLED, reference=_ref(7, order_id))
    await _notify(client, pid)
    assert await _status(db, order_id) is OrderStatus.FAILED

    # Chegou um segundo aviso, e o provedor agora diz que foi aprovado
    _pay(provider, pid, reference=_ref(7, order_id))
    await _notify(client, pid)

    assert await _status(db, order_id) is OrderStatus.PAID
    assert await _balance(client, headers) == 5


# --- referência e tenant (T1.4) ---


async def test_forged_reference_of_another_tenant_credits_nobody(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    audit: InMemoryAuditLogger,
) -> None:
    mine, other = user_headers(7), user_headers(8)
    _, pid_mine = await _buy(client, mine, billing, db, key="key-00000001")
    victim_order, _ = await _buy(client, other, billing, db, key="key-00000002")
    # O pagamento é do pedido do 7, mas a referência aponta para o pedido do 8
    _pay(provider, pid_mine, reference=_ref(8, victim_order))

    await _notify(client, pid_mine)

    assert await _balance(client, mine) == 0
    assert await _balance(client, other) == 0
    assert await _status(db, victim_order) is OrderStatus.PENDING
    assert "payment.webhook.reference_mismatch" in audit.actions()


async def test_malformed_reference_falls_back_to_the_provider_payment_id(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
) -> None:
    headers = user_headers(7)
    _, pid = await _buy(client, headers, billing, db)
    _pay(provider, pid, reference="qualquer-coisa")

    await _notify(client, pid)

    assert await _balance(client, headers) == 5


async def test_payment_of_no_known_order_is_closed_without_retrying(
    client: AsyncClient, provider: StubProvider, db: Database
) -> None:
    _pay(provider, "999", reference=None)

    await _notify(client, "999")

    [event] = await _events(db)
    assert event.processed_at is not None


# --- fila e reconciliador (T1.6, T1.8) ---


async def test_provider_down_leaves_the_notice_pending_until_the_reconciler_runs(
    app: FastAPI,
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    clock: FakeClock,
) -> None:
    headers = user_headers(7)
    order_id, pid = await _buy(client, headers, billing, db)
    _pay(provider, pid, reference=_ref(7, order_id))
    provider.down = True

    assert (await _notify(client, pid)).status_code == 200
    [event] = await _events(db)
    assert (event.processed_at, event.attempts) == (None, 1)
    assert await _balance(client, headers) == 0

    # Ainda dentro da carência: o reconciliador deixa a tarefa adiada trabalhar
    assert await reconcile_once(app) == 0
    provider.down = False
    clock.advance(seconds=11)
    assert await reconcile_once(app) == 1

    assert await _balance(client, headers) == 5
    [done] = await _events(db)
    assert done.processed_at is not None


async def test_reconciler_gives_up_after_ten_attempts(
    app: FastAPI,
    client: AsyncClient,
    provider: StubProvider,
    db: Database,
    clock: FakeClock,
) -> None:
    provider.down = True
    await _notify(client, "1001")
    clock.advance(seconds=11)
    for _ in range(12):
        await reconcile_once(app)

    [event] = await _events(db)
    assert event.attempts == 10
    assert event.processed_at is None
    assert event.last_error and "ProviderError" in event.last_error


async def test_new_notice_of_the_same_payment_reopens_the_row(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
    clock: FakeClock,
) -> None:
    order_id, pid = await _buy(client, user_headers(7), billing, db)
    _pay(provider, pid, status=ProviderPaymentStatus.PENDING, reference=_ref(7, order_id))
    await _notify(client, pid)
    [first] = await _events(db)
    assert first.processed_at is not None

    clock.advance(seconds=5)
    await _notify(client, pid)

    [second] = await _events(db)
    assert second.id == first.id  # uma linha por pagamento
    assert second.received_at > first.received_at
    assert provider.fetched == [pid, pid]


async def test_credit_ledger_has_a_single_purchase_entry_per_order(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    provider: StubProvider,
    db: Database,
) -> None:
    order_id, pid = await _buy(client, user_headers(7), billing, db)
    _pay(provider, pid, reference=_ref(7, order_id))
    await asyncio.gather(*(_notify(client, pid) for _ in range(5)))

    async for session in db.session():
        rows = (await session.scalars(select(CreditLedgerRecord))).all()
        assert [r.reference_id for r in rows] == [order_id]
