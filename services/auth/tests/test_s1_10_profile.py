"""Testes da Issue [S1-10] (#10): Perfil e senha (`GET /me`, `PATCH /me`, `POST /me/password`)."""

from typing import Any

from auth_test_data import common_identity, cpf_for_email, make_cpf
from httpx import AsyncClient
from sqlalchemy import select, update

from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.models import User
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier

from .conftest import RenderedLogs

TEST_INTERNAL_TOKEN = "test-internal-token-0123456789"


def gateway_headers(
    user_id: int,
    email: str = "perfil@example.com",
    *,
    session_id: str | None = None,
) -> dict[str, str]:
    headers = {
        "X-Internal-Token": TEST_INTERNAL_TOKEN,
        "X-User-Id": str(user_id),
        "X-User-Email": email,
    }
    if session_id is not None:
        headers["X-Session-Id"] = session_id
    return headers


async def _setup_active_user(
    client: AsyncClient,
    notifier: InMemoryNotifier,
    *,
    email: str = "perfil@example.com",
    password: str = "SenhaForte123",
    identity: dict[str, Any] | None = None,
) -> int:
    reg = await client.post(
        "/auth/register",
        json={
            "name": "Nome Inicial",
            "email": email,
            "password": password,
            **(identity or common_identity(email)),
        },
    )
    assert reg.status_code == 201
    user_id: int = reg.json()["id"]
    sent = [n for n in notifier.sent if n.template == "email_verification"]
    code = sent[-1].data["code"]
    await client.post("/auth/verify-email", json={"email": email, "code": code})
    return user_id


async def test_me_requires_gateway_headers_and_returns_profile(
    client: AsyncClient,
    notifier: InMemoryNotifier,
) -> None:
    user_id = await _setup_active_user(client, notifier)

    # Sem X-Internal-Token / X-User-Id -> 401
    unauth = await client.get("/me")
    assert unauth.status_code == 401

    # Usuário inexistente -> 404
    not_found = await client.get("/me", headers=gateway_headers(99999))
    assert not_found.status_code == 404

    # Autenticado via headers do Gateway -> 200
    res = await client.get("/me", headers=gateway_headers(user_id))
    assert res.status_code == 200
    body = res.json()
    assert body["id"] == user_id
    assert body["name"] == "Nome Inicial"
    assert body["email"] == "perfil@example.com"
    assert body["status"] == "active"
    assert body["email_verified_at"] is not None
    assert body["created_at"] is not None
    cpf = cpf_for_email("perfil@example.com")
    assert body["user_type"] == "common"
    assert body["cpf_masked"] == f"***.{cpf[4:7]}.{cpf[8:11]}-**"
    assert body["oab"] is None
    assert "cpf" not in body
    assert cpf not in res.text and cpf.replace(".", "").replace("-", "") not in res.text


async def test_me_shows_lawyer_oab_as_informed(
    client: AsyncClient,
    notifier: InMemoryNotifier,
) -> None:
    identity = {
        "user_type": "lawyer",
        "cpf": "529.982.247-25",
        "oab": {"number": "0042", "uf": "ba", "kind": "principal"},
    }
    user_id = await _setup_active_user(client, notifier, email="adv@example.com", identity=identity)

    res = await client.get("/me", headers=gateway_headers(user_id, "adv@example.com"))

    assert res.status_code == 200
    body = res.json()
    assert body["user_type"] == "lawyer"
    assert body["cpf_masked"] == "***.982.247-**"
    # Lida de oab_registrations (#64): pendente até o operador conferir no CNA
    assert body["oab"] == {
        "number": "42",
        "uf": "BA",
        "kind": "principal",
        "status": "pending",
        "situation": "active",
    }
    [registration] = body["oab_registrations"]
    assert registration["status"] == "pending"
    assert registration["inscribed_at"] is None and registration["verified_at"] is None
    assert '"verified"' not in res.text


async def test_patch_me_updates_name_ignores_mass_assignment_and_audits_fields(
    client: AsyncClient,
    notifier: InMemoryNotifier,
    audit_logger: InMemoryAuditLogger,
) -> None:
    user_id = await _setup_active_user(client, notifier, email="patch@example.com")

    res = await client.patch(
        "/me",
        headers=gateway_headers(user_id, "patch@example.com"),
        json={
            "name": "  Novo Nome Atualizado  ",
            "email": "atacante@example.com",
            "status": "blocked",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["name"] == "Novo Nome Atualizado"
    # Campos sensíveis ignorados (proteção contra mass assignment — #10)
    assert body["email"] == "patch@example.com"
    assert body["status"] == "active"

    events = [e for e in audit_logger.events if e.action == "auth.profile.updated"]
    assert len(events) == 1
    assert events[0].actor_id == user_id
    assert events[0].metadata == {"fields": ["name"]}


async def test_patch_me_never_changes_type_cpf_or_oab(
    client: AsyncClient,
    notifier: InMemoryNotifier,
    audit_logger: InMemoryAuditLogger,
    db: Database,
) -> None:
    email = "fixo@example.com"
    user_id = await _setup_active_user(client, notifier, email=email)
    async with db.session_factory() as session:
        before = await session.scalar(select(User.cpf_hmac).where(User.id == user_id))

    other_cpf = make_cpf(4242)
    res = await client.patch(
        "/me",
        headers=gateway_headers(user_id, email),
        json={
            "user_type": "lawyer",
            "cpf": other_cpf,
            "oab": {"number": "1", "uf": "BA", "kind": "principal"},
        },
    )

    assert res.status_code == 200
    body = res.json()
    cpf = cpf_for_email(email)
    assert body["user_type"] == "common"
    assert body["cpf_masked"] == f"***.{cpf[4:7]}.{cpf[8:11]}-**"
    assert body["oab"] is None
    async with db.session_factory() as session:
        user = await session.scalar(select(User).where(User.id == user_id))
        assert user is not None
        assert user.cpf_hmac == before
        assert (user.user_type.value, user.oab_number) == ("common", None)
    [event] = [e for e in audit_logger.events if e.action == "auth.profile.updated"]
    assert event.metadata == {"fields": []}


async def test_change_password_preserves_current_session_via_x_session_id_and_revokes_others(
    client: AsyncClient,
    notifier: InMemoryNotifier,
    token_issuer: PyJwtTokenIssuer,
    audit_logger: InMemoryAuditLogger,
) -> None:
    user_id = await _setup_active_user(client, notifier, email="senha@example.com")

    # Cria duas sessões ativas (dispositivo A = sessão atual; dispositivo B = outra sessão)
    login_a = await client.post(
        "/auth/login",
        json={"email": "senha@example.com", "password": "SenhaForte123"},
    )
    login_b = await client.post(
        "/auth/login",
        json={"email": "senha@example.com", "password": "SenhaForte123"},
    )
    tokens_a = login_a.json()
    tokens_b = login_b.json()
    refresh_a = tokens_a["refresh_token"]
    refresh_b = tokens_b["refresh_token"]
    session_id_a: str = token_issuer.decode_access_token(tokens_a["access_token"])["sid"]

    # Senha atual incorreta -> 400
    wrong_current = await client.post(
        "/me/password",
        headers=gateway_headers(user_id, "senha@example.com", session_id=session_id_a),
        json={
            "current_password": "SenhaIncorreta999",
            "new_password": "NovaSenhaValida456",
        },
    )
    assert wrong_current.status_code == 400
    assert wrong_current.json()["detail"]["code"] == "invalid_current_password"

    # Nova senha fraca -> 422
    weak_new = await client.post(
        "/me/password",
        headers=gateway_headers(user_id, "senha@example.com", session_id=session_id_a),
        json={
            "current_password": "SenhaForte123",
            "new_password": "curta",
        },
    )
    assert weak_new.status_code == 422

    # Alteração válida com o contrato oficial `{current_password, new_password}` + `X-Session-Id`
    # injetado pelo Gateway a partir da claim `sid` do JWT -> preserva a sessão A e revoga a B
    changed = await client.post(
        "/me/password",
        headers=gateway_headers(user_id, "senha@example.com", session_id=session_id_a),
        json={
            "current_password": "SenhaForte123",
            "new_password": "NovaSenhaValida456",
        },
    )
    assert changed.status_code == 204
    assert len([e for e in audit_logger.events if e.action == "auth.password.changed"]) == 1

    # Outra sessão (refresh_b) foi revogada
    refresh_b_res = await client.post("/auth/refresh", json={"refresh_token": refresh_b})
    assert refresh_b_res.status_code == 401

    # Sessão atual (refresh_a, identificada por family_id == X-Session-Id) continua ativa
    refresh_a_res = await client.post("/auth/refresh", json={"refresh_token": refresh_a})
    assert refresh_a_res.status_code == 200

    # Login com a nova senha funciona
    new_login = await client.post(
        "/auth/login",
        json={"email": "senha@example.com", "password": "NovaSenhaValida456"},
    )
    assert new_login.status_code == 200


async def test_me_rejects_cpf_copied_from_another_user(
    client: AsyncClient,
    notifier: InMemoryNotifier,
    db: Database,
    rendered_logs: RenderedLogs,
) -> None:
    owner = await _setup_active_user(client, notifier, email="dono@example.com")
    target = await _setup_active_user(client, notifier, email="alvo@example.com")
    # Com o AAD fixo o cpf_enc de outra linha decifra; só o cpf_hmac da linha denuncia a cópia
    async with db.session_factory() as session:
        stolen = await session.scalar(select(User.cpf_enc).where(User.id == owner))
        await session.execute(update(User).where(User.id == target).values(cpf_enc=stolen))
        await session.commit()

    res = await client.get("/me", headers=gateway_headers(target, "alvo@example.com"))
    owner_ok = await client.get("/me", headers=gateway_headers(owner, "dono@example.com"))

    assert res.status_code == 500
    assert res.json()["detail"]["code"] == "internal_error"
    assert owner_ok.status_code == 200
    logs = rendered_logs()
    assert '"cpf_integrity_mismatch"' in logs and f'"user_id": {target}' in logs
    for email in ("dono@example.com", "alvo@example.com"):
        cpf = cpf_for_email(email)
        for leaked in (cpf, cpf.replace(".", "").replace("-", ""), cpf[4:11]):
            assert leaked not in res.text
            assert leaked not in logs
