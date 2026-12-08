"""Testes da #103 [S2-44]: tenant pessoal no cadastro, tenant da sessão e vínculos (§5.14)

O MySQL real (backfill, CHECK do CNPJ, GRANTs) fica em `tests/mysql/test_tenants_migration.py`.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pyotp
import pytest
from auth_test_data import common_identity
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, update

from auth_service.adapters.clock import FakeClock
from auth_service.adapters.cpf_protector import AesGcmCpfProtector
from auth_service.adapters.password_hasher import Argon2PasswordHasher
from auth_service.adapters.repositories import (
    SqlAlchemyOrganizationRepository,
    SqlAlchemyRefreshTokenRepository,
)
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.config import Settings
from auth_service.domain.errors import AlreadyMemberError
from auth_service.main import create_app
from auth_service.models import (
    ORG_TENANT_ID_FLOOR,
    MembershipRole,
    Organization,
    OrganizationMembership,
    PersonTenant,
    RefreshToken,
    Tenant,
    TenantKind,
)
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier

from .conftest import RenderedLogs

PASSWORD = "SenhaForte123"
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


async def _active_user(client: AsyncClient, notifier: InMemoryNotifier, email: str) -> int:
    reg = await client.post(
        "/auth/register",
        json={"name": "Pessoa", "email": email, "password": PASSWORD, **common_identity(email)},
    )
    assert reg.status_code == 201
    code = [n for n in notifier.sent if n.template == "email_verification"][-1].data["code"]
    assert (await client.post("/auth/verify-email", json={"email": email, "code": code})).is_success
    user_id: int = reg.json()["id"]
    return user_id


async def _login(client: AsyncClient, email: str) -> dict[str, str]:
    res = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert res.status_code == 200
    tokens: dict[str, str] = res.json()
    return tokens


async def _personal_tenant(db: Database, user_id: int) -> int | None:
    async with db.session_factory() as session:
        return await SqlAlchemyOrganizationRepository(session).personal_tenant_of(user_id)


async def _session_tenants(db: Database, user_id: int) -> list[int | None]:
    async with db.session_factory() as session:
        rows = await session.scalars(
            select(RefreshToken.tenant_id)
            .where(RefreshToken.user_id == user_id)
            .order_by(RefreshToken.id)
        )
        return list(rows)


async def test_register_creates_the_personal_tenant(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    user_id = await _active_user(client, notifier, "ana@example.com")

    async with db.session_factory() as session:
        person = await session.get(PersonTenant, await _personal_tenant(db, user_id))
        assert person is not None and person.user_id == user_id
        tenant = await session.get(Tenant, person.tenant_id)
        assert tenant is not None and tenant.kind is TenantKind.PERSON
        # Sem vínculo: o dono do tenant pessoal é admin implícito (D-U2)
        memberships = select(func.count()).select_from(OrganizationMembership)
        assert await session.scalar(memberships) == 0


async def test_personal_tenant_id_is_always_the_user_id(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    """r2: invariante, não acidente do backfill. Um tenant de organização antes do cadastro não
    desloca o id do tenant pessoal"""
    async with db.session_factory() as session:
        org_tenant = Tenant(kind=TenantKind.LEGAL_ENTITY, created_at=NOW, updated_at=NOW)
        session.add(org_tenant)
        await session.commit()
        assert org_tenant.id >= ORG_TENANT_ID_FLOOR  # sentinela do conftest

    ana = await _active_user(client, notifier, "ana@example.com")
    bruno = await _active_user(client, notifier, "bruno@example.com")

    assert await _personal_tenant(db, ana) == ana
    assert await _personal_tenant(db, bruno) == bruno
    await _login(client, "ana@example.com")
    assert await _session_tenants(db, ana) == [ana]


async def test_login_and_refresh_keep_the_session_tenant(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    user_id = await _active_user(client, notifier, "ana@example.com")
    tokens = await _login(client, "ana@example.com")

    refreshed = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert refreshed.status_code == 200
    tenant_id = await _personal_tenant(db, user_id)
    assert await _session_tenants(db, user_id) == [tenant_id, tenant_id]


async def test_refresh_of_a_token_without_tenant_falls_back_to_the_personal_one(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    """Token emitido entre a 0010 e o deploy do código (NULL até o contract da #105)"""
    user_id = await _active_user(client, notifier, "ana@example.com")
    tokens = await _login(client, "ana@example.com")
    async with db.session_factory() as session:
        stored = await session.scalar(select(RefreshToken).where(RefreshToken.user_id == user_id))
        assert stored is not None
        stored.tenant_id = None
        await session.commit()

    refreshed = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})

    assert refreshed.status_code == 200
    assert await _session_tenants(db, user_id) == [None, await _personal_tenant(db, user_id)]


async def test_login_repairs_a_missing_personal_tenant_and_audits(
    client: AsyncClient,
    notifier: InMemoryNotifier,
    db: Database,
    audit: InMemoryAuditLogger,
    rendered_logs: RenderedLogs,
) -> None:
    """Cadastro feito pelo código antigo na janela do deploy da 0010 (D2 do QA): o login cria o
    tenant pessoal, que é determinístico (id = user_id), e audita o reparo"""
    user_id = await _active_user(client, notifier, "ana@example.com")
    async with db.session_factory() as session:
        await session.execute(delete(PersonTenant).where(PersonTenant.user_id == user_id))
        await session.execute(delete(Tenant).where(Tenant.id == user_id))
        await session.commit()

    res = await client.post("/auth/login", json={"email": "ana@example.com", "password": PASSWORD})

    assert res.status_code == 200
    assert await _personal_tenant(db, user_id) == user_id
    assert await _session_tenants(db, user_id) == [user_id]
    repaired = [e for e in audit.events if e.action == "auth.tenant.personal_repaired"]
    assert [(e.actor_id, e.resource_id) for e in repaired] == [(user_id, str(user_id))]
    assert '"personal_tenant_repaired"' in rendered_logs()

    # O segundo login não repara de novo
    await _login(client, "ana@example.com")
    assert len([e for e in audit.events if e.action == "auth.tenant.personal_repaired"]) == 1


async def test_concurrent_repair_treats_duplicate_as_existing(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    """Dois logins concorrentes: o segundo INSERT dá 1062 e o repositório relê o tenant"""
    user_id = await _active_user(client, notifier, "ana@example.com")

    class LateRepository(SqlAlchemyOrganizationRepository):
        """Vê o tenant como ausente (o outro login ainda não tinha feito COMMIT)"""

        calls = 0

        async def personal_tenant_of(self, user_id: int) -> int | None:
            LateRepository.calls += 1
            if LateRepository.calls == 1:
                return None
            return await super().personal_tenant_of(user_id)

    async with db.session_factory() as session:
        tenant_id, created = await LateRepository(session).ensure_personal_tenant(
            user_id=user_id, now=NOW
        )

    assert (tenant_id, created) == (user_id, False)
    async with db.session_factory() as session:
        count = select(func.count()).where(PersonTenant.user_id == user_id)
        assert await session.scalar(count) == 1


async def _organization(db: Database, creator: int) -> int:
    async with db.session_factory() as session:
        tenant = Tenant(kind=TenantKind.LEGAL_ENTITY, created_at=NOW, updated_at=NOW)
        session.add(tenant)
        await session.flush()
        session.add(
            Organization(
                tenant_id=tenant.id,
                cnpj="12ABC34501DE35",
                legal_name="Escritório Exemplo Ltda.",
                created_by_user_id=creator,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await session.commit()
        return tenant.id


async def test_second_membership_of_the_same_pair_is_already_member(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    admin = await _active_user(client, notifier, "ana@example.com")
    member = await _active_user(client, notifier, "bruno@example.com")
    org = await _organization(db, admin)

    async with db.session_factory() as session:
        orgs = SqlAlchemyOrganizationRepository(session)
        await orgs.add_member(
            organization_id=org,
            user_id=admin,
            role=MembershipRole.ADMIN,
            added_by_user_id=None,
            now=NOW,
        )
        await orgs.add_member(
            organization_id=org,
            user_id=member,
            role=MembershipRole.MEMBER,
            added_by_user_id=admin,
            now=NOW,
        )
        with pytest.raises(AlreadyMemberError):
            await orgs.add_member(
                organization_id=org,
                user_id=member,
                role=MembershipRole.ADMIN,
                added_by_user_id=admin,
                now=NOW,
            )

    async with db.session_factory() as session:
        rows = await session.execute(
            select(OrganizationMembership.user_id, OrganizationMembership.role).order_by(
                OrganizationMembership.user_id
            )
        )
        assert rows.all() == [(admin, MembershipRole.ADMIN), (member, MembershipRole.MEMBER)]


async def test_subtype_cannot_point_to_a_tenant_of_the_other_kind(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    from sqlalchemy.exc import IntegrityError

    admin = await _active_user(client, notifier, "ana@example.com")
    personal = await _personal_tenant(db, admin)

    async with db.session_factory() as session:
        # FK composta (tenant_id, kind): organização no tenant `person` não existe
        session.add(
            Organization(
                tenant_id=personal,
                kind=TenantKind.LEGAL_ENTITY,
                cnpj="11222333000181",
                legal_name="X",
                created_by_user_id=admin,
                created_at=NOW,
                updated_at=NOW,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_refresh_token_repository_writes_the_tenant(
    client: AsyncClient, notifier: InMemoryNotifier, db: Database
) -> None:
    import uuid

    user_id = await _active_user(client, notifier, "ana@example.com")
    tenant_id = await _personal_tenant(db, user_id)
    assert tenant_id is not None
    async with db.session_factory() as session:
        token = await SqlAlchemyRefreshTokenRepository(session).create(
            user_id=user_id,
            tenant_id=tenant_id,
            token_hash="a" * 64,
            family_id=uuid.uuid4(),
            expires_at=NOW,
            created_ip=None,
            user_agent=None,
            now=NOW,
        )
    assert token.tenant_id == tenant_id


# Login com MFA (plano do rebase §6): a sessão só nasce no `SessionIssuer`, depois do 2º fator,
# e é lá que o tenant pessoal é lido, reparado e gravado em `refresh_tokens.tenant_id`.


@pytest.fixture
async def mfa_client(
    settings: Settings,
    db: Database,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
    notifier: InMemoryNotifier,
    password_hasher: Argon2PasswordHasher,
    token_issuer: PyJwtTokenIssuer,
    cpf_protector: AesGcmCpfProtector,
) -> AsyncIterator[AsyncClient]:
    """App com `MFA_ENFORCED=true`, o padrão de produção (o `client` do conftest desliga)"""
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
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac,
    ):
        yield ac


async def _mfa_token(client: AsyncClient, email: str) -> dict[str, Any]:
    res = await client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    body: dict[str, Any] = res.json()
    assert "mfa_token" in body and "access_token" not in body
    return body


async def _enroll_totp(client: AsyncClient, email: str, clock: FakeClock) -> str:
    """1º login (setup exigido) e TOTP confirmado pelo `mfa_token`; devolve o segredo"""
    token = (await _mfa_token(client, email))["mfa_token"]
    secret = (await client.post("/auth/mfa/totp/setup", json={"mfa_token": token})).json()["secret"]
    confirm = await client.post(
        "/auth/mfa/totp/confirm",
        json={"mfa_token": token, "code": pyotp.TOTP(secret).at(clock.now())},
    )
    assert confirm.status_code == 200, confirm.text
    clock.advance(seconds=30)  # o próximo código é de outro passo (anti-replay)
    return secret


async def _drop_personal_tenant(db: Database, user_id: int) -> None:
    """Simula o cadastro na janela do deploy da 0010: sem tenant pessoal e sessões sem tenant"""
    async with db.session_factory() as session:
        await session.execute(
            update(RefreshToken).where(RefreshToken.user_id == user_id).values(tenant_id=None)
        )
        await session.execute(delete(PersonTenant).where(PersonTenant.user_id == user_id))
        await session.execute(delete(Tenant).where(Tenant.id == user_id))
        await session.commit()


def _repairs(audit: InMemoryAuditLogger) -> list[int | None]:
    return [e.actor_id for e in audit.events if e.action == "auth.tenant.personal_repaired"]


async def test_mfa_setup_by_token_writes_the_session_tenant(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, db: Database, fake_clock: FakeClock
) -> None:
    """(iii) O primeiro TOTP pelo `mfa_token` (`ConfirmTotpSetup`) abre a sessão no tenant"""
    user_id = await _active_user(mfa_client, notifier, "ana@example.com")

    token = (await _mfa_token(mfa_client, "ana@example.com"))["mfa_token"]
    # Senha certa sem o 2º fator: nenhuma sessão ainda
    assert await _session_tenants(db, user_id) == []
    secret = (await mfa_client.post("/auth/mfa/totp/setup", json={"mfa_token": token})).json()[
        "secret"
    ]
    confirm = await mfa_client.post(
        "/auth/mfa/totp/confirm",
        json={"mfa_token": token, "code": pyotp.TOTP(secret).at(fake_clock.now())},
    )

    assert confirm.status_code == 200, confirm.text
    assert await _session_tenants(db, user_id) == [user_id]


async def test_mfa_verify_writes_the_session_tenant(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, db: Database, fake_clock: FakeClock
) -> None:
    """(i) Login de quem tem TOTP ativo: a sessão do `/auth/mfa/verify` fica no tenant pessoal"""
    user_id = await _active_user(mfa_client, notifier, "ana@example.com")
    secret = await _enroll_totp(mfa_client, "ana@example.com", fake_clock)

    body = await _mfa_token(mfa_client, "ana@example.com")
    assert body["mfa_required"] is True
    res = await mfa_client.post(
        "/auth/mfa/verify",
        json={
            "mfa_token": body["mfa_token"],
            "method": "totp",
            "code": pyotp.TOTP(secret).at(fake_clock.now()),
        },
    )

    assert res.status_code == 200, res.text
    assert await _session_tenants(db, user_id) == [user_id, user_id]


async def test_mfa_verify_repairs_a_missing_personal_tenant_and_audits(
    mfa_client: AsyncClient,
    notifier: InMemoryNotifier,
    db: Database,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
) -> None:
    """(ii) Sem tenant pessoal: a senha certa não escreve em `tenants`; o MFA verify repara"""
    user_id = await _active_user(mfa_client, notifier, "ana@example.com")
    secret = await _enroll_totp(mfa_client, "ana@example.com", fake_clock)
    await _drop_personal_tenant(db, user_id)

    body = await _mfa_token(mfa_client, "ana@example.com")
    assert await _personal_tenant(db, user_id) is None
    assert _repairs(audit) == []
    res = await mfa_client.post(
        "/auth/mfa/verify",
        json={
            "mfa_token": body["mfa_token"],
            "method": "totp",
            "code": pyotp.TOTP(secret).at(fake_clock.now()),
        },
    )

    assert res.status_code == 200, res.text
    assert await _personal_tenant(db, user_id) == user_id
    assert (await _session_tenants(db, user_id))[-1] == user_id
    assert _repairs(audit) == [user_id]


async def test_failed_mfa_does_not_create_the_tenant(
    mfa_client: AsyncClient,
    notifier: InMemoryNotifier,
    db: Database,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
) -> None:
    """(iv) Código errado no 2º fator: nem sessão nem tenant pessoal reparado"""
    user_id = await _active_user(mfa_client, notifier, "ana@example.com")
    await _enroll_totp(mfa_client, "ana@example.com", fake_clock)
    await _drop_personal_tenant(db, user_id)
    sessions_before = await _session_tenants(db, user_id)

    body = await _mfa_token(mfa_client, "ana@example.com")
    res = await mfa_client.post(
        "/auth/mfa/verify",
        json={"mfa_token": body["mfa_token"], "method": "totp", "code": "000000"},
    )

    assert res.status_code == 400, res.text
    assert await _personal_tenant(db, user_id) is None
    assert await _session_tenants(db, user_id) == sessions_before
    assert _repairs(audit) == []
