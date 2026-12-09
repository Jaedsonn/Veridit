"""QA da #64 (testes que faltavam): reivindicação no cadastro, categorias, isolamento entre
contas, escrita dupla com falha no meio e CLI do operador sem DELETE"""

import inspect
import io
from typing import Any

import pytest
from auth_test_data import make_cpf
from httpx import AsyncClient
from sqlalchemy import func, select

from auth_service.adapters import repositories
from auth_service.adapters.clock import FakeClock
from auth_service.adapters.repositories import (
    SqlAlchemyOabRegistrationRepository,
    SqlAlchemyUserRepository,
)
from auth_service.cli import EXIT_DOMAIN_ERROR, EXIT_OK, run
from auth_service.models import (
    OabKind,
    OabPeriodSituation,
    OabRegistration,
    OabSituationPeriod,
    OabUf,
    OabVerificationStatus,
    User,
)
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database

from .conftest import gateway_headers

REGISTRATIONS = "/me/oab-registrations"
EVIDENCE = ["--operator", "qa", "--evidence-kind", "cna_public_lookup", "--evidence", "consulta"]


def _headers(user_id: int) -> dict[str, str]:
    return gateway_headers(user_id, "a@b.com")


async def _lawyer(
    client: AsyncClient, email: str, seed: int, number: str = "100", uf: str = "BA"
) -> int:
    res = await client.post(
        "/auth/register",
        json={
            "name": "Adv",
            "email": email,
            "password": "SenhaForte123",
            "user_type": "lawyer",
            "cpf": make_cpf(seed),
            "oab": {"number": number, "uf": uf},
        },
    )
    assert res.status_code == 201, res.text
    user_id: int = res.json()["id"]
    return user_id


async def _list(client: AsyncClient, user_id: int) -> list[dict[str, Any]]:
    res = await client.get(REGISTRATIONS, headers=_headers(user_id))
    assert res.status_code == 200, res.text
    body: list[dict[str, Any]] = res.json()
    return body


async def _cli(db: Database, clock: FakeClock, *argv: str) -> tuple[int, str]:
    clock.advance(minutes=1)
    err = io.StringIO()
    code = await run(
        list(argv), db=db, audit=InMemoryAuditLogger(), clock=clock, out=io.StringIO(), err=err
    )
    return code, err.getvalue()


async def _review(db: Database, clock: FakeClock, registration_id: int, *extra: str) -> int:
    code, _ = await _cli(
        db, clock, "oab-review", "--registration-id", str(registration_id), *extra, *EVIDENCE
    )
    return code


async def _count(db: Database, model: Any, **where: Any) -> int:
    async with db.session_factory() as session:
        stmt = select(func.count()).select_from(model).filter_by(**where)
        return int(await session.scalar(stmt) or 0)


# Reivindicação pendente (D-U6)


async def test_same_oab_in_two_signups_is_two_pending_claims_and_only_one_verifies(
    client: AsyncClient, db: Database, fake_clock: FakeClock
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1, number="777")
    bruno = await _lawyer(client, "bruno@example.com", 2, number="777")

    [ana_reg] = await _list(client, ana)
    [bruno_reg] = await _list(client, bruno)
    assert ana_reg["status"] == bruno_reg["status"] == "pending"

    verify = ("--decision", "verified", "--inscribed-at", "2019-03-01")
    assert await _review(db, fake_clock, ana_reg["id"], *verify) == EXIT_OK
    assert await _review(db, fake_clock, bruno_reg["id"], *verify) == EXIT_DOMAIN_ERROR

    me = (await client.get("/me", headers=_headers(bruno))).json()
    assert me["oab"]["status"] == "pending"
    assert all(r["status"] != "verified" for r in me["oab_registrations"])


async def test_profile_never_says_verified_without_review(client: AsyncClient) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)
    me = (await client.get("/me", headers=_headers(ana))).json()

    assert me["oab"]["status"] == "pending"
    assert me["oab"]["situation"] == "active"
    assert [r["status"] for r in me["oab_registrations"]] == ["pending"]
    assert me["oab_registrations"][0]["verified_at"] is None


# Categorias e regras do POST (D-U8a, D-U8b)


async def test_second_principal_is_409_principal_exists(client: AsyncClient) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)

    res = await client.post(
        REGISTRATIONS, headers=_headers(ana), json={"number": "9", "uf": "SP", "kind": "principal"}
    )

    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "principal_exists"
    assert len(await _list(client, ana)) == 1


async def test_supplementary_in_the_principal_uf_is_refused(client: AsyncClient) -> None:
    ana = await _lawyer(client, "ana@example.com", 1, uf="BA")

    res = await client.post(
        REGISTRATIONS,
        headers=_headers(ana),
        json={"number": "9", "uf": "BA", "kind": "suplementar"},
    )

    assert res.status_code == 422
    assert "outra seccional" in res.text
    assert len(await _list(client, ana)) == 1


@pytest.mark.parametrize("kind", ["estagiario", "transitoria"])
async def test_intern_and_transitory_are_refused_on_post(client: AsyncClient, kind: str) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)

    res = await client.post(
        REGISTRATIONS, headers=_headers(ana), json={"number": "9", "uf": "SP", "kind": kind}
    )

    assert res.status_code == 422
    assert "Categoria de inscrição não aceita." in res.text
    assert len(await _list(client, ana)) == 1


@pytest.mark.parametrize("kind", ["estagiario", "transitoria", "suplementar"])
async def test_signup_only_accepts_principal(client: AsyncClient, kind: str) -> None:
    res = await client.post(
        "/auth/register",
        json={
            "name": "Adv",
            "email": "ana@example.com",
            "password": "SenhaForte123",
            "user_type": "lawyer",
            "cpf": make_cpf(1),
            "oab": {"number": "100", "uf": "BA", "kind": kind},
        },
    )

    assert res.status_code == 422


# Isolamento entre contas


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_auth_refuses_forged_user_id_without_internal_token(
    client: AsyncClient, method: str
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)
    body = {"number": "9", "uf": "SP", "kind": "suplementar"}

    res = await client.request(
        method,
        REGISTRATIONS,
        # Só o token interno falta: o 401 não pode vir de outro header ausente
        headers={k: v for k, v in _headers(ana).items() if k != "X-Internal-Token"},
        json=body if method == "POST" else None,
    )

    assert res.status_code == 401
    assert len(await _list(client, ana)) == 1


@pytest.mark.parametrize("method", ["GET", "PATCH", "PUT", "DELETE"])
async def test_no_route_reads_or_changes_a_registration_by_id(
    client: AsyncClient, method: str
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)
    bruno = await _lawyer(client, "bruno@example.com", 2, number="300")
    [bruno_reg] = await _list(client, bruno)

    res = await client.request(
        method,
        f"{REGISTRATIONS}/{bruno_reg['id']}",
        headers=_headers(ana),
        json={"status": "verified", "situation": "active"},
    )

    assert res.status_code in {404, 405}
    assert await _list(client, bruno) == [bruno_reg]
    assert all(r["id"] != bruno_reg["id"] for r in await _list(client, ana))


async def test_post_ignores_user_id_in_the_body(client: AsyncClient) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)
    bruno = await _lawyer(client, "bruno@example.com", 2, number="300", uf="RJ")

    res = await client.post(
        REGISTRATIONS,
        headers=_headers(ana),
        json={"number": "9", "uf": "SP", "kind": "suplementar", "user_id": bruno},
    )

    assert res.status_code in {201, 422}
    assert len(await _list(client, bruno)) == 1


# Escrita dupla com falha no meio


async def test_post_principal_rolls_back_when_users_dual_write_fails(
    client: AsyncClient, db: Database, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1, number="100", uf="BA")
    [principal] = await _list(client, ana)
    assert await _review(db, fake_clock, principal["id"], "--decision", "rejected") == EXIT_OK

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("falha no meio da escrita dupla")

    monkeypatch.setattr(SqlAlchemyUserRepository, "update_oab", broken)
    res = await client.post(
        REGISTRATIONS,
        headers=_headers(ana),
        json={"number": "200", "uf": "SP", "kind": "principal"},
    )

    assert res.status_code == 500

    assert await _count(db, OabRegistration, user_id=ana) == 1
    async with db.session_factory() as session:
        user = await session.get(User, ana)
        assert user is not None
        assert (user.oab_number, user.oab_uf) == ("100", OabUf.BA)


async def test_post_principal_after_rejection_keeps_users_and_table_in_sync(
    client: AsyncClient, db: Database, fake_clock: FakeClock
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1, number="100", uf="BA")
    [principal] = await _list(client, ana)
    assert await _review(db, fake_clock, principal["id"], "--decision", "rejected") == EXIT_OK

    res = await client.post(
        REGISTRATIONS,
        headers=_headers(ana),
        json={"number": "200", "uf": "SP", "kind": "principal"},
    )

    assert res.status_code == 201, res.text
    async with db.session_factory() as session:
        user = await session.get(User, ana)
        assert user is not None
        assert (user.oab_number, user.oab_uf, user.oab_kind) == ("200", OabUf.SP, OabKind.PRINCIPAL)


async def test_transfer_rolls_back_when_users_dual_write_fails(
    client: AsyncClient, db: Database, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1, number="100", uf="BA")
    [origin] = await _list(client, ana)
    verify = ("--decision", "verified", "--inscribed-at", "2019-03-01")
    assert await _review(db, fake_clock, origin["id"], *verify) == EXIT_OK

    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("falha no meio da transferência")

    monkeypatch.setattr(SqlAlchemyUserRepository, "update_oab", broken)
    with pytest.raises(RuntimeError):
        await _cli(
            db, fake_clock, "oab-transfer", "--registration-id", str(origin["id"]),
            "--to-uf", "SP", "--number", "555", "--inscribed-at", "2019-03-01", *EVIDENCE,
        )  # fmt: skip

    [still] = await _list(client, ana)
    assert still["id"] == origin["id"]
    assert still["situation"] == "active"
    assert await _count(db, OabSituationPeriod, oab_registration_id=origin["id"]) == 1


# Selo: verificada mas fora de `active` nunca sai como verificada-ativa


async def test_verified_but_suspended_principal_is_reported_with_its_situation(
    client: AsyncClient, db: Database, fake_clock: FakeClock
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)
    [reg] = await _list(client, ana)

    code = await _review(
        db, fake_clock, reg["id"],
        "--decision", "verified", "--inscribed-at", "2019-03-01", "--situation", "suspended",
    )  # fmt: skip

    assert code == EXIT_OK
    me = (await client.get("/me", headers=_headers(ana))).json()
    assert (me["oab"]["status"], me["oab"]["situation"]) == ("verified", "suspended")


# CLI do operador: sem DELETE e auditada


def test_registration_repository_never_deletes() -> None:
    source = inspect.getsource(SqlAlchemyOabRegistrationRepository)
    assert "delete(" not in source.lower()
    assert ".delete" not in source.lower()
    assert "delete from" not in inspect.getsource(repositories).lower()


async def test_cli_review_is_audited_with_operator_and_without_the_number(
    client: AsyncClient, db: Database, fake_clock: FakeClock
) -> None:
    ana = await _lawyer(client, "ana@example.com", 1, number="424242")
    [reg] = await _list(client, ana)
    audit = InMemoryAuditLogger()

    code = await run(
        ["oab-review", "--registration-id", str(reg["id"]), "--decision", "verified",
         "--inscribed-at", "2019-03-01", *EVIDENCE],
        db=db, audit=audit, clock=fake_clock, out=io.StringIO(), err=io.StringIO(),
    )  # fmt: skip

    assert code == EXIT_OK
    [event] = [e for e in audit.events if e.action == "auth.oab.verified"]
    assert event.metadata["operator"] == "qa"
    assert "424242" not in repr(event)
    async with db.session_factory() as session:
        status = await session.scalar(
            select(OabRegistration.status).where(OabRegistration.id == reg["id"])
        )
    assert status is OabVerificationStatus.VERIFIED
    assert OabPeriodSituation.ACTIVE.value == reg["situation"]
