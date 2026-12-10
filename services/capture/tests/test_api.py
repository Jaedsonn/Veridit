"""POST/GET /captures (#29): saga de débito, fila e consulta do dono"""

from typing import Any

from httpx import AsyncClient

from veriditi_common.audit import AuditOutcome, InMemoryAuditLogger
from veriditi_common.security import INTERNAL_TOKEN_HEADER

from .conftest import gateway_headers

TOKEN = "test-internal-token-0123456789"


def _user(user_id: int = 7, key: str | None = "chave-0001") -> dict[str, str]:
    headers = gateway_headers(user_id, f"u{user_id}@x.com", **{"X-Forwarded-For": "203.0.113.9"})
    if key:
        headers["Idempotency-Key"] = key
    return headers


def _body(**overrides: Any) -> dict[str, Any]:
    return {
        "type": "screenshot",
        "title": "Publicação ofensiva",
        "url": "https://exemplo.com.br/post/1",
        **overrides,
    }


async def test_request_debits_saves_queued_and_enqueues(
    client: AsyncClient, credits: Any, queue: Any, audit: InMemoryAuditLogger
) -> None:
    res = await client.post("/captures", json=_body(notes="  print do post  "), headers=_user())

    assert res.status_code == 202, res.text
    body = res.json()
    assert body["status"] == "queued"
    assert body["credits_charged"] == 1
    assert body["title"] == "Publicação ofensiva"
    assert body["notes"] == "print do post"
    assert credits.debits == {body["id"]: 1}
    # Conta pessoal: o tenant do contexto é o usuário
    assert credits.debit_tenants == {body["id"]: 7}
    assert credits.debit_actors == {body["id"]: 7}
    assert queue.jobs == [(body["id"], "u7@x.com")]
    assert body["created_by_user_id"] == 7
    [event] = [e for e in audit.events if e.action == "capture.capture.requested"]
    assert event.actor_id == 7
    assert event.metadata == {"type": "screenshot", "credits": 1}

    video = await client.post(
        "/captures", json=_body(type="video"), headers=_user(key="chave-0002")
    )
    assert video.json()["credits_charged"] == 3


async def test_request_in_an_organization_debits_its_wallet_as_the_member(
    client: AsyncClient, credits: Any, queue: Any
) -> None:
    org = 10**15 + 3
    headers = {**_user(9), "X-Tenant-Id": str(org), "X-Tenant-Role": "member"}

    res = await client.post("/captures", json=_body(), headers=headers)

    assert res.status_code == 202, res.text
    capture_id = res.json()["id"]
    assert credits.debit_tenants == {capture_id: org}
    assert credits.debit_actors == {capture_id: 9}
    assert res.json()["created_by_user_id"] == 9


async def test_same_key_returns_the_same_capture_without_charging_again(
    client: AsyncClient, credits: Any, queue: Any
) -> None:
    first = await client.post("/captures", json=_body(), headers=_user())
    again = await client.post("/captures", json=_body(), headers=_user())
    other = await client.post("/captures", json=_body(title="Outro"), headers=_user())

    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert len(credits.debits) == 1
    assert len(queue.jobs) == 1
    assert other.status_code == 409
    assert other.json()["detail"]["code"] == "idempotency_key_reused"


async def test_without_balance_is_402_and_nothing_is_saved(
    client: AsyncClient, credits: Any, queue: Any
) -> None:
    credits.balance = 0

    res = await client.post("/captures", json=_body(), headers=_user())

    assert res.status_code == 402
    assert res.json()["detail"]["code"] == "insufficient_credits"
    assert queue.jobs == []
    assert (await client.get("/captures", headers=_user())).json()["items"] == []


async def test_internal_addresses_are_blocked_before_charging(
    client: AsyncClient, credits: Any
) -> None:
    res = await client.post("/captures", json=_body(url="http://169.254.169.254/"), headers=_user())

    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "blocked_url"
    assert credits.debits == {}


async def test_queue_down_fails_the_capture_and_refunds(
    client: AsyncClient, credits: Any, queue: Any, audit: InMemoryAuditLogger
) -> None:
    queue.down = True

    res = await client.post("/captures", json=_body(), headers=_user())

    assert res.status_code == 503
    assert res.json()["detail"]["code"] == "capture_unavailable"
    assert credits.balance == 10
    [capture] = (await client.get("/captures", headers=_user())).json()["items"]
    assert (capture["status"], capture["error_code"]) == ("failed", "queue_unavailable")
    failed = [e for e in audit.events if e.action == "capture.capture.failed"]
    assert [e.outcome for e in failed] == [AuditOutcome.FAILURE]


async def test_payment_down_is_503_without_saving(client: AsyncClient, credits: Any) -> None:
    credits.down = True
    res = await client.post("/captures", json=_body(), headers=_user())
    assert res.status_code == 503
    assert (await client.get("/captures", headers=_user())).json()["items"] == []


async def test_validation(client: AsyncClient) -> None:
    for body, headers in [
        (_body(type="pdf"), _user()),
        (_body(title=""), _user()),
        (_body(title="x" * 121), _user()),
        (_body(url="ftp://exemplo.com"), _user()),
        (_body(url="nao-e-url"), _user()),
        (_body(extra=1), _user()),
        (_body(), _user(key=None)),
        (_body(), _user(key="curta")),
        (_body(duration_seconds=20), _user()),
        (_body(type="video", duration_seconds=9), _user()),
        (_body(type="video", duration_seconds=61), _user()),
        (_body(device="tablet"), _user()),
    ]:
        res = await client.post("/captures", json=body, headers=headers)
        assert res.status_code == 422, (body, headers, res.text)


async def test_list_and_get_are_only_mine(client: AsyncClient, clock: Any) -> None:
    ids = []
    for i in range(3):
        res = await client.post("/captures", json=_body(), headers=_user(key=f"chave-000{i}"))
        ids.append(res.json()["id"])
        clock.advance(minutes=1)
    await client.post("/captures", json=_body(), headers=_user(8))

    page = (await client.get("/captures?limit=2", headers=_user())).json()
    rest = (
        await client.get(f"/captures?limit=2&cursor={page['next_cursor']}", headers=_user())
    ).json()

    assert [c["id"] for c in page["items"]] == [ids[2], ids[1]]
    assert [c["id"] for c in rest["items"]] == [ids[0]]
    assert (await client.get(f"/captures/{ids[0]}", headers=_user())).status_code == 200
    stranger = await client.get(f"/captures/{ids[0]}", headers=_user(8))
    assert stranger.status_code == 404
    assert stranger.json()["detail"]["code"] == "capture_not_found"
    assert (await client.get("/captures?cursor=lixo", headers=_user())).status_code == 422


ORG = 10**15 + 3


def _in_org(user_id: int, key: str | None = None, role: str = "member") -> dict[str, str]:
    """O que o gateway injeta com o contexto da organização ativo (#105, #106)"""
    return {**_user(user_id, key), "X-Tenant-Id": str(ORG), "X-Tenant-Role": role}


async def test_members_see_every_capture_of_the_organization(
    client: AsyncClient, clock: Any
) -> None:
    """RF26: a captura é do tenant; outro membro lista e abre, e sabe quem pediu"""
    by_ana = await client.post(
        "/captures", json=_body(), headers=_in_org(7, "chave-ana-01", "admin")
    )
    clock.advance(minutes=1)
    by_bruno = await client.post("/captures", json=_body(), headers=_in_org(9, "chave-bruno-01"))
    # A captura pessoal da Ana não aparece no contexto da organização, e vice-versa
    personal = await client.post("/captures", json=_body(), headers=_user(7, "chave-pessoal-01"))

    listed = (await client.get("/captures", headers=_in_org(9))).json()["items"]
    assert [(c["id"], c["created_by_user_id"]) for c in listed] == [
        (by_bruno.json()["id"], 9),
        (by_ana.json()["id"], 7),
    ]
    opened = await client.get(f"/captures/{by_ana.json()['id']}", headers=_in_org(9))
    assert opened.status_code == 200
    mine = (await client.get("/captures", headers=_user(7))).json()["items"]
    assert [c["id"] for c in mine] == [personal.json()["id"]]


async def test_capture_of_another_tenant_is_404_on_every_route(client: AsyncClient) -> None:
    """IDOR: o id da captura da organização não abre na conta pessoal de quem é membro, nem em
    outra organização; a resposta é igual à de um id inexistente"""
    created = await client.post(
        "/captures", json=_body(), headers=_in_org(7, "chave-org-001", "admin")
    )
    capture_id = created.json()["id"]
    other_org = {**_user(7), "X-Tenant-Id": str(ORG + 1), "X-Tenant-Role": "admin"}

    for headers in (_user(7), _user(8), other_org):
        res = await client.get(f"/captures/{capture_id}", headers=headers)
        assert (res.status_code, res.json()["detail"]["code"]) == (404, "capture_not_found")
        assert (await client.get("/captures", headers=headers)).json()["items"] == []


async def test_same_idempotency_key_in_two_tenants_are_two_captures(
    client: AsyncClient, credits: Any
) -> None:
    """A UNIQUE é (tenant_id, idempotency_key): a chave da conta pessoal não colide com a da
    organização, e cada uma debita a sua carteira"""
    personal = await client.post("/captures", json=_body(), headers=_user(7, "mesma-chave"))
    in_org = await client.post("/captures", json=_body(), headers=_in_org(7, "mesma-chave"))

    assert (personal.status_code, in_org.status_code) == (202, 202)
    assert personal.json()["id"] != in_org.json()["id"]
    assert credits.debit_tenants == {personal.json()["id"]: 7, in_org.json()["id"]: ORG}


async def test_captures_need_the_tenant_context(client: AsyncClient) -> None:
    """Sem o tenant do gateway, nada de captura (o serviço não adivinha o contexto)"""
    headers = _user(7, "chave-sem-tenant")
    del headers["X-Tenant-Id"]
    assert (await client.post("/captures", json=_body(), headers=headers)).status_code == 401
    assert (await client.get("/captures", headers=headers)).status_code == 401


async def test_prices_and_session(client: AsyncClient) -> None:
    assert (await client.get("/captures/prices", headers=_user())).json() == {
        "screenshot": 1,
        "video": 3,
    }
    assert (
        await client.get("/captures", headers={INTERNAL_TOKEN_HEADER: TOKEN})
    ).status_code == 401
