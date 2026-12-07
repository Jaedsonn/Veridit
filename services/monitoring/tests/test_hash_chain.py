"""Encadeamento de hash da trilha (#34): cada evento prende o anterior"""

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from monitoring_service.adapters.memory_repo import InMemoryAuditEventRepository
from monitoring_service.chain import GENESIS, canonical_event, chain_hash
from monitoring_service.use_cases.verify_chain import VerifyChain
from veriditi_common.audit import AuditEvent, AuditOutcome
from veriditi_common.db import Database
from veriditi_common.security import INTERNAL_TOKEN_HEADER, USER_EMAIL_HEADER, USER_ID_HEADER

TOKEN = "test-internal-token-0123456789"
AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
VERIFY = "/internal/audit/verify-chain"
Headers = dict[str, str]


def _event(**overrides: Any) -> AuditEvent:
    values: dict[str, Any] = {
        "service": "auth",
        "action": "auth.session.login_succeeded",
        "outcome": AuditOutcome.SUCCESS,
        "request_id": None,
        "actor_id": 7,
    }
    return AuditEvent(**(values | overrides))


async def _repo(count: int) -> InMemoryAuditEventRepository:
    repo = InMemoryAuditEventRepository()
    for _ in range(count):
        await repo.add(_event(), received_at=AT)
    return repo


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


def test_canonical_json_is_stable_and_explicit() -> None:
    raw = _canonical(metadata={"b": 1, "a": "ç"})
    assert raw == _canonical(metadata={"a": "ç", "b": 1})
    assert b'"metadata":{"a":"\\u00e7","b":1}' in raw
    # O mesmo instante em outro fuso é o mesmo evento
    other_zone = datetime(2026, 12, 7, 9, 0, tzinfo=UTC).astimezone()
    assert _canonical(occurred_at=AT) == _canonical(occurred_at=AT.astimezone(other_zone.tzinfo))
    assert b'"occurred_at":"2026-12-07T12:00:00.000000Z"' in raw
    # Vazio e ausente são iguais, como no banco ({} vira NULL)
    assert _canonical(metadata={}) == _canonical(metadata=None)


def test_floats_survive_the_mysql_double_rounding() -> None:
    """O JSON do MySQL devolve o double com 16 dígitos: o hash não pode depender disso"""
    assert _canonical(metadata={"x": 0.1 + 0.2}) == _canonical(metadata={"x": 0.3})


def test_hash_is_sha256_of_prev_and_canonical() -> None:
    raw = _canonical()
    assert chain_hash(GENESIS, raw) == hashlib.sha256(GENESIS.encode() + raw).hexdigest()


async def test_events_chain_from_genesis() -> None:
    repo = await _repo(3)

    assert repo.rows[0].prev_hash == GENESIS
    assert [r.prev_hash for r in repo.rows[1:]] == [r.hash for r in repo.rows[:-1]]
    result = await VerifyChain(repo, batch=2).execute()
    assert (result.valid, result.checked, result.last_id) == (True, 3, 3)
    assert result.last_hash == repo.rows[-1].hash


@pytest.mark.parametrize(
    ("tamper", "broken_id", "reason"),
    [
        (lambda rows: rows.__setitem__(1, replace(rows[1], actor_id=99)), 2, "hash"),
        (lambda rows: rows.pop(1), 3, "prev_hash"),
        # Corte do fim: só a cabeça denuncia
        (lambda rows: rows.pop(), 4, "head"),
    ],
    ids=["alterado", "apagado-no-meio", "fim-cortado"],
)
async def test_tampering_points_to_the_first_broken_event(
    tamper: Any, broken_id: int, reason: str
) -> None:
    repo = await _repo(4)
    head = await repo.head()
    tamper(repo.rows)
    repo.head = lambda: _const(head)  # type: ignore[method-assign]

    result = await VerifyChain(repo).execute()

    assert (result.valid, result.broken_id, result.reason) == (False, broken_id, reason)


async def _const(value: Any) -> Any:
    return value


async def test_verify_from_the_middle_uses_the_previous_hash() -> None:
    repo = await _repo(5)
    result = await VerifyChain(repo).execute(from_id=3)
    assert (result.valid, result.checked, result.last_id) == (True, 3, 5)


async def test_empty_trail_is_valid() -> None:
    result = await VerifyChain(InMemoryAuditEventRepository()).execute()
    assert (result.valid, result.checked, result.last_id) == (True, 0, None)


async def _post(client: AsyncClient, headers: Headers, **overrides: Any) -> None:
    body = _event(**overrides).model_dump(mode="json")
    assert (await client.post("/internal/events", json=body, headers=headers)).status_code == 202


async def test_api_detects_a_row_changed_in_the_database(
    client: AsyncClient, auth_headers: Headers, db: Database
) -> None:
    for _ in range(3):
        await _post(client, auth_headers, metadata={"amount": 1.5})

    ok = (await client.get(VERIFY, headers=auth_headers)).json()
    assert ok["valid"] is True
    assert ok["checked"] == 3
    assert len(ok["last_hash"]) == 64

    # Quem tem acesso direto ao banco muda um evento antigo
    async with db.engine.begin() as conn:
        await conn.execute(
            text("UPDATE audit_events SET action = 'auth.user.deleted' WHERE id = 2")
        )

    broken = (await client.get(VERIFY, headers=auth_headers)).json()
    first = (await client.get("/internal/events?limit=1", headers=auth_headers)).json()
    assert broken == {
        "valid": False,
        "checked": 1,
        "last_id": 1,
        "last_hash": first["items"][0]["hash"],
        "broken_id": 2,
        "reason": "hash",
    }
    assert (await client.get(VERIFY, headers={})).status_code == 401


async def test_my_activity_shows_only_my_events_in_plain_language(
    client: AsyncClient, auth_headers: Headers
) -> None:
    await _post(client, auth_headers, actor_id=7, actor_ip="203.0.113.7", metadata={"k": "v"})
    await _post(client, auth_headers, actor_id=7, action="auth.mfa.failed", outcome="failure")
    await _post(client, auth_headers, actor_id=8)
    await _post(client, auth_headers, actor_id=7, service="payment", action="payment.order.paid")
    me = {INTERNAL_TOKEN_HEADER: TOKEN, USER_ID_HEADER: "7", USER_EMAIL_HEADER: "a@x.com"}

    first = (await client.get("/audit/me?limit=2", headers=me)).json()
    rest = (await client.get(f"/audit/me?cursor={first['next_cursor']}", headers=me)).json()

    assert [i["label"] for i in first["items"]] == [
        "Pagamento confirmado",
        "Código do segundo fator incorreto",
    ]
    assert [i["label"] for i in rest["items"]] == ["Entrou na conta"]
    assert rest["items"][0]["ip"] == "203.0.113.7"
    assert "metadata" not in rest["items"][0]
    assert rest["next_cursor"] is None

    only = (await client.get("/audit/me?action=payment.order.paid", headers=me)).json()
    assert [i["action"] for i in only["items"]] == ["payment.order.paid"]
    assert (await client.get("/audit/me", headers=auth_headers)).status_code == 401
