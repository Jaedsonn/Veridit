"""QA adversarial da #104: autorização, IDOR, entradas estranhas e vazamentos"""

import json
from typing import Any

import pytest
from httpx import AsyncClient, Response

from auth_service.domain.cnpj import CNPJ_PATTERN, parse_cnpj
from auth_service.domain.errors import InvalidCnpjError
from auth_service.models import Organization, RevokeReason, UserStatus
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR, Role

from .conftest import RenderedLogs
from .test_s2_104_organizations import (
    CNPJ,
    OTHER_CNPJ,
    Team,
    _add,
    _as,
    _count,
    _create,
    _roles,
    _user,
    team,
)

__all__ = ["team"]


def _routes(org: int, target: int) -> list[tuple[str, str, dict[str, str] | None]]:
    base = f"/organizations/{org}"
    return [
        ("GET", f"{base}/members", None),
        ("POST", f"{base}/members", {"email": "carla@example.com", "role": "admin"}),
        ("PATCH", f"{base}/members/{target}", {"role": "member"}),
        ("DELETE", f"{base}/members/{target}", None),
        ("POST", f"{base}/leave", None),
    ]


async def _call(
    client: AsyncClient, actor: int, method: str, url: str, body: dict[str, Any] | None
) -> Response:
    return await client.request(method, url, json=body, headers=_as(actor))


def _fingerprint(res: Response) -> tuple[int, bytes, list[str]]:
    return res.status_code, res.content, sorted(res.headers.keys())


async def test_foreign_missing_and_foreign_personal_are_indistinguishable(
    client: AsyncClient, team: Team
) -> None:
    """Mesmo status, mesmos bytes e mesmos nomes de header, com alvo existente ou não"""
    foreign = _routes(team.org, team.ana)
    variants = [
        _routes(team.org + 999, team.ana),
        _routes(team.ana, team.ana),  # tenant pessoal de outra pessoa
        _routes(team.org, 987654),  # alvo que não é membro: não pode virar member_not_found
    ]
    for index, (method, url, body) in enumerate(foreign):
        reference = _fingerprint(await _call(client, team.carla, method, url, body))
        assert reference[0] == 404
        for variant in variants:
            other_method, other_url, other_body = variant[index]
            res = await _call(client, team.carla, other_method, other_url, other_body)
            assert _fingerprint(res) == reference, (other_method, other_url)


async def test_admin_of_one_organization_has_no_power_over_another(
    client: AsyncClient, db: Database, team: Team
) -> None:
    other = await _create(client, team.carla, cnpj=OTHER_CNPJ)
    before = await _roles(db, team.org)

    for method, url, body in _routes(team.org, team.bruno):
        res = await _call(client, team.carla, method, url, body)
        assert res.status_code == 404, (method, url, res.text)
    # Alvo de outra organização dentro da própria: não é membro dela
    for method, body in (("PATCH", {"role": "admin"}), ("DELETE", None)):
        res = await _call(
            client, team.carla, method, f"/organizations/{other}/members/{team.bruno}", body
        )
        assert res.status_code == 404
        assert res.json()["detail"]["code"] == "member_not_found"

    assert await _roles(db, team.org) == before
    assert await _roles(db, other) == {team.carla: Role.ADMIN}


async def test_demoted_and_removed_admins_lose_access_at_once(
    client: AsyncClient, db: Database, team: Team
) -> None:
    assert (await _add(client, team.ana, team.org, "carla@example.com", "admin")).status_code == 201
    demote = await client.patch(
        f"{team.url}/members/{team.carla}", json={"role": "member"}, headers=_as(team.ana)
    )
    assert demote.status_code == 200

    # Headers de tenant forjados dizendo "admin" não contam: o papel vem do banco
    forged = _as(team.carla) | {"X-Tenant-Id": str(team.org), "X-Tenant-Role": "admin"}
    res = await client.delete(f"{team.url}/members/{team.ana}", headers=forged)
    assert res.status_code == 403
    listing = await client.get(f"{team.url}/members", headers=forged)
    assert all("email" not in m for m in listing.json())

    assert (
        await client.delete(f"{team.url}/members/{team.carla}", headers=_as(team.ana))
    ).status_code == 204
    for method, url, body in _routes(team.org, team.bruno):
        assert (await _call(client, team.carla, method, url, body)).status_code == 404
    assert (await client.get("/organizations", headers=_as(team.carla))).json() == []
    assert await _roles(db, team.org) == {team.ana: Role.ADMIN, team.bruno: Role.MEMBER}


@pytest.mark.parametrize(
    "extra",
    [
        {"id": 5},
        {"role": "admin"},
        {"created_by_user_id": 1},
        {"tenant_id": ORG_TENANT_ID_FLOOR},
        {"kind": "person"},
    ],
)
async def test_mass_assignment_is_rejected_on_create(
    client: AsyncClient, db: Database, extra: dict[str, Any]
) -> None:
    ana = await _user(db, "ana@example.com")

    res = await client.post(
        "/organizations", json={"cnpj": CNPJ, "legal_name": "X", **extra}, headers=_as(ana)
    )

    assert res.status_code == 422
    assert await _count(db, Organization) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"email": "carla@example.com", "role": "admin", "user_id": 1},
        {"email": "carla@example.com", "role": "admin", "added_by_user_id": 99},
        {"email": "carla@example.com", "role": "owner"},
        {"email": "carla@example.com", "role": "viewer"},
        {"email": "carla@example.com", "role": "ADMIN"},
        {"email": "carla@example.com"},
        {"user_id": 3, "role": "member"},
    ],
)
async def test_member_payload_abuse_is_422_and_writes_nothing(
    client: AsyncClient, db: Database, team: Team, body: dict[str, Any]
) -> None:
    res = await client.post(f"{team.url}/members", json=body, headers=_as(team.ana))

    assert res.status_code == 422
    assert team.carla not in await _roles(db, team.org)


@pytest.mark.parametrize(
    "bad", ["0", "-1", str(2**63), str(10**30), "abc", "1e15", "1;DROP", "0x10", "%00"]
)
async def test_edge_ids_never_reach_the_database_as_500(
    client: AsyncClient, team: Team, bad: str
) -> None:
    for url in (f"/organizations/{bad}/members", f"{team.url}/members/{bad}"):
        res = await client.delete(url, headers=_as(team.ana))
        assert res.status_code in (404, 405, 422), (url, res.status_code, res.text)


async def test_largest_bigint_id_is_a_plain_404(client: AsyncClient, team: Team) -> None:
    for method, url, body in _routes(2**63 - 1, 2**63 - 1):
        res = await _call(client, team.ana, method, url, body)
        assert res.status_code == 404
        assert res.json()["detail"]["code"] == "organization_not_found"


async def test_removing_the_same_member_twice(client: AsyncClient, team: Team) -> None:
    url = f"{team.url}/members/{team.bruno}"
    assert (await client.delete(url, headers=_as(team.ana))).status_code == 204
    again = await client.delete(url, headers=_as(team.ana))
    assert (again.status_code, again.json()["detail"]["code"]) == (404, "member_not_found")


async def test_pending_admin_target_and_blocked_member_can_still_be_managed(
    client: AsyncClient, db: Database, team: Team
) -> None:
    """Quem foi bloqueado depois de entrar continua listado e removível"""
    async with db.session_factory() as session:
        from auth_service.models import User

        user = await session.get(User, team.bruno)
        assert user is not None
        user.status = UserStatus.BLOCKED
        await session.commit()

    res = await client.delete(f"{team.url}/members/{team.bruno}", headers=_as(team.ana))
    assert res.status_code == 204


# --- CNPJ ---


@pytest.mark.parametrize(
    "raw",
    [
        # dígitos e letras fora do ASCII que `upper()`/`\d` poderiam aceitar
        "１１２２２３３３０００１８１",
        "١١٢٢٢٣٣٣٠٠٠١٨١",
        "12ABC34501DE3５",
        "12ſBC34501DE35",
        "1122233300018¹",
        # espaços e separadores não ASCII
        "11\u00a0222\u2003333000181",
        "11.222.333/0001–81",
        "11\t222333000181",
        "11222333\n000181",
        "11222333000181\x00",
        "11222333_000181",
        "11222333\\000181",
        None,
        11222333000181,
        ["11222333000181"],
        {"v": "11222333000181"},
        "",
        "./- " * 10,
    ],
)
def test_cnpj_rejects_odd_inputs(raw: object) -> None:
    with pytest.raises(InvalidCnpjError):
        parse_cnpj(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "  11.222.333/0001-81\n",
        "1-1/2.2 2333000181",
        "12.abc.345/01de-35",
        "12AbC34501dE35",
    ],
)
def test_accepted_cnpj_always_satisfies_the_database_check(raw: str) -> None:
    import re

    assert re.fullmatch(CNPJ_PATTERN, parse_cnpj(raw).value)


@pytest.mark.parametrize("trade_name", ["x" * 121, 5, ["a"], {"a": 1}])
async def test_bad_trade_name_is_422(client: AsyncClient, db: Database, trade_name: Any) -> None:
    ana = await _user(db, "ana@example.com")
    res = await client.post(
        "/organizations",
        json={"cnpj": CNPJ, "legal_name": "X", "trade_name": trade_name},
        headers=_as(ana),
    )
    assert res.status_code == 422


@pytest.mark.xfail(
    strict=True, reason="500 sem vazamento; PATCH /me já faz o mesmo (pré-existente)"
)
@pytest.mark.parametrize("field", ["legal_name", "trade_name"])
async def test_lone_surrogate_in_a_name_is_not_a_500(
    client: AsyncClient, db: Database, field: str
) -> None:
    ana = await _user(db, "ana@example.com")
    body = {"cnpj": CNPJ, "legal_name": "X", field: "Nome \ud800 Secreto"}

    res = await client.post(
        "/organizations",
        content=json.dumps(body).encode(),
        headers=_as(ana) | {"Content-Type": "application/json"},
    )

    assert res.status_code == 422, res.text


# --- vazamento ---

SECRETS = (
    "carla@example.com",
    "ghost@vazamento.example",
    "NomeSecreto",
    CNPJ,
    "11.222.333/0001-81",
    OTHER_CNPJ,
    "99999999999999",
)


async def test_errors_and_logs_never_echo_email_cnpj_or_name(
    client: AsyncClient,
    db: Database,
    team: Team,
    audit: InMemoryAuditLogger,
    rendered_logs: RenderedLogs,
) -> None:
    requests: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/organizations", {"cnpj": CNPJ, "legal_name": "NomeSecreto"}),  # 409
        ("POST", "/organizations", {"cnpj": "99999999999999", "legal_name": "NomeSecreto"}),
        ("POST", "/organizations", {"cnpj": OTHER_CNPJ, "legal_name": "NomeSecreto" * 30}),
        ("POST", "/organizations", {"cnpj": OTHER_CNPJ, "legal_name": ["NomeSecreto"]}),
        ("POST", f"{team.url}/members", {"email": "ghost@vazamento.example", "role": "member"}),
        ("POST", f"{team.url}/members", {"email": "carla@example.com", "role": "NomeSecreto"}),
        ("POST", f"{team.url}/members", {"email": ["carla@example.com"], "role": "member"}),
        ("PATCH", f"{team.url}/members/{team.bruno}", {"role": "carla@example.com"}),
    ]
    for method, url, body in requests:
        res = await _call(client, team.ana, method, url, body)
        assert res.status_code >= 400
        assert not [s for s in SECRETS if s in res.text], (body, res.text)

    logs = rendered_logs()
    assert not [s for s in SECRETS if s in logs]
    trail = json.dumps([e.model_dump(mode="json") for e in audit.events])
    assert not [s for s in (*SECRETS, "bruno@example.com", "Bruno", "Almeida") if s in trail]


async def test_refusals_release_the_transaction_before_auditing(
    client: AsyncClient, db: Database, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Auditoria é I/O de rede: nenhuma sessão pode estar em transação quando ela roda"""
    from sqlalchemy.ext.asyncio import AsyncSession

    sessions: list[AsyncSession] = []
    original_execute = AsyncSession.execute
    original_scalar = AsyncSession.scalar

    async def execute(self: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        sessions.append(self)
        return await original_execute(self, *args, **kwargs)

    async def scalar(self: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        sessions.append(self)
        return await original_scalar(self, *args, **kwargs)

    open_at_audit: list[str] = []
    original_record = InMemoryAuditLogger.record

    async def record(self: InMemoryAuditLogger, event: Any) -> None:
        if any(s.in_transaction() for s in sessions):
            open_at_audit.append(f"{event.action}/{event.outcome}")
        await original_record(self, event)

    monkeypatch.setattr(AsyncSession, "execute", execute)
    monkeypatch.setattr(AsyncSession, "scalar", scalar)
    monkeypatch.setattr(InMemoryAuditLogger, "record", record)

    outsider = team.carla
    cases: list[tuple[int, str, str, dict[str, Any] | None]] = [
        (outsider, "POST", f"{team.url}/leave", None),  # 404
        (team.bruno, "DELETE", f"{team.url}/members/{team.ana}", None),  # 403
        (team.ana, "POST", f"{team.url}/leave", None),  # 409 last_admin
        (team.ana, "POST", f"{team.url}/members", {"email": "x@x.com", "role": "member"}),
        (team.ana, "POST", f"{team.url}/members", {"email": "bruno@example.com", "role": "admin"}),
        (team.ana, "POST", "/organizations", {"cnpj": CNPJ, "legal_name": "X"}),
        (team.ana, "POST", "/organizations", {"cnpj": OTHER_CNPJ, "legal_name": "X"}),
        (team.ana, "PATCH", f"{team.url}/members/{team.bruno}", {"role": "admin"}),
        (team.ana, "DELETE", f"{team.url}/members/{team.bruno}", None),
    ]
    for actor, method, url, body in cases:
        await _call(client, actor, method, url, body)

    assert sessions
    assert open_at_audit == []


def test_membership_removed_is_not_a_reuse_signal() -> None:
    """O fluxo de refresh só trata ROTATED e REUSE_DETECTED como reuso"""
    assert RevokeReason.MEMBERSHIP_REMOVED not in (
        RevokeReason.ROTATED,
        RevokeReason.REUSE_DETECTED,
    )
