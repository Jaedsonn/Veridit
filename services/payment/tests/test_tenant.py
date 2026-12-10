"""Créditos e pedidos por tenant (RF25, #108): organização compartilha a carteira, só o admin
compra, pedido de outro tenant é 404 e o tenant é parâmetro obrigatório em toda porta"""

import inspect
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from payment_service.adapters.sqlalchemy_repo import (
    SqlAlchemyOrderRepository,
    SqlAlchemyUnitOfWork,
    SqlAlchemyWalletRepository,
)
from payment_service.domain import OrderNotFoundError, OrderNotPayableError, OrderStatus
from payment_service.models import CreditLedgerRecord, CreditWalletRecord, OrderRecord
from payment_service.ports import OrderRepository, WalletRepository
from payment_service.use_cases.orders import ConfirmPayment
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier
from veriditi_common.security import (
    INTERNAL_TOKEN_HEADER,
    TENANT_ID_HEADER,
    TENANT_ROLE_HEADER,
    USER_EMAIL_HEADER,
    USER_ID_HEADER,
)

TOKEN = "test-internal-token-0123456789"
# Tipos das fixtures do conftest (que não é importável no modo importlib do pytest)
UserHeaders = Callable[..., dict[str, str]]
FakeClock = Any
INTERNAL = {INTERNAL_TOKEN_HEADER: TOKEN}
ORG = 10**15 + 3
OTHER_ORG = 10**15 + 4


def _in(tenant: int, role: str, user_headers: UserHeaders, user_id: int) -> dict[str, str]:
    """O que o gateway injeta para `user_id` agindo no tenant ativo `tenant`"""
    return user_headers(user_id, **{TENANT_ID_HEADER: str(tenant), TENANT_ROLE_HEADER: role})


async def _order(
    client: AsyncClient,
    headers: dict[str, str],
    billing: dict[str, Any],
    *,
    package: str = "basico",
    key: str = "key-00000001",
) -> Any:
    return await client.post(
        "/orders",
        json={"package_code": package, "billing": billing},
        headers={**headers, "Idempotency-Key": key},
    )


async def _buy(
    client: AsyncClient, headers: dict[str, str], billing: dict[str, Any], key: str
) -> dict[str, Any]:
    """Compra o pacote básico (5 créditos) e paga pelo sandbox"""
    created = await _order(client, headers, billing, key=key)
    assert created.status_code == 201, created.text
    paid = await client.post(f"/orders/{created.json()['id']}/simulate-payment", headers=headers)
    assert paid.status_code == 200, paid.text
    return dict(created.json())


async def _balance(client: AsyncClient, headers: dict[str, str]) -> int:
    return int((await client.get("/credits/balance", headers=headers)).json()["balance"])


async def _debit(client: AsyncClient, tenant: int, actor: int, ref: str, amount: int = 1) -> Any:
    return await client.post(
        "/internal/credits/debit",
        json={"tenant_id": tenant, "actor_user_id": actor, "amount": amount, "reference_id": ref},
        headers=INTERNAL,
    )


async def _sum_ledger_vs_wallet(db: Database) -> list[tuple[int, int, int]]:
    """(tenant, saldo da carteira, soma do ledger): sem FK, a reconciliação é o que garante"""
    async for session in db.session():
        wallets = (await session.execute(select(CreditWalletRecord))).scalars().all()
        rows = []
        for wallet in wallets:
            total = await session.scalar(
                select(func.coalesce(func.sum(CreditLedgerRecord.delta), 0)).where(
                    CreditLedgerRecord.tenant_id == wallet.tenant_id
                )
            )
            rows.append((wallet.tenant_id, wallet.balance, int(total or 0)))
        return rows
    return []


# Permissões (credits:purchase só admin; credits:view todos)


async def test_member_cannot_buy_or_touch_orders_but_can_view_the_wallet(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    admin = _in(ORG, "admin", user_headers, 7)
    member = _in(ORG, "member", user_headers, 8)
    order = await _buy(client, admin, billing, "key-admin001")

    denied = await _order(client, member, billing, key="key-member01")
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "forbidden"
    assert (await client.get(f"/orders/{order['id']}", headers=member)).status_code == 403
    pay = await client.post(f"/orders/{order['id']}/simulate-payment", headers=member)
    assert pay.status_code == 403

    assert await _balance(client, member) == 5
    statement = await client.get("/credits/statement", headers=member)
    assert statement.status_code == 200
    assert statement.json()["balance"] == 5


async def test_tenant_headers_are_mandatory(client: AsyncClient) -> None:
    only_user = {INTERNAL_TOKEN_HEADER: TOKEN, USER_ID_HEADER: "7", USER_EMAIL_HEADER: "a@x.com"}
    assert (await client.get("/credits/balance", headers=only_user)).status_code == 401
    assert (await client.get("/credits/statement", headers=only_user)).status_code == 401


# A carteira é do tenant


async def test_admin_purchase_credits_the_organization_not_the_personal_wallet(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    audit: InMemoryAuditLogger,
    db: Database,
) -> None:
    admin_in_org = _in(ORG, "admin", user_headers, 7)
    personal = user_headers(7)

    await _buy(client, admin_in_org, billing, "key-org00001")

    assert await _balance(client, admin_in_org) == 5
    assert await _balance(client, personal) == 0
    assert await _balance(client, _in(ORG, "member", user_headers, 8)) == 5
    assert await _balance(client, _in(OTHER_ORG, "admin", user_headers, 7)) == 0
    assert await _sum_ledger_vs_wallet(db) == [(ORG, 5, 5)]
    # Todo evento leva o tenant da ação, explícito
    assert {e.tenant_id for e in audit.events} == {ORG}
    assert {"payment.order.created", "payment.order.paid", "payment.credits.credited"} <= set(
        audit.actions()
    )


async def test_statement_shows_who_acted_and_members_share_one_balance(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any], db: Database
) -> None:
    admin = _in(ORG, "admin", user_headers, 7)
    member = _in(ORG, "member", user_headers, 8)
    await _buy(client, admin, billing, "key-org00001")

    first = await _debit(client, ORG, 8, "cap-a", 2)
    second = await _debit(client, ORG, 7, "cap-b", 1)
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["balance"] == 2
    assert first.json()["entry"]["actor_user_id"] == 8

    for headers in (admin, member):
        statement = (await client.get("/credits/statement", headers=headers)).json()
        assert statement["balance"] == 2
        assert [(e["reason"], e["actor_user_id"], e["delta"]) for e in statement["entries"]] == [
            ("capture", 7, -1),
            ("capture", 8, -2),
            ("purchase", 7, 5),
        ]
    assert await _sum_ledger_vs_wallet(db) == [(ORG, 2, 2)]


async def test_debits_never_go_below_zero_across_members(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any], db: Database
) -> None:
    await _buy(client, _in(ORG, "admin", user_headers, 7), billing, "key-org00001")

    results = [await _debit(client, ORG, 7 + i % 3, f"cap-{i}", 2) for i in range(4)]

    assert [r.status_code for r in results] == [200, 200, 402, 402]
    assert await _sum_ledger_vs_wallet(db) == [(ORG, 1, 1)]


async def test_personal_and_organization_wallets_do_not_mix(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any], db: Database
) -> None:
    personal = user_headers(7)
    org = _in(ORG, "admin", user_headers, 7)
    await _buy(client, personal, billing, "key-person01")
    await _buy(client, org, billing, "key-org00001")
    await _buy(client, org, billing, "key-org00002")

    assert (await _balance(client, personal), await _balance(client, org)) == (5, 10)
    # A mesma referência em dois tenants são dois débitos independentes
    assert (await _debit(client, 7, 7, "cap-x")).status_code == 200
    assert (await _debit(client, ORG, 7, "cap-x")).status_code == 200
    assert (await _balance(client, personal), await _balance(client, org)) == (4, 9)
    assert await _sum_ledger_vs_wallet(db) == [(7, 4, 4), (ORG, 9, 9)]


async def test_refund_only_finds_the_debit_of_the_same_tenant(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    await _buy(client, _in(ORG, "admin", user_headers, 7), billing, "key-org00001")
    await _debit(client, ORG, 8, "cap-1", 2)

    other = await client.post(
        "/internal/credits/refund",
        json={"tenant_id": OTHER_ORG, "reference_id": "cap-1"},
        headers=INTERNAL,
    )
    own = await client.post(
        "/internal/credits/refund",
        json={"tenant_id": ORG, "reference_id": "cap-1"},
        headers=INTERNAL,
    )

    assert other.status_code == 404
    assert other.json()["detail"]["code"] == "debit_not_found"
    assert own.status_code == 200
    # O estorno é do mesmo ator que gastou, na mesma carteira
    assert (own.json()["entry"]["actor_user_id"], own.json()["balance"]) == (8, 5)


async def test_internal_debit_audit_carries_the_tenant_and_no_personal_data(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    audit: InMemoryAuditLogger,
) -> None:
    await _buy(client, _in(ORG, "admin", user_headers, 7), billing, "key-org00001")
    await _debit(client, ORG, 8, "cap-1", 2)
    await client.post(
        "/internal/credits/refund",
        json={"tenant_id": ORG, "reference_id": "cap-1"},
        headers=INTERNAL,
    )

    events = [e for e in audit.events if e.action.startswith("payment.credits.")]
    debited = next(e for e in events if e.action == "payment.credits.debited")
    refunded = next(e for e in events if e.action == "payment.credits.refunded")
    for event in (debited, refunded):
        assert (event.tenant_id, event.actor_id) == (ORG, 8)
        assert set(event.metadata) <= {"amount", "balance_after", "reason", "balance", "delta"}
    assert "ana@example.com" not in str([e.model_dump() for e in audit.events])


# Pedidos: IDOR e idempotência por tenant


async def test_order_of_another_tenant_is_404_on_every_order_route(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    order = await _buy_pending(client, _in(ORG, "admin", user_headers, 7), billing)
    order_id = order["id"]

    attackers = {
        "outra organização": _in(OTHER_ORG, "admin", user_headers, 7),
        "o mesmo usuário na conta pessoal": user_headers(7),
        "outro usuário pessoal": user_headers(8),
    }
    for who, headers in attackers.items():
        got = await client.get(f"/orders/{order_id}", headers=headers)
        paid = await client.post(f"/orders/{order_id}/simulate-payment", headers=headers)
        assert (got.status_code, paid.status_code) == (404, 404), who
        assert got.json()["detail"]["code"] == "order_not_found"
        assert await _balance(client, headers) == 0, who

    # Nada mudou: o dono ainda vê o pedido pendente
    mine = await client.get(f"/orders/{order_id}", headers=_in(ORG, "admin", user_headers, 7))
    assert mine.json()["status"] == "pending"


async def _buy_pending(
    client: AsyncClient, headers: dict[str, str], billing: dict[str, Any]
) -> dict[str, Any]:
    created = await _order(client, headers, billing, key="key-pending1")
    assert created.status_code == 201
    return dict(created.json())


async def test_another_admin_of_the_same_organization_sees_and_pays_its_order(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    db: Database,
) -> None:
    order = await _buy_pending(client, _in(ORG, "admin", user_headers, 7), billing)
    other_admin = _in(ORG, "admin", user_headers, 9)

    assert (await client.get(f"/orders/{order['id']}", headers=other_admin)).status_code == 200
    paid = await client.post(f"/orders/{order['id']}/simulate-payment", headers=other_admin)

    assert (paid.status_code, paid.json()["balance"]) == (200, 5)
    # O ledger guarda o comprador, não quem confirmou
    statement = (await client.get("/credits/statement", headers=other_admin)).json()
    assert [e["actor_user_id"] for e in statement["entries"]] == [7]


async def test_idempotency_key_is_scoped_per_tenant(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any]
) -> None:
    personal = await _order(client, user_headers(7), billing)
    in_org = await _order(client, _in(ORG, "admin", user_headers, 7), billing)
    again = await _order(client, _in(ORG, "admin", user_headers, 9), billing)

    assert (personal.status_code, in_org.status_code, again.status_code) == (201, 201, 200)
    assert personal.json()["id"] != in_org.json()["id"]
    # Outro admin da organização, mesma chave: é o mesmo pedido (a chave é do tenant)
    assert again.json()["id"] == in_org.json()["id"]


async def test_order_rows_carry_tenant_and_buyer(
    client: AsyncClient, user_headers: UserHeaders, billing: dict[str, Any], db: Database
) -> None:
    created = await _order(client, _in(ORG, "admin", user_headers, 7), billing)

    async for session in db.session():
        record = (await session.execute(select(OrderRecord))).scalars().one()
        assert (str(record.id), record.tenant_id, record.user_id) == (created.json()["id"], ORG, 7)


# Confirmação do provedor, sem usuário nem tenant no pedido HTTP


async def test_provider_confirmation_finds_the_tenant_from_the_order_row(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    db: Database,
    audit: InMemoryAuditLogger,
    clock: FakeClock,
    notifier: InMemoryNotifier,
) -> None:
    order = await _order(client, _in(ORG, "admin", user_headers, 7), billing)
    provider_payment_id = await _provider_payment_id(db, order.json()["id"])
    audit.events.clear()

    async for session in db.session():
        use_case = ConfirmPayment(SqlAlchemyUnitOfWork(session), audit, clock, notifier)
        confirmation = await use_case.execute_by_provider_payment_id(
            provider_payment_id, source="webhook"
        )
        again = await use_case.execute_by_provider_payment_id(provider_payment_id, source="webhook")
        with pytest.raises(OrderNotFoundError):
            await use_case.execute_by_provider_payment_id("pix-desconhecido", source="webhook")

    assert (confirmation.credited_now, confirmation.balance) == (True, 5)
    assert (again.credited_now, again.balance) == (False, 5)
    assert await _balance(client, _in(ORG, "member", user_headers, 8)) == 5
    assert await _balance(client, user_headers(7)) == 0
    # Sem contexto de usuário: o tenant é explícito e não há ator nem IP
    assert audit.actions() == ["payment.order.paid", "payment.credits.credited"]
    assert {(e.tenant_id, e.actor_id, e.actor_ip) for e in audit.events} == {(ORG, None, None)}


async def _provider_payment_id(db: Database, order_id: str) -> str:
    async for session in db.session():
        value = await session.scalar(
            select(OrderRecord.provider_payment_id).where(OrderRecord.id == uuid.UUID(order_id))
        )
        assert value
        return str(value)
    raise AssertionError("sem sessão")


async def test_provider_confirmation_expires_a_stale_order_in_its_own_tenant(
    client: AsyncClient,
    user_headers: UserHeaders,
    billing: dict[str, Any],
    db: Database,
    audit: InMemoryAuditLogger,
    clock: FakeClock,
    notifier: InMemoryNotifier,
) -> None:
    order = (await _order(client, _in(ORG, "admin", user_headers, 7), billing)).json()
    clock.advance(minutes=31)
    audit.events.clear()

    async for session in db.session():
        use_case = ConfirmPayment(SqlAlchemyUnitOfWork(session), audit, clock, notifier)
        with pytest.raises(OrderNotPayableError):
            await use_case.execute_by_provider_payment_id(
                await _provider_payment_id(db, order["id"]), source="webhook"
            )

    assert [(e.action, e.tenant_id) for e in audit.events] == [("payment.order.expired", ORG)]
    assert await _balance(client, _in(ORG, "admin", user_headers, 7)) == 0


async def test_locate_by_provider_payment_id_is_ambiguous_across_tenants(db: Database) -> None:
    async for session in db.session():
        for tenant in (7, ORG):
            session.add(_order_record(tenant, provider_payment_id="pix-repetido"))
        session.add(_order_record(8, provider_payment_id="pix-unico"))
        await session.commit()

        orders = SqlAlchemyOrderRepository(session)
        assert await orders.locate_by_provider_payment_id("pix-repetido") is None
        located = await orders.locate_by_provider_payment_id("pix-unico")
        assert located is not None and located.tenant_id == 8
        assert await orders.locate_by_provider_payment_id("pix-nenhum") is None


def _order_record(tenant_id: int, *, provider_payment_id: str) -> OrderRecord:
    return OrderRecord(
        tenant_id=tenant_id,
        id=uuid.uuid4(),
        user_id=7,
        package_id=1,
        credits=5,
        amount_cents=2500,
        status=OrderStatus.PENDING,
        provider="sandbox",
        provider_payment_id=provider_payment_id,
        idempotency_key=uuid.uuid4().hex,
        billing_name="x",
        billing_email="x@example.com",
        billing_phone="71998765432",
        billing_cpf_masked="***.982.247-**",
        billing_cep="40110100",
        billing_street="x",
        billing_number="1",
        billing_district="x",
        billing_city="x",
        billing_state="BA",
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )


# O tenant é parâmetro obrigatório, sem default, em toda porta de repositório


@pytest.mark.parametrize(
    "port",
    [OrderRepository, WalletRepository, SqlAlchemyOrderRepository, SqlAlchemyWalletRepository],
)
def test_every_repository_method_requires_a_tenant_without_default(port: type) -> None:
    # A busca pelo id do provedor é a única sem tenant: o webhook do PIX não o traz
    exempt = {"locate_by_provider_payment_id"}
    methods = [
        (name, fn)
        for name, fn in inspect.getmembers(port, inspect.isfunction)
        if not name.startswith("_") and name not in exempt
    ]
    assert methods
    for name, fn in methods:
        param = inspect.signature(fn).parameters.get("tenant_id")
        assert param is not None, f"{port.__name__}.{name} sem tenant_id"
        assert param.default is inspect.Parameter.empty, f"{port.__name__}.{name} com default"
