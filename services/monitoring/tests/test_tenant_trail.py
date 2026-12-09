"""Tenant nos eventos de auditoria e trilha por organização (#110, RF20)"""

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from structlog.testing import capture_logs

from monitoring_service.adapters.memory_repo import InMemoryAuditEventRepository
from monitoring_service.chain import GENESIS, canonical_event, chain_hash
from monitoring_service.use_cases.verify_chain import VerifyChain
from veriditi_common.audit import AuditEvent, AuditOutcome
from veriditi_common.db import Database
from veriditi_common.security import (
    INTERNAL_TOKEN_HEADER,
    TENANT_ID_HEADER,
    TENANT_ROLE_HEADER,
    USER_EMAIL_HEADER,
    USER_ID_HEADER,
)
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR

from .conftest import TOKEN

AT = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
ORG_A = ORG_TENANT_ID_FLOOR + 1
ORG_B = ORG_TENANT_ID_FLOOR + 2
Headers = dict[str, str]


def _headers(user_id: int, tenant_id: int, role: str) -> Headers:
    """O que o gateway injeta depois de validar o JWT (claims tid/trole)"""
    return {
        INTERNAL_TOKEN_HEADER: TOKEN,
        USER_ID_HEADER: str(user_id),
        USER_EMAIL_HEADER: "pessoa@example.com",
        TENANT_ID_HEADER: str(tenant_id),
        TENANT_ROLE_HEADER: role,
    }


def _event(**overrides: Any) -> AuditEvent:
    values: dict[str, Any] = {
        "service": "auth",
        "action": "auth.membership.added",
        "outcome": AuditOutcome.SUCCESS,
        "request_id": None,
        "actor_id": 7,
    }
    return AuditEvent(**(values | overrides))


def _canonical(**overrides: Any) -> bytes:
    values: dict[str, Any] = {
        "event_id": UUID(int=1),
        "occurred_at": AT,
        "received_at": AT,
        "service": "auth",
        "action": "auth.user.registered",
        "outcome": "success",
        "actor_id": None,
        "actor_ip": None,
        "request_id": None,
        "resource_type": None,
        "resource_id": None,
        "metadata": None,
    }
    return canonical_event(**(values | overrides))


def test_canonical_json_omits_a_null_tenant() -> None:
    """A chave some quando nulo: o JSON (e o hash) dos eventos antigos não muda"""
    raw = _canonical()
    assert b"tenant_id" not in raw
    assert raw == _canonical(tenant_id=None)
    # Congelado: se este JSON mudar, toda cadeia já gravada deixa de verificar
    assert raw == (
        b'{"action":"auth.user.registered","actor_id":null,"actor_ip":null,'
        b'"event_id":"00000000-0000-0000-0000-000000000001","metadata":{},'
        b'"occurred_at":"2026-12-09T12:00:00.000000Z","outcome":"success",'
        b'"received_at":"2026-12-09T12:00:00.000000Z","request_id":null,'
        b'"resource_id":null,"resource_type":null,"service":"auth"}'
    )


def test_any_change_of_tenant_changes_the_hash() -> None:
    none = chain_hash(GENESIS, _canonical())
    a = chain_hash(GENESIS, _canonical(tenant_id=ORG_A))
    b = chain_hash(GENESIS, _canonical(tenant_id=ORG_B))

    assert b'"tenant_id":%d' % ORG_A in _canonical(tenant_id=ORG_A)
    assert len({none, a, b}) == 3


async def test_chain_without_tenant_still_verifies_and_with_tenant_too() -> None:
    repo = InMemoryAuditEventRepository()
    await repo.add(_event(), received_at=AT)
    await repo.add(_event(tenant_id=ORG_A), received_at=AT)
    await repo.add(_event(), received_at=AT)

    result = await VerifyChain(repo).execute()

    assert (result.valid, result.checked) == (True, 3)
    assert [row.tenant_id for row in repo.rows] == [None, ORG_A, None]


@pytest.mark.parametrize("tampered", [None, ORG_A, ORG_B], ids=["tirado", "igual", "trocado"])
async def test_tampering_the_tenant_breaks_at_the_right_id(tampered: int | None) -> None:
    repo = InMemoryAuditEventRepository()
    for _ in range(2):
        await repo.add(_event(), received_at=AT)
    await repo.add(_event(tenant_id=ORG_A), received_at=AT)
    await repo.add(_event(), received_at=AT)

    repo.rows[2] = replace(repo.rows[2], tenant_id=tampered)
    result = await VerifyChain(repo).execute()

    if tampered == ORG_A:
        assert result.valid is True
    else:
        assert (result.valid, result.broken_id, result.reason) == (False, 3, "hash")


async def test_tenant_added_to_an_old_event_breaks_the_chain() -> None:
    repo = InMemoryAuditEventRepository()
    for _ in range(3):
        await repo.add(_event(), received_at=AT)

    repo.rows[1] = replace(repo.rows[1], tenant_id=ORG_A)
    result = await VerifyChain(repo).execute()

    assert (result.valid, result.broken_id, result.reason) == (False, 2, "hash")


async def _post(client: AsyncClient, headers: Headers, **overrides: Any) -> None:
    body = _event(**overrides).model_dump(mode="json")
    assert (await client.post("/internal/events", json=body, headers=headers)).status_code == 202


async def test_api_detects_a_tenant_changed_in_the_database(
    client: AsyncClient, auth_headers: Headers, db: Database
) -> None:
    await _post(client, auth_headers)
    await _post(client, auth_headers, tenant_id=ORG_A)
    await _post(client, auth_headers, tenant_id=ORG_A)
    assert (await client.get("/internal/audit/verify-chain", headers=auth_headers)).json()[
        "valid"
    ] is True

    async with db.engine.begin() as conn:
        await conn.execute(text(f"UPDATE audit_events SET tenant_id = {ORG_B} WHERE id = 2"))

    broken = (await client.get("/internal/audit/verify-chain", headers=auth_headers)).json()
    assert (broken["valid"], broken["broken_id"], broken["reason"]) == (False, 2, "hash")


async def test_ingest_stores_and_returns_the_tenant(
    client: AsyncClient, auth_headers: Headers
) -> None:
    await _post(client, auth_headers, tenant_id=ORG_A)
    await _post(client, auth_headers)

    items = (await client.get("/internal/events", headers=auth_headers)).json()["items"]

    assert [i["tenant_id"] for i in items] == [ORG_A, None]


async def test_body_without_tenant_is_null_not_the_request_tenant(
    client: AsyncClient, auth_headers: Headers
) -> None:
    """O POST /internal/events não herda nada: o corpo sem a chave grava NULL"""
    body = _event().model_dump(mode="json")
    del body["tenant_id"]

    resp = await client.post(
        "/internal/events", json=body, headers=auth_headers | {TENANT_ID_HEADER: str(ORG_A)}
    )

    assert resp.status_code == 202
    items = (await client.get("/internal/events", headers=auth_headers)).json()["items"]
    assert items[0]["tenant_id"] is None


@pytest.mark.parametrize("value", [0, -5, 2**63, "x"])
async def test_ingest_rejects_an_invalid_tenant(
    client: AsyncClient, auth_headers: Headers, value: Any
) -> None:
    body = _event().model_dump(mode="json") | {"tenant_id": value}

    resp = await client.post("/internal/events", json=body, headers=auth_headers)

    assert resp.status_code == 422


async def test_list_events_filters_by_tenant(client: AsyncClient, auth_headers: Headers) -> None:
    await _post(client, auth_headers, tenant_id=ORG_A)
    await _post(client, auth_headers, tenant_id=ORG_B)
    await _post(client, auth_headers)

    only_a = (await client.get(f"/internal/events?tenant_id={ORG_A}", headers=auth_headers)).json()[
        "items"
    ]

    assert [i["tenant_id"] for i in only_a] == [ORG_A]
    assert (
        await client.get("/internal/events?tenant_id=0", headers=auth_headers)
    ).status_code == 422


async def test_conflicting_resend_of_the_tenant_is_reported(
    client: AsyncClient, auth_headers: Headers
) -> None:
    same = {"event_id": UUID(int=5), "occurred_at": AT}
    await _post(client, auth_headers, tenant_id=ORG_A, **same)
    with capture_logs() as logs:
        await _post(client, auth_headers, tenant_id=ORG_B, **same)

    conflict = [e for e in logs if e["event"] == "audit_event_conflict"]
    assert [e["fields"] for e in conflict] == [["tenant_id"]]


async def test_tenant_trail_is_scoped_to_the_active_tenant(
    client: AsyncClient, auth_headers: Headers
) -> None:
    await _post(client, auth_headers, tenant_id=ORG_A, actor_id=7, resource_id="1")
    await _post(client, auth_headers, tenant_id=ORG_B, actor_id=8)
    await _post(
        client,
        auth_headers,
        tenant_id=ORG_A,
        actor_id=9,
        action="auth.membership.removed",
        metadata={"member_user_id": 3},
    )
    await _post(client, auth_headers, actor_id=7, action="auth.session.login_succeeded")

    resp = await client.get("/audit/tenant", headers=_headers(7, ORG_A, "admin"))

    assert resp.status_code == 200
    page = resp.json()
    assert [(i["actor_id"], i["action"]) for i in page["items"]] == [
        (9, "auth.membership.removed"),
        (7, "auth.membership.added"),
    ]
    assert page["next_cursor"] is None
    # Mesmo formato do /audit/me, mais actor_id; sem metadata, e-mail nem nome
    assert set(page["items"][0]) == {
        "id",
        "occurred_at",
        "action",
        "label",
        "outcome",
        "ip",
        "resource_type",
        "resource_id",
        "actor_id",
    }
    assert "member_user_id" not in json.dumps(page)


async def test_tenant_trail_paginates_by_id_and_filters_by_action(
    client: AsyncClient, auth_headers: Headers
) -> None:
    for _ in range(3):
        await _post(client, auth_headers, tenant_id=ORG_A)
    await _post(client, auth_headers, tenant_id=ORG_A, action="auth.membership.removed")
    admin = _headers(7, ORG_A, "admin")

    first = (await client.get("/audit/tenant?limit=2", headers=admin)).json()
    rest = (
        await client.get(f"/audit/tenant?limit=2&cursor={first['next_cursor']}", headers=admin)
    ).json()
    only = (await client.get("/audit/tenant?action=auth.membership.removed", headers=admin)).json()

    ids = [i["id"] for i in first["items"] + rest["items"]]
    assert ids == [4, 3, 2, 1]
    assert first["next_cursor"] == 3
    assert rest["next_cursor"] is None
    assert [i["action"] for i in only["items"]] == ["auth.membership.removed"]


async def test_member_cannot_read_the_tenant_trail(
    client: AsyncClient, auth_headers: Headers
) -> None:
    await _post(client, auth_headers, tenant_id=ORG_A)

    resp = await client.get("/audit/tenant", headers=_headers(7, ORG_A, "member"))

    assert resp.status_code == 403
    assert "items" not in resp.json()


async def test_tenant_trail_needs_the_gateway_context(
    client: AsyncClient, auth_headers: Headers
) -> None:
    assert (await client.get("/audit/tenant")).status_code == 401
    # Token interno sem usuário nem tenant: o gateway sempre os injeta
    assert (await client.get("/audit/tenant", headers=auth_headers)).status_code == 401


async def test_admin_of_one_organization_never_sees_the_other(
    client: AsyncClient, auth_headers: Headers
) -> None:
    """IDOR: o tenant vem só do header injetado, nunca da query"""
    await _post(client, auth_headers, tenant_id=ORG_A, actor_id=1)
    await _post(client, auth_headers, tenant_id=ORG_B, actor_id=2)
    admin_a = _headers(1, ORG_A, "admin")
    admin_b = _headers(2, ORG_B, "admin")

    own = (await client.get("/audit/tenant", headers=admin_a)).json()
    forged = (await client.get(f"/audit/tenant?tenant_id={ORG_B}", headers=admin_a)).json()
    other = (await client.get("/audit/tenant", headers=admin_b)).json()

    assert [i["actor_id"] for i in own["items"]] == [1]
    # Ignorado: com tenant_id=B na query a resposta continua sendo a da organização A
    assert forged == own
    assert [i["actor_id"] for i in other["items"]] == [2]
    # Cursor de outra organização não vaza linhas: só devolve eventos do próprio tenant
    after = (await client.get("/audit/tenant?cursor=99", headers=admin_a)).json()
    assert [i["actor_id"] for i in after["items"]] == [1]


async def test_personal_admin_reads_only_the_personal_tenant(
    client: AsyncClient, auth_headers: Headers
) -> None:
    await _post(client, auth_headers, tenant_id=7, actor_id=7)
    await _post(client, auth_headers, tenant_id=ORG_A, actor_id=7)

    items = (await client.get("/audit/tenant", headers=_headers(7, 7, "admin"))).json()["items"]

    assert len(items) == 1


async def test_my_activity_still_lists_the_user_events_in_any_tenant(
    client: AsyncClient, auth_headers: Headers
) -> None:
    await _post(client, auth_headers, tenant_id=ORG_A, actor_id=7)
    await _post(client, auth_headers, tenant_id=ORG_B, actor_id=7)
    await _post(client, auth_headers, actor_id=7, action="auth.session.login_succeeded")
    await _post(client, auth_headers, tenant_id=ORG_A, actor_id=8)

    items = (await client.get("/audit/me", headers=_headers(7, 7, "admin"))).json()["items"]

    assert len(items) == 3
    assert "actor_id" not in items[0]
