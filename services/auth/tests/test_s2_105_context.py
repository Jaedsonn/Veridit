"""#105 [S2-46]: claims do tenant, troca de contexto, refresh no contexto e `GET /me` (RF24)

As corridas e os locks ficam em `tests/mysql/test_s2_105_context_mysql.py`: o SQLite ignora o
`FOR SHARE`.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pyotp
import pytest
from auth_test_data import common_identity
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, select, update

from auth_service.adapters.clock import FakeClock
from auth_service.adapters.cpf_protector import AesGcmCpfProtector
from auth_service.adapters.password_hasher import Argon2PasswordHasher
from auth_service.adapters.repositories import (
    SqlAlchemyOrganizationRepository,
    SqlAlchemyRefreshTokenRepository,
)
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.config import Settings
from auth_service.dependencies import (
    SessionDep,
    get_organization_repository,
    get_refresh_token_repository,
)
from auth_service.domain.errors import TransientConflictError
from auth_service.main import create_app
from auth_service.models import OrganizationMembership, RefreshToken, RevokeReason, User, UserStatus
from veriditi_common.audit import AuditEvent, InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier
from veriditi_common.tenancy import MAX_TENANT_ID, ORG_TENANT_ID_FLOOR, Role

from .conftest import gateway_headers
from .test_s2_106_qa_gateway_to_auth import auth_app, edge

__all__ = ["auth_app", "edge"]

PASSWORD = "SenhaForte123"
CNPJ = "11222333000181"
SWITCHED = "auth.session.context_switched"
REUSE = "auth.session.refresh_reuse_detected"


@pytest.fixture
def fake_clock() -> FakeClock:
    # Perto do relógio real: o gateway confere `exp` contra ele. Um minuto atrás para o `iat` não
    # cair no futuro quando o teste avança 30 s (passo do TOTP)
    return FakeClock(datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1))


@dataclass(frozen=True)
class Person:
    id: int
    email: str


async def _register(client: AsyncClient, notifier: InMemoryNotifier, email: str) -> Person:
    reg = await client.post(
        "/auth/register",
        json={"name": "Pessoa", "email": email, "password": PASSWORD, **common_identity(email)},
    )
    assert reg.status_code == 201, reg.text
    code = [n for n in notifier.sent if n.template == "email_verification"][-1].data["code"]
    assert (await client.post("/auth/verify-email", json={"email": email, "code": code})).is_success
    return Person(reg.json()["id"], email)


@dataclass
class Session:
    """O que a web guarda: o par de tokens e o que o gateway lê do access token"""

    person: Person
    issuer: PyJwtTokenIssuer
    access: str
    refresh: str

    @property
    def claims(self) -> dict[str, Any]:
        return self.issuer.decode_access_token(self.access)

    def headers(self) -> dict[str, str]:
        claims = self.claims
        return gateway_headers(
            self.person.id,
            self.person.email,
            **{
                "X-Session-Id": claims["sid"],
                "X-Tenant-Id": str(claims["tid"]),
                "X-Tenant-Role": claims["trole"],
            },
        )

    async def switch(
        self, client: AsyncClient, organization_id: int, *, refresh_token: str | None = None
    ) -> Response:
        res = await client.post(
            "/auth/context",
            headers=self.headers(),
            json={
                "organization_id": organization_id,
                "refresh_token": self.refresh if refresh_token is None else refresh_token,
            },
        )
        if res.status_code == 200:
            self.access = res.json()["access_token"]
        return res

    async def renew(self, client: AsyncClient) -> Response:
        res = await client.post("/auth/refresh", json={"refresh_token": self.refresh})
        if res.status_code == 200:
            self.access, self.refresh = res.json()["access_token"], res.json()["refresh_token"]
        return res


async def _login(client: AsyncClient, issuer: PyJwtTokenIssuer, person: Person) -> Session:
    res = await client.post("/auth/login", json={"email": person.email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return Session(person, issuer, res.json()["access_token"], res.json()["refresh_token"])


@dataclass(frozen=True)
class World:
    ana: Person
    bruno: Person
    org: int

    @property
    def url(self) -> str:
        return f"/organizations/{self.org}/members"


@pytest.fixture
async def world(client: AsyncClient, notifier: InMemoryNotifier) -> World:
    """Ana é admin da organização e Bruno, member"""
    ana = await _register(client, notifier, "ana@example.com")
    bruno = await _register(client, notifier, "bruno@example.com")
    created = await client.post(
        "/organizations",
        headers=gateway_headers(ana.id),
        json={"cnpj": CNPJ, "legal_name": "Almeida Advogados", "trade_name": "Almeida"},
    )
    org = created.json()["id"]
    added = await client.post(
        f"/organizations/{org}/members",
        headers=gateway_headers(ana.id),
        json={"email": bruno.email, "role": "member"},
    )
    assert added.status_code == 201, added.text
    return World(ana, bruno, org)


async def _tokens(db: Database, user_id: int) -> list[tuple[int, RevokeReason | None]]:
    async with db.session_factory() as session:
        rows = await session.execute(
            select(RefreshToken.tenant_id, RefreshToken.revoke_reason)
            .where(RefreshToken.user_id == user_id)
            .order_by(RefreshToken.id)
        )
        return [(tenant_id, reason) for tenant_id, reason in rows]


def _events(audit: InMemoryAuditLogger, action: str) -> list[AuditEvent]:
    return [e for e in audit.events if e.action == action]


# --- claims no login ---


def _assert_personal(issuer: PyJwtTokenIssuer, access: str, user_id: int) -> None:
    claims = issuer.decode_access_token(access)
    assert (claims["tid"], claims["trole"]) == (user_id, "admin")
    assert type(claims["tid"]) is int  # número JSON: texto daria 401 no gateway


async def test_login_opens_in_the_personal_account(
    client: AsyncClient, notifier: InMemoryNotifier, token_issuer: PyJwtTokenIssuer
) -> None:
    ana = await _register(client, notifier, "ana@example.com")

    session = await _login(client, token_issuer, ana)

    _assert_personal(token_issuer, session.access, ana.id)


async def test_mfa_logins_also_carry_the_personal_claims(
    settings: Settings,
    db: Database,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
    notifier: InMemoryNotifier,
    password_hasher: Argon2PasswordHasher,
    token_issuer: PyJwtTokenIssuer,
    cpf_protector: AesGcmCpfProtector,
) -> None:
    app = create_app(
        settings=settings.model_copy(update={"mfa_enforced": True}),
        db=db,
        audit_logger=audit,
        notifier=notifier,
        clock=fake_clock,
        password_hasher=password_hasher,
        token_issuer=token_issuer,
        cpf_protector=cpf_protector,
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        ana = await _register(client, notifier, "ana@example.com")
        login = {"email": ana.email, "password": PASSWORD}

        # 1º acesso: configura o TOTP pelo mfa_token
        token = (await client.post("/auth/login", json=login)).json()["mfa_token"]
        setup = await client.post("/auth/mfa/totp/setup", json={"mfa_token": token})
        totp = pyotp.TOTP(setup.json()["secret"])
        confirmed = await client.post(
            "/auth/mfa/totp/confirm",
            json={"mfa_token": token, "code": totp.at(fake_clock.now())},
        )
        _assert_personal(token_issuer, confirmed.json()["access_token"], ana.id)

        fake_clock.advance(seconds=30)
        token = (await client.post("/auth/login", json=login)).json()["mfa_token"]
        verified = await client.post(
            "/auth/mfa/verify",
            json={"mfa_token": token, "method": "totp", "code": totp.at(fake_clock.now())},
        )
        _assert_personal(token_issuer, verified.json()["access_token"], ana.id)


# --- POST /auth/context ---


async def test_switches_to_the_organization_and_back(
    client: AsyncClient,
    db: Database,
    world: World,
    token_issuer: PyJwtTokenIssuer,
    audit: InMemoryAuditLogger,
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)
    sid, refresh = bruno.claims["sid"], bruno.refresh

    res = await bruno.switch(client, world.org)

    assert res.status_code == 200, res.text
    assert sorted(res.json()) == ["access_token", "expires_in", "token_type"]
    assert (res.json()["token_type"], res.json()["expires_in"]) == ("Bearer", 900)
    assert (bruno.claims["tid"], bruno.claims["trole"], bruno.claims["sid"]) == (
        world.org,
        "member",
        sid,
    )
    # Sem rotação: a mesma linha mudou de tenant
    assert await _tokens(db, world.bruno.id) == [(world.org, None)]
    assert bruno.refresh == refresh

    back = await bruno.switch(client, world.bruno.id)

    assert back.status_code == 200, back.text
    _assert_personal(token_issuer, bruno.access, world.bruno.id)
    assert await _tokens(db, world.bruno.id) == [(world.bruno.id, None)]
    events = _events(audit, SWITCHED)
    # O tenant do evento é o de destino
    assert [e.tenant_id for e in events] == [world.org, world.bruno.id]
    assert [(e.outcome.value, e.actor_id, e.resource_id, e.metadata) for e in events] == [
        (
            "success",
            world.bruno.id,
            sid,
            {"from_tenant_id": world.bruno.id, "to_tenant_id": world.org},
        ),
        (
            "success",
            world.bruno.id,
            sid,
            {"from_tenant_id": world.org, "to_tenant_id": world.bruno.id},
        ),
    ]


async def test_switch_changes_only_this_session(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    first = await _login(client, token_issuer, world.bruno)
    await _login(client, token_issuer, world.bruno)

    await first.switch(client, world.org)

    assert await _tokens(db, world.bruno.id) == [(world.org, None), (world.bruno.id, None)]


async def test_not_a_member_answers_the_same_for_every_target(
    client: AsyncClient,
    db: Database,
    world: World,
    notifier: InMemoryNotifier,
    token_issuer: PyJwtTokenIssuer,
    audit: InMemoryAuditLogger,
) -> None:
    carla = await _register(client, notifier, "carla@example.com")
    session = await _login(client, token_issuer, carla)

    # Organização alheia, inexistente, conta pessoal de outro e id pessoal inexistente
    targets = [world.org, world.org + 999, world.ana.id, 999_999]
    responses = [await session.switch(client, target) for target in targets]

    assert {r.status_code for r in responses} == {403}
    assert {r.content for r in responses} == {responses[0].content}
    assert responses[0].json()["detail"]["code"] == "not_a_member"
    assert await _tokens(db, carla.id) == [(carla.id, None)]
    events = _events(audit, SWITCHED)
    assert [(e.outcome.value, e.metadata) for e in events] == [
        ("failure", {"reason": "not_a_member"})
    ] * 4
    # A recusa não grava no tenant pedido (o id veio do corpo): fica no tenant ativo da pessoa
    assert {e.tenant_id for e in events} == {carla.id}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"organization_id": 0},
        {"organization_id": -1},
        {"organization_id": MAX_TENANT_ID + 1},
        {"organization_id": "7"},
        {"organization_id": True},
        {"organization_id": 7.5},
        {"organization_id": None},
        {"organization_id": 7, "role": "admin"},
        # O refresh token é obrigatório e é um texto não vazio
        {"organization_id": 7},
        {"organization_id": 7, "refresh_token": ""},
        {"organization_id": 7, "refresh_token": None},
        {"organization_id": 7, "refresh_token": 123},
        {"refresh_token": "x"},
    ],
)
async def test_context_body_is_strict(
    client: AsyncClient, world: World, token_issuer: PyJwtTokenIssuer, body: dict[str, Any]
) -> None:
    session = await _login(client, token_issuer, world.bruno)
    if "refresh_token" in body and body["refresh_token"] == "x":
        body = {**body, "organization_id": world.org, "role": "admin"}

    res = await client.post("/auth/context", headers=session.headers(), json=body)

    assert res.status_code == 422, res.text
    assert session.refresh not in res.text


async def test_context_without_the_refresh_token_changes_nothing(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    session = await _login(client, token_issuer, world.bruno)

    res = await client.post(
        "/auth/context", headers=session.headers(), json={"organization_id": world.org}
    )

    assert res.status_code == 422
    assert await _tokens(db, world.bruno.id) == [(world.bruno.id, None)]


async def test_largest_tenant_id_is_a_plain_not_a_member(
    client: AsyncClient, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    session = await _login(client, token_issuer, world.bruno)

    assert (await session.switch(client, MAX_TENANT_ID)).status_code == 403


async def test_context_needs_a_session_id(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    session = await _login(client, token_issuer, world.bruno)

    body = {"organization_id": world.org, "refresh_token": session.refresh}
    anonymous = await client.post("/auth/context", json=body)
    without_sid = await client.post(
        "/auth/context", headers=gateway_headers(world.bruno.id), json=body
    )
    unknown_sid = await client.post(
        "/auth/context",
        headers=gateway_headers(world.bruno.id, **{"X-Session-Id": str(uuid.uuid4())}),
        json=body,
    )

    assert [r.status_code for r in (anonymous, without_sid, unknown_sid)] == [401, 401, 401]
    assert await _tokens(db, world.bruno.id) == [(world.bruno.id, None)]


async def test_context_does_not_touch_the_session_of_someone_else(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    ana = await _login(client, token_issuer, world.ana)
    bruno = await _login(client, token_issuer, world.bruno)

    # `sid` da Ana com o refresh token do próprio Bruno, e com o da Ana
    res = [
        await client.post(
            "/auth/context",
            headers=gateway_headers(world.bruno.id, **{"X-Session-Id": ana.claims["sid"]}),
            json={"organization_id": world.org, "refresh_token": token},
        )
        for token in (bruno.refresh, ana.refresh)
    ]

    assert [r.status_code for r in res] == [401, 401]
    assert await _tokens(db, world.ana.id) == [(world.ana.id, None)]
    assert await _tokens(db, world.bruno.id) == [(world.bruno.id, None)]


async def test_context_needs_the_refresh_token_of_the_same_live_session(
    client: AsyncClient,
    db: Database,
    world: World,
    token_issuer: PyJwtTokenIssuer,
    audit: InMemoryAuditLogger,
) -> None:
    """Qualquer falha na prova de sessão dá o mesmo 401, sem trocar nada nem contar como reuso"""
    bruno = await _login(client, token_issuer, world.bruno)
    other_session = await _login(client, token_issuer, world.bruno)  # mesma pessoa, outra sessão
    ana = await _login(client, token_issuer, world.ana)  # outra pessoa
    rotated = bruno.refresh
    assert (await bruno.renew(client)).status_code == 200  # `rotated` já foi revogado
    logged_out = await _login(client, token_issuer, world.bruno)
    await client.post("/auth/logout", json={"refresh_token": logged_out.refresh})

    attempts = [
        ("de outra sessão", other_session.refresh),
        ("de outra pessoa", ana.refresh),
        ("já rotacionado", rotated),
        ("inexistente", "nao-e-um-refresh-token"),
        ("só espaços", "   "),
    ]
    responses = [
        (name, await bruno.switch(client, world.org, refresh_token=t)) for name, t in attempts
    ]
    revoked = await client.post(
        "/auth/context",
        headers=logged_out.headers(),
        json={"organization_id": world.org, "refresh_token": logged_out.refresh},
    )

    assert {r.status_code for _, r in responses} == {401}, [(n, r.text) for n, r in responses]
    assert {r.content for _, r in responses} == {revoked.content}
    assert revoked.status_code == 401
    # Nada mudou: o de Bruno segue vivo no tenant pessoal, sem reuso nem auditoria de troca
    assert [t for t, r in await _tokens(db, world.bruno.id) if r is None] == [world.bruno.id] * 2
    assert _events(audit, REUSE) == []
    assert _events(audit, SWITCHED) == []
    # E com o token certo a troca segue funcionando, sem rotacioná-lo
    live = bruno.refresh
    assert (await bruno.switch(client, world.org)).status_code == 200
    assert bruno.refresh == live


@pytest.mark.parametrize("ending", ["logout", "expired", "blocked"])
async def test_context_of_an_ended_session_is_401(
    client: AsyncClient,
    db: Database,
    world: World,
    token_issuer: PyJwtTokenIssuer,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
    ending: str,
) -> None:
    session = await _login(client, token_issuer, world.bruno)
    if ending == "logout":
        await client.post("/auth/logout", json={"refresh_token": session.refresh})
    elif ending == "expired":
        fake_clock.advance(days=8)
    else:
        async with db.session_factory() as db_session:
            await db_session.execute(
                update(User).where(User.id == world.bruno.id).values(status=UserStatus.BLOCKED)
            )
            await db_session.commit()

    res = await session.switch(client, world.org)

    assert res.status_code == 401
    assert res.json()["detail"]["code"] == "invalid_refresh"
    assert (await _tokens(db, world.bruno.id))[0][0] == world.bruno.id
    assert _events(audit, SWITCHED) == []


# --- refresh no contexto ---


async def test_refresh_keeps_the_context_and_reads_the_new_role(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)
    await bruno.switch(client, world.org)

    assert (await bruno.renew(client)).status_code == 200
    assert (bruno.claims["tid"], bruno.claims["trole"]) == (world.org, "member")

    promoted = await client.patch(
        f"{world.url}/{world.bruno.id}",
        headers=gateway_headers(world.ana.id),
        json={"role": "admin"},
    )
    assert promoted.status_code == 200
    assert (await bruno.renew(client)).status_code == 200

    assert (bruno.claims["tid"], bruno.claims["trole"]) == (world.org, "admin")
    assert [t for t, _ in await _tokens(db, world.bruno.id)] == [world.org] * 3


async def test_removed_member_gets_401_and_keeps_the_personal_session(
    client: AsyncClient,
    db: Database,
    world: World,
    token_issuer: PyJwtTokenIssuer,
    audit: InMemoryAuditLogger,
) -> None:
    in_org = await _login(client, token_issuer, world.bruno)
    await in_org.switch(client, world.org)
    personal = await _login(client, token_issuer, world.bruno)
    removed = await client.delete(
        f"{world.url}/{world.bruno.id}", headers=gateway_headers(world.ana.id)
    )
    assert removed.status_code == 204

    res = await in_org.renew(client)

    assert res.status_code == 401
    assert res.json()["detail"]["code"] == "invalid_refresh"
    # O access token antigo ainda vale (defasagem de até 900 s), mas sem refresh token vivo não
    # troca de contexto; e a sessão pessoal não volta para a organização
    assert (await in_org.switch(client, world.org)).status_code == 401
    assert (await personal.switch(client, world.org)).status_code == 403
    assert (await personal.renew(client)).status_code == 200
    assert _events(audit, REUSE) == []


async def test_live_token_without_membership_is_revoked(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    """Defesa: não deveria existir, porque a remoção revoga na mesma transação"""
    bruno = await _login(client, token_issuer, world.bruno)
    await bruno.switch(client, world.org)
    async with db.session_factory() as session:
        await session.execute(
            delete(OrganizationMembership).where(OrganizationMembership.user_id == world.bruno.id)
        )
        await session.commit()

    res = await bruno.renew(client)

    assert res.status_code == 401
    assert await _tokens(db, world.bruno.id) == [(world.org, RevokeReason.MEMBERSHIP_REMOVED)]


# --- o que muda entre a leitura e a rotação ---


def _override_refresh_repository(
    client: AsyncClient, repository: type[SqlAlchemyRefreshTokenRepository]
) -> None:
    app = client._transport.app  # type: ignore[attr-defined]
    assert isinstance(app, FastAPI)

    def build(session: SessionDep) -> SqlAlchemyRefreshTokenRepository:
        return repository(session)

    app.dependency_overrides[get_refresh_token_repository] = build


@pytest.mark.parametrize(
    ("reason", "code", "reuses"),
    [
        (RevokeReason.LOGOUT, "invalid_refresh", 0),
        (RevokeReason.PASSWORD_RESET, "invalid_refresh", 0),
        (RevokeReason.MEMBERSHIP_REMOVED, "invalid_refresh", 0),
        (RevokeReason.ROTATED, "refresh_reuse_detected", 1),
    ],
)
async def test_revocation_during_refresh_is_judged_by_its_reason(
    client: AsyncClient,
    world: World,
    token_issuer: PyJwtTokenIssuer,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
    reason: RevokeReason,
    code: str,
    reuses: int,
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)

    class RevokedMidway(SqlAlchemyRefreshTokenRepository):
        async def rotate_token(self, **kwargs: Any) -> Any:
            await self.revoke(
                kwargs["current_token_id"], reason=reason, revoked_at=fake_clock.now()
            )
            return await super().rotate_token(**kwargs)

    _override_refresh_repository(client, RevokedMidway)

    res = await bruno.renew(client)

    assert (res.status_code, res.json()["detail"]["code"]) == (401, code)
    assert len(_events(audit, REUSE)) == reuses


async def test_context_switch_during_refresh_is_not_lost(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)
    switched: list[bool] = []

    class SwitchedMidway(SqlAlchemyRefreshTokenRepository):
        async def rotate_token(self, **kwargs: Any) -> Any:
            if not switched:
                switched.append(True)
                async with db.session_factory() as other:
                    await other.execute(update(RefreshToken).values(tenant_id=world.org))
                    await other.commit()
            return await super().rotate_token(**kwargs)

    _override_refresh_repository(client, SwitchedMidway)

    assert (await bruno.renew(client)).status_code == 200

    assert (bruno.claims["tid"], bruno.claims["trole"]) == (world.org, "member")
    assert await _tokens(db, world.bruno.id) == [
        (world.org, RevokeReason.ROTATED),
        (world.org, None),
    ]


async def test_token_rotated_between_check_and_switch_does_not_switch_the_successor(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    """Revisão do PR 142: a troca valida o token e só depois grava o tenant. Se um refresh o
    rotaciona nesse meio, a troca não pode cair no sucessor (mesma família) e responder 200"""
    bruno = await _login(client, token_issuer, world.bruno)

    class RotatedMidway(SqlAlchemyRefreshTokenRepository):
        async def switch_tenant(self, **kwargs: Any) -> bool:
            async with db.session_factory() as other:
                current = await other.get(RefreshToken, kwargs["token_id"])
                assert current is not None
                other.add(
                    RefreshToken(
                        user_id=current.user_id,
                        tenant_id=current.tenant_id,
                        token_hash="0" * 64,
                        family_id=current.family_id,
                        expires_at=current.expires_at,
                        created_at=current.created_at,
                    )
                )
                current.revoked_at = current.created_at
                current.revoke_reason = RevokeReason.ROTATED
                await other.commit()
            return await super().switch_tenant(**kwargs)

    _override_refresh_repository(client, RotatedMidway)

    res = await bruno.switch(client, world.org)

    assert (res.status_code, res.json()["detail"]["code"]) == (401, "invalid_refresh")
    assert await _tokens(db, world.bruno.id) == [
        (world.bruno.id, RevokeReason.ROTATED),
        (world.bruno.id, None),
    ]


async def test_tenant_that_never_settles_is_503(
    client: AsyncClient, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)
    attempts: list[bool] = []

    class NeverRotates(SqlAlchemyRefreshTokenRepository):
        async def rotate_token(self, **kwargs: Any) -> Any:
            attempts.append(True)
            return None

    _override_refresh_repository(client, NeverRotates)

    res = await bruno.renew(client)

    assert (res.status_code, res.json()["detail"]["code"]) == (503, "try_again")
    assert len(attempts) == 2


@pytest.mark.parametrize("operation", ["renew", "switch"])
@pytest.mark.parametrize(("deadlocks", "status"), [(1, 200), (2, 503)])
async def test_deadlock_retries_the_unit_once(
    client: AsyncClient,
    world: World,
    token_issuer: PyJwtTokenIssuer,
    operation: str,
    deadlocks: int,
    status: int,
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)
    await bruno.switch(client, world.org)
    calls: list[bool] = []

    class Deadlocking(SqlAlchemyOrganizationRepository):
        async def lock_membership_shared(self, organization_id: int, user_id: int) -> Role | None:
            calls.append(True)
            if len(calls) <= deadlocks:
                await self.rollback()
                raise TransientConflictError(1213)
            return await super().lock_membership_shared(organization_id, user_id)

    app = client._transport.app  # type: ignore[attr-defined]

    def build(session: SessionDep) -> SqlAlchemyOrganizationRepository:
        return Deadlocking(session)

    app.dependency_overrides[get_organization_repository] = build

    res = await (bruno.renew(client) if operation == "renew" else bruno.switch(client, world.org))

    assert res.status_code == status, res.text
    assert len(calls) == 2


# --- GET /me ---


async def test_me_shows_the_active_tenant_and_the_organizations(
    client: AsyncClient, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)
    organizations = [
        {
            "id": world.org,
            "legal_name": "Almeida Advogados",
            "trade_name": "Almeida",
            "role": "member",
        }
    ]

    personal = (await client.get("/me", headers=bruno.headers())).json()
    await bruno.switch(client, world.org)
    in_org = await client.get("/me", headers=bruno.headers())
    patched = await client.patch("/me", headers=bruno.headers(), json={"name": "Bruno"})

    assert personal["active_tenant"] == {
        "id": world.bruno.id,
        "kind": "personal",
        "role": "admin",
    }
    assert personal["organizations"] == organizations
    expected = {"id": world.org, "kind": "organization", "role": "member"}
    assert in_org.json()["active_tenant"] == expected
    assert patched.json()["active_tenant"] == expected
    assert patched.json()["organizations"] == organizations
    assert CNPJ not in in_org.text + patched.text


# --- ponta a ponta pelo gateway ---


async def test_real_tokens_carry_the_context_through_the_gateway(
    edge: AsyncClient,
    client: AsyncClient,
    world: World,
    token_issuer: PyJwtTokenIssuer,
) -> None:
    """O token emitido pelo auth passa pelo `RS256JwtVerifier` e vira os headers do tenant"""
    login = await edge.post(
        "/api/auth/login", json={"email": world.bruno.email, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}

    switched = await edge.post(
        "/api/auth/context",
        headers=bearer,
        json={"organization_id": world.org, "refresh_token": login.json()["refresh_token"]},
    )
    assert switched.status_code == 200, switched.text
    assert token_issuer.decode_access_token(switched.json()["access_token"])["tid"] == world.org
    in_org = {"Authorization": f"Bearer {switched.json()['access_token']}"}
    me = await edge.get("/api/me", headers=in_org)

    assert me.json()["active_tenant"] == {"id": world.org, "kind": "organization", "role": "member"}
    assert world.org >= ORG_TENANT_ID_FLOOR

    renewed = await edge.post(
        "/api/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}
    )
    again = await edge.get(
        "/api/me", headers={"Authorization": f"Bearer {renewed.json()['access_token']}"}
    )
    assert again.json()["active_tenant"]["id"] == world.org
    assert timedelta(seconds=renewed.json()["expires_in"]) == timedelta(minutes=15)
