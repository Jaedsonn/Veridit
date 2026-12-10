"""Débito e estorno de créditos pela rede interna e extrato paginado (#24)"""

from collections.abc import Callable
from typing import Any

from httpx import AsyncClient

from veriditi_common.audit import AuditOutcome, InMemoryAuditLogger
from veriditi_common.notifications import InMemoryNotifier
from veriditi_common.security import INTERNAL_TOKEN_HEADER, TENANT_ID_HEADER

TOKEN = "test-internal-token-0123456789"
# Tipo da fixture do conftest (que não é importável no modo importlib do pytest)
UserHeaders = Callable[..., dict[str, str]]
INTERNAL = {INTERNAL_TOKEN_HEADER: TOKEN}


async def _buy(
    client: AsyncClient,
    headers: dict[str, str],
    billing: dict[str, Any],
    *,
    package: str = "basico",
    key: str = "key-00000001",
) -> None:
    """Compra paga pelo sandbox: o pacote básico dá 5 créditos"""
    order = await client.post(
        "/orders",
        json={"package_code": package, "billing": billing},
        headers={**headers, "Idempotency-Key": key},
    )
    paid = await client.post(f"/orders/{order.json()['id']}/simulate-payment", headers=headers)
    assert paid.status_code == 200


async def _debit(client: AsyncClient, **body: Any) -> Any:
    payload = {"tenant_id": 7, "actor_user_id": 7, "amount": 2, "reference_id": "cap-1", **body}
    return await client.post("/internal/credits/debit", json=payload, headers=INTERNAL)


async def _refund(client: AsyncClient, reference_id: str = "cap-1", *, tenant_id: int = 7) -> Any:
    return await client.post(
        "/internal/credits/refund",
        json={"tenant_id": tenant_id, "reference_id": reference_id},
        headers=INTERNAL,
    )


def _credits_low(notifier: InMemoryNotifier) -> list[Any]:
    """Só os avisos de saldo baixo: a compra do _buy também manda o comprovante"""
    return [n for n in notifier.sent if n.template == "credits_low"]


async def _balance(client: AsyncClient, headers: dict[str, str]) -> int:
    res = await client.get("/credits/balance", headers=headers)
    return int(res.json()["balance"])


async def test_debit_subtracts_and_records_the_capture(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    audit: InMemoryAuditLogger,
) -> None:
    await _buy(client, user_headers(), billing)

    res = await _debit(client, amount=2, reference_id="cap-1")

    assert res.status_code == 200
    body = res.json()
    assert body["balance"] == 3
    assert body["replayed"] is False
    assert body["entry"]["delta"] == -2
    assert body["entry"]["reason"] == "capture"
    assert body["entry"]["reference_id"] == "cap-1"
    assert body["entry"]["balance_after"] == 3
    assert await _balance(client, user_headers()) == 3
    debited = [e for e in audit.events if e.action == "payment.credits.debited"]
    assert len(debited) == 1
    assert debited[0].outcome is AuditOutcome.SUCCESS
    assert debited[0].actor_id == 7
    assert debited[0].resource_id == "cap-1"


async def test_debit_requires_the_internal_token(client: AsyncClient) -> None:
    body = {"tenant_id": 7, "actor_user_id": 7, "amount": 1, "reference_id": "cap-1"}
    res = await client.post("/internal/credits/debit", json=body)
    assert res.status_code == 401


async def test_debit_without_enough_credits_is_402_and_changes_nothing(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    audit: InMemoryAuditLogger,
) -> None:
    await _buy(client, user_headers(), billing)

    res = await _debit(client, amount=6, reference_id="cap-big")

    assert res.status_code == 402
    assert res.json()["detail"]["code"] == "insufficient_credits"
    assert await _balance(client, user_headers()) == 5
    failed = [e for e in audit.events if e.action == "payment.credits.debited"]
    assert [e.outcome for e in failed] == [AuditOutcome.FAILURE]
    # A referência não fica queimada: depois de comprar mais, o mesmo débito passa
    await _buy(client, user_headers(), billing, key="key-00000002")
    assert (await _debit(client, amount=6, reference_id="cap-big")).status_code == 200


async def test_debit_for_someone_without_a_wallet_is_402(client: AsyncClient) -> None:
    res = await _debit(client, tenant_id=99, actor_user_id=99, amount=1)
    assert res.status_code == 402


async def test_repeating_a_debit_does_not_charge_twice(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    await _buy(client, user_headers(), billing)

    first = await _debit(client, amount=2, reference_id="cap-1")
    again = await _debit(client, amount=2, reference_id="cap-1")

    assert again.status_code == 200
    assert again.json()["replayed"] is True
    assert again.json()["entry"] == first.json()["entry"]
    assert await _balance(client, user_headers()) == 3


async def test_reusing_a_reference_with_another_amount_or_actor_is_409(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    org = 10**15 + 3
    admin = user_headers(7, **{TENANT_ID_HEADER: str(org)})
    await _buy(client, admin, billing)
    await _debit(client, tenant_id=org, actor_user_id=7, amount=2, reference_id="cap-1")

    other_amount = await _debit(client, tenant_id=org, actor_user_id=7, amount=3)
    other_actor = await _debit(client, tenant_id=org, actor_user_id=8, amount=2)

    assert other_amount.status_code == 409
    assert other_amount.json()["detail"]["code"] == "reference_conflict"
    assert other_actor.status_code == 409
    assert await _balance(client, admin) == 3


async def test_refund_gives_back_exactly_the_debit_once(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    audit: InMemoryAuditLogger,
) -> None:
    await _buy(client, user_headers(), billing)
    await _debit(client, amount=2, reference_id="cap-1")

    res = await _refund(client)
    again = await _refund(client)

    assert res.status_code == 200
    assert res.json()["entry"]["delta"] == 2
    assert res.json()["entry"]["reason"] == "refund"
    assert res.json()["balance"] == 5
    assert again.json()["replayed"] is True
    assert await _balance(client, user_headers()) == 5
    assert [e.action for e in audit.events].count("payment.credits.refunded") == 1


async def test_refund_without_a_debit_is_404(client: AsyncClient) -> None:
    res = await _refund(client, "nada")
    assert res.status_code == 404
    assert res.json()["detail"]["code"] == "debit_not_found"


async def test_low_balance_after_a_debit_sends_credits_low_once(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    notifier: InMemoryNotifier,
) -> None:
    await _buy(client, user_headers(), billing)

    await _debit(client, amount=2, reference_id="cap-1", notify_email="ana@example.com")
    assert _credits_low(notifier) == []  # saldo 3: acima do limite

    await _debit(client, amount=2, reference_id="cap-2", notify_email="ana@example.com")
    await _debit(client, amount=2, reference_id="cap-2", notify_email="ana@example.com")

    assert len(_credits_low(notifier)) == 1
    sent = _credits_low(notifier)[0]
    assert sent.to == "ana@example.com"
    assert sent.idempotency_key == "credits_low:cap-2"
    assert sent.data == {"balance": 1}


async def test_low_balance_without_email_sends_nothing(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    notifier: InMemoryNotifier,
) -> None:
    await _buy(client, user_headers(), billing)
    await _debit(client, amount=5, reference_id="cap-1")
    assert _credits_low(notifier) == []


async def test_debit_rejects_invalid_payloads(client: AsyncClient) -> None:
    ok = {"tenant_id": 7, "actor_user_id": 7, "amount": 1, "reference_id": "cap-1"}
    for payload in (
        {**ok, "amount": 0},
        {**ok, "reference_id": "com espaço"},
        {**ok, "extra": True},
        {**ok, "notify_email": "x"},
        # tenant_id é obrigatório e sem default, como o actor_user_id (o antigo `user_id` morreu)
        {k: v for k, v in ok.items() if k != "tenant_id"},
        {k: v for k, v in ok.items() if k != "actor_user_id"},
        {"user_id": 7, "amount": 1, "reference_id": "cap-1"},
        {**ok, "tenant_id": 0},
        {**ok, "tenant_id": 2**63},
        # Tenant pessoal de outro usuário: a regra única da lib recusa
        {**ok, "tenant_id": 8},
    ):
        res = await client.post("/internal/credits/debit", json=payload, headers=INTERNAL)
        assert res.status_code == 422, payload


async def test_statement_pages_by_cursor(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    await _buy(client, user_headers(), billing)
    for i in range(3):
        await _debit(client, amount=1, reference_id=f"cap-{i}")

    first = (await client.get("/credits/statement?limit=2", headers=user_headers())).json()
    assert [e["reference_id"] for e in first["entries"]] == ["cap-2", "cap-1"]
    assert first["next_cursor"] == first["entries"][-1]["id"]

    second = (
        await client.get(
            f"/credits/statement?limit=2&cursor={first['next_cursor']}", headers=user_headers()
        )
    ).json()
    assert [e["reason"] for e in second["entries"]] == ["capture", "purchase"]
    assert second["next_cursor"] == second["entries"][-1]["id"]

    last = (
        await client.get(
            f"/credits/statement?limit=2&cursor={second['next_cursor']}", headers=user_headers()
        )
    ).json()
    assert last["entries"] == []
    assert last["next_cursor"] is None
    assert last["balance"] == 2
