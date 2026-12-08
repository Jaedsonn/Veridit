"""Testes da #64: várias inscrições na OAB, reivindicação pendente e conferência pelo operador"""

import io
from typing import Any

import pytest
from auth_test_data import make_cpf
from httpx import AsyncClient
from sqlalchemy import select

from auth_service.adapters.clock import FakeClock
from auth_service.cli import EXIT_DOMAIN_ERROR, EXIT_OK, EXIT_USAGE, run
from auth_service.models import (
    OabKind,
    OabPeriodSituation,
    OabPeriodSource,
    OabSituation,
    OabSituationPeriod,
    OabUf,
    User,
)
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database

TOKEN = "test-internal-token-0123456789"
REGISTRATIONS = "/me/oab-registrations"
EVIDENCE = [
    "--operator",
    "maria",
    "--evidence-kind",
    "cna_public_lookup",
    "--evidence",
    "consulta CNA 2026-12-06",
]


def _headers(user_id: int) -> dict[str, str]:
    return {"X-Internal-Token": TOKEN, "X-User-Id": str(user_id), "X-User-Email": "a@b.com"}


async def _lawyer(client: AsyncClient, email: str, seed: int, number: str = "100") -> int:
    res = await client.post(
        "/auth/register",
        json={
            "name": "Adv",
            "email": email,
            "password": "SenhaForte123",
            "user_type": "lawyer",
            "cpf": make_cpf(seed),
            "oab": {"number": number, "uf": "BA"},
        },
    )
    assert res.status_code == 201, res.text
    user_id: int = res.json()["id"]
    return user_id


async def _add(client: AsyncClient, user_id: int, **body: str) -> Any:
    return await client.post(REGISTRATIONS, headers=_headers(user_id), json=body)


async def _ids(client: AsyncClient, user_id: int) -> list[int]:
    res = await client.get(REGISTRATIONS, headers=_headers(user_id))
    return [r["id"] for r in res.json()]


class Operator:
    """A CLI do operador sobre o mesmo banco dos testes"""

    def __init__(self, db: Database, audit: InMemoryAuditLogger, clock: FakeClock) -> None:
        self.db, self.audit, self.clock = db, audit, clock
        self.out, self.err = io.StringIO(), io.StringIO()

    async def __call__(self, *argv: str) -> int:
        self.clock.advance(minutes=1)
        self.out, self.err = io.StringIO(), io.StringIO()
        return await run(
            list(argv), db=self.db, audit=self.audit, clock=self.clock, out=self.out, err=self.err
        )

    async def review(self, registration_id: int, *extra: str) -> int:
        return await self(
            "oab-review", "--registration-id", str(registration_id), *extra, *EVIDENCE
        )


@pytest.fixture
def operator(db: Database, audit_logger: InMemoryAuditLogger, fake_clock: FakeClock) -> Operator:
    return Operator(db, audit_logger, fake_clock)


async def test_add_supplementary_is_pending_and_audit_has_no_number(
    client: AsyncClient, audit_logger: InMemoryAuditLogger
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)

    res = await _add(client, user_id, number="0777", uf="sp", kind="suplementar")

    assert res.status_code == 201
    body = res.json()
    assert {k: body[k] for k in ("number", "uf", "kind", "status", "situation")} == {
        "number": "777",
        "uf": "SP",
        "kind": "suplementar",
        "status": "pending",
        "situation": "active",
    }
    [event] = [e for e in audit_logger.events if e.action == "auth.oab.registration_added"]
    assert event.metadata == {"uf": "SP", "kind": "suplementar"}
    assert event.resource_id == str(body["id"])
    assert "777" not in event.model_dump_json()
    assert len(await _ids(client, user_id)) == 2


NOT_ACCEPTED = "Categoria de inscrição não aceita."


@pytest.mark.parametrize(
    ("body", "loc", "message"),
    [
        ({"uf": "BA", "kind": "suplementar"}, "uf", "A suplementar é em outra seccional."),
        ({"uf": "SP", "kind": "transitoria"}, "kind", NOT_ACCEPTED),
        ({"uf": "SP", "kind": "estagiario"}, "kind", NOT_ACCEPTED),
        ({"uf": "SP", "kind": "outra"}, "kind", "Escolha o tipo de inscrição."),
        (
            {"number": "1234567", "uf": "SP", "kind": "suplementar"},
            "number",
            "Informe o número da OAB com até 6 dígitos.",
        ),
    ],
)
async def test_add_rejects_invalid_registration(
    client: AsyncClient, body: dict[str, str], loc: str, message: str
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)

    res = await _add(client, user_id, **{"number": "9", **body})

    assert res.status_code == 422
    assert [(e["loc"][-1], e["msg"]) for e in res.json()["detail"]] == [(loc, message)]


async def test_common_account_cannot_add_oab(client: AsyncClient) -> None:
    res = await client.post(
        "/auth/register",
        json={
            "name": "Pessoa",
            "email": "p@example.com",
            "password": "SenhaForte123",
            "user_type": "common",
            "cpf": make_cpf(9),
        },
    )

    added = await _add(client, res.json()["id"], number="5", uf="SP", kind="suplementar")

    assert added.status_code == 422
    assert added.json()["detail"][0]["msg"] == "Só advogados informam OAB."


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"number": "100", "uf": "BA", "kind": "principal"}, "oab_already_claimed"),
        ({"number": "200", "uf": "RJ", "kind": "principal"}, "principal_exists"),
    ],
)
async def test_add_conflicts_with_own_registrations(
    client: AsyncClient, body: dict[str, str], code: str
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)

    res = await _add(client, user_id, **body)

    assert res.status_code == 409
    assert res.json()["detail"]["code"] == code


async def test_second_registration_in_the_same_uf_conflicts(client: AsyncClient) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)
    assert (await _add(client, user_id, number="5", uf="SP", kind="suplementar")).status_code == 201

    again = await _add(client, user_id, number="5", uf="SP", kind="suplementar")
    other_number = await _add(client, user_id, number="6", uf="SP", kind="suplementar")

    assert again.json()["detail"]["code"] == "oab_already_claimed"
    assert other_number.status_code == 409
    assert other_number.json()["detail"] == {
        "code": "oab_registration_conflict",
        "message": "Você já tem uma inscrição ativa nesta seccional.",
    }


async def test_number_of_another_account_is_a_claim_not_an_error(client: AsyncClient) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)
    bruno = await _lawyer(client, "bruno@example.com", 2, number="300")
    assert (await _add(client, ana, number="5", uf="SP", kind="suplementar")).status_code == 201

    res = await _add(client, bruno, number="5", uf="SP", kind="suplementar")

    assert res.status_code == 201
    assert res.json()["status"] == "pending"


async def test_list_shows_only_own_registrations(client: AsyncClient) -> None:
    ana = await _lawyer(client, "ana@example.com", 1)
    bruno = await _lawyer(client, "bruno@example.com", 2, number="300")

    assert len(await _ids(client, ana)) == 1
    assert len(await _ids(client, bruno)) == 1
    assert set(await _ids(client, ana)).isdisjoint(await _ids(client, bruno))


async def test_verified_requires_the_inscription_date(
    client: AsyncClient, operator: Operator
) -> None:
    [registration] = await _ids(client, await _lawyer(client, "a@example.com", 1))

    code = await operator.review(registration, "--decision", "verified")

    assert code == EXIT_DOMAIN_ERROR
    assert "--inscribed-at" in operator.err.getvalue()


async def test_review_verifies_and_profile_shows_it(
    client: AsyncClient, operator: Operator, audit_logger: InMemoryAuditLogger
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)
    [registration] = await _ids(client, user_id)

    code = await operator.review(
        registration, "--decision", "verified", "--inscribed-at", "2019-03-01"
    )

    assert code == EXIT_OK, operator.err.getvalue()
    assert "status=verified" in operator.out.getvalue()
    me = (await client.get("/me", headers=_headers(user_id))).json()
    assert me["oab"]["status"] == "verified"
    assert me["oab_registrations"][0]["inscribed_at"] == "2019-03-01"
    assert me["oab_registrations"][0]["verified_at"] is not None
    [event] = [e for e in audit_logger.events if e.action == "auth.oab.verified"]
    assert event.metadata == {
        "operator": "maria",
        "evidence_kind": "cna_public_lookup",
        "evidence_ref": "consulta CNA 2026-12-06",
        "situation": "active",
    }
    assert event.actor_id is None


async def test_rejected_frees_the_uf_for_another_claim(
    client: AsyncClient, operator: Operator
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)
    added = await _add(client, user_id, number="5", uf="SP", kind="suplementar")

    assert await operator.review(added.json()["id"], "--decision", "rejected") == EXIT_OK

    retry = await _add(client, user_id, number="6", uf="SP", kind="suplementar")
    assert retry.status_code == 201


async def test_situation_change_closes_and_opens_periods_and_warns(
    client: AsyncClient, operator: Operator, db: Database
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)
    [principal] = await _ids(client, user_id)
    await _add(client, user_id, number="5", uf="SP", kind="suplementar")

    code = await operator.review(
        principal,
        "--decision",
        "verified",
        "--inscribed-at",
        "2019-03-01",
        "--situation",
        "suspended",
    )

    assert code == EXIT_OK
    assert "suplementar" in operator.err.getvalue()  # aviso, sem mudar a suplementar sozinho
    async with db.session_factory() as session:
        periods = (
            await session.scalars(
                select(OabSituationPeriod)
                .where(OabSituationPeriod.oab_registration_id == principal)
                .order_by(OabSituationPeriod.id)
            )
        ).all()
    assert [(p.situation, p.valid_to is None, p.source) for p in periods] == [
        (OabPeriodSituation.ACTIVE, False, OabPeriodSource.MANUAL),
        (OabPeriodSituation.SUSPENDED, True, OabPeriodSource.CNA),
    ]
    assert periods[0].valid_to == periods[1].valid_from
    me = (await client.get("/me", headers=_headers(user_id))).json()
    assert (me["oab"]["status"], me["oab"]["situation"]) == ("verified", "suspended")

    # Reativar abre o terceiro período; o anterior fica como histórico
    assert await operator.review(principal, "--decision", "verified", "--situation", "active") == 0
    me = (await client.get("/me", headers=_headers(user_id))).json()
    assert me["oab"]["situation"] == "active"


async def test_same_number_cannot_be_verified_in_two_accounts(
    client: AsyncClient, operator: Operator
) -> None:
    [ana] = await _ids(client, await _lawyer(client, "ana@example.com", 1))
    [bruno] = await _ids(client, await _lawyer(client, "bruno@example.com", 2))
    verify = ("--decision", "verified", "--inscribed-at", "2019-03-01")

    assert await operator.review(ana, *verify) == EXIT_OK
    assert await operator.review(bruno, *verify) == EXIT_DOMAIN_ERROR
    assert "verificada em outra conta" in operator.err.getvalue()


async def test_transfer_closes_origin_and_creates_verified_principal(
    client: AsyncClient, operator: Operator, db: Database, audit_logger: InMemoryAuditLogger
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)
    [origin] = await _ids(client, user_id)

    code = await operator(
        "oab-transfer",
        "--registration-id",
        str(origin),
        "--to-uf",
        "sp",
        "--number",
        "0456",
        "--inscribed-at",
        "2015-02-10",
        *EVIDENCE,
    )

    assert code == EXIT_OK, operator.err.getvalue()
    me = (await client.get("/me", headers=_headers(user_id))).json()
    assert {k: me["oab"][k] for k in ("number", "uf", "status", "situation")} == {
        "number": "456",
        "uf": "SP",
        "status": "verified",
        "situation": "active",
    }
    by_id = {r["id"]: r for r in me["oab_registrations"]}
    assert by_id[origin]["situation"] == "transferred"
    async with db.session_factory() as session:
        user = await session.get(User, user_id)
    assert user is not None
    assert (user.oab_number, user.oab_uf, user.oab_kind) == ("456", OabUf.SP, OabKind.PRINCIPAL)
    [event] = [e for e in audit_logger.events if e.action == "auth.oab.transferred"]
    assert event.metadata["from_uf"] == "BA" and event.metadata["to_uf"] == "SP"

    # A origem já está encerrada
    assert await operator(
        "oab-transfer", "--registration-id", str(origin), "--to-uf", "RJ", "--number", "1",
        "--inscribed-at", "2015-02-10", *EVIDENCE,
    ) == EXIT_DOMAIN_ERROR  # fmt: skip


async def test_transfer_rejects_same_uf_and_bad_number(
    client: AsyncClient, operator: Operator, db: Database
) -> None:
    [origin] = await _ids(client, await _lawyer(client, "a@example.com", 1))
    base = ("oab-transfer", "--registration-id", str(origin), "--inscribed-at", "2015-02-10")

    same_uf = await operator(*base, "--to-uf", "BA", "--number", "1", *EVIDENCE)
    assert (same_uf, "outra seccional" in operator.err.getvalue()) == (EXIT_DOMAIN_ERROR, True)
    bad_number = await operator(*base, "--to-uf", "SP", "--number", "abc", *EVIDENCE)
    assert bad_number == EXIT_USAGE

    async with db.session_factory() as session:
        reg = (await session.scalars(select(OabSituationPeriod))).all()
    assert [p.situation for p in reg] == [OabPeriodSituation.ACTIVE]


async def test_review_of_unknown_registration(operator: Operator) -> None:
    assert await operator.review(999, "--decision", "rejected") == EXIT_DOMAIN_ERROR
    assert "não encontrada" in operator.err.getvalue()


def test_cli_requires_operator_and_evidence(capsys: pytest.CaptureFixture[str]) -> None:
    from auth_service.cli import build_parser

    with pytest.raises(SystemExit):
        build_parser().parse_args(
            ["oab-review", "--registration-id", "1", "--decision", "verified"]
        )
    assert "--operator" in capsys.readouterr().err


def test_cli_main_parses_before_loading_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from auth_service import cli

    def no_settings() -> None:
        raise AssertionError("o --help não pode ler as configurações")

    monkeypatch.setattr(cli, "get_settings", no_settings)
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])
    assert exit_info.value.code == EXIT_OK
    assert "oab-review" in capsys.readouterr().out


async def test_registration_situation_cache_follows_open_period(
    client: AsyncClient, operator: Operator, db: Database
) -> None:
    user_id = await _lawyer(client, "a@example.com", 1)
    [principal] = await _ids(client, user_id)

    await operator.review(principal, "--decision", "rejected", "--situation", "cancelled")

    async with db.session_factory() as session:
        from auth_service.models import OabRegistration

        reg = await session.get(OabRegistration, principal)
    assert reg is not None
    assert reg.situation is OabSituation.INACTIVE and reg.ended_at is not None
    # Sem principal em vigor, o advogado pode informar outra (e users.oab_* acompanha)
    res = await _add(client, user_id, number="900", uf="PE", kind="principal")
    assert res.status_code == 201
    async with db.session_factory() as session:
        user = await session.get(User, user_id)
    assert user is not None and (user.oab_number, user.oab_uf) == ("900", OabUf.PE)


@pytest.mark.parametrize(
    "reference",
    ["consulta CNA 2026-12-06 10:42", "protocolo 987", "arquivo certidao_123.pdf", "#A-77/2026"],
)
def test_evidence_ref_accepts_short_references(reference: str) -> None:
    from auth_service.use_cases.oab_registrations import parse_evidence_ref

    assert parse_evidence_ref(f"  {reference} ") == reference


@pytest.mark.parametrize(
    "reference",
    [
        "",
        "x" * 81,
        "529.982.247-25",  # CPF mascarado
        "cpf 52998224725",
        "tel 71999998888",  # sequência longa de dígitos
        "maria@example.com",
        "João da Silva, situação regular",  # acento e vírgula: texto copiado do CNA
    ],
)
def test_evidence_ref_refuses_personal_data_and_free_text(reference: str) -> None:
    from auth_service.use_cases.oab_registrations import (
        EvidenceKind,
        OperatorEvidence,
        parse_evidence_ref,
    )

    with pytest.raises(ValueError, match="referência de até 80"):
        parse_evidence_ref(reference)
    with pytest.raises(ValueError):
        OperatorEvidence("maria", EvidenceKind.DOCUMENT, reference)


def test_cli_refuses_evidence_with_personal_data(capsys: pytest.CaptureFixture[str]) -> None:
    from auth_service.cli import build_parser

    with pytest.raises(SystemExit) as exit_info:
        build_parser().parse_args(
            [
                "oab-review",
                "--registration-id",
                "1",
                "--decision",
                "rejected",
                "--operator",
                "maria",
                "--evidence-kind",
                "document",
                "--evidence",
                "cpf 529.982.247-25",
            ]
        )
    assert exit_info.value.code == EXIT_USAGE
    assert "sem CPF" in capsys.readouterr().err
