"""Testes da Issue [S2-01] (#18): MFA obrigatório com TOTP, e-mail e recuperação (RF04)"""

from collections.abc import AsyncIterator
from typing import Any

import jwt
import pyotp
import pytest
from auth_test_data import common_identity
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from auth_service.adapters.clock import FakeClock
from auth_service.adapters.cpf_protector import AesGcmCpfProtector
from auth_service.adapters.password_hasher import Argon2PasswordHasher
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.config import Settings
from auth_service.main import create_app
from auth_service.models import MfaRecoveryCode, UserMfa
from veriditi_common.audit import AuditOutcome, InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier

EMAIL = "mfa@example.com"
PASSWORD = "SenhaForte123"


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


async def _verified_user(client: AsyncClient, notifier: InMemoryNotifier) -> None:
    reg = await client.post(
        "/auth/register",
        json={"name": "Ana Souza", "email": EMAIL, "password": PASSWORD, **common_identity(EMAIL)},
    )
    assert reg.status_code == 201
    code = [n for n in notifier.sent if n.template == "email_verification"][-1].data["code"]
    assert (await client.post("/auth/verify-email", json={"email": EMAIL, "code": code})).is_success


async def _login(client: AsyncClient) -> dict[str, Any]:
    res = await client.post("/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert res.status_code == 200, res.text
    body: dict[str, Any] = res.json()
    return body


async def _enroll(
    client: AsyncClient, notifier: InMemoryNotifier, clock: FakeClock
) -> tuple[str, list[str]]:
    """Cadastro, 1º login e TOTP ativado; devolve o segredo e os códigos de recuperação"""
    await _verified_user(client, notifier)
    token = (await _login(client))["mfa_token"]
    secret = (await client.post("/auth/mfa/totp/setup", json={"mfa_token": token})).json()["secret"]
    confirm = await client.post(
        "/auth/mfa/totp/confirm",
        json={"mfa_token": token, "code": pyotp.TOTP(secret).at(clock.now())},
    )
    assert confirm.status_code == 200, confirm.text
    # O próximo código precisa ser de outro passo (anti-replay)
    clock.advance(seconds=30)
    return secret, confirm.json()["recovery_codes"]


def _totp(secret: str, clock: FakeClock) -> str:
    return pyotp.TOTP(secret).at(clock.now())


async def test_first_login_requires_setup_and_gives_no_session(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, token_issuer: PyJwtTokenIssuer
) -> None:
    await _verified_user(mfa_client, notifier)

    body = await _login(mfa_client)

    assert body["mfa_setup_required"] is True
    assert "access_token" not in body
    claims = jwt.decode(
        body["mfa_token"],
        token_issuer._public_key,
        algorithms=["RS256"],
        audience="mfa",
        options={"verify_exp": False},
    )
    # 5 minutos e aud próprio: o gateway (aud=veriditi) recusa este token
    assert claims["aud"] == "mfa"
    assert claims["exp"] - claims["iat"] == 300
    assert "email" not in claims


async def test_setup_and_confirm_enable_totp_and_open_the_session(
    mfa_client: AsyncClient,
    notifier: InMemoryNotifier,
    fake_clock: FakeClock,
    db: Database,
    audit: InMemoryAuditLogger,
) -> None:
    await _verified_user(mfa_client, notifier)
    token = (await _login(mfa_client))["mfa_token"]

    setup = await mfa_client.post("/auth/mfa/totp/setup", json={"mfa_token": token})
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/Veriditi:mfa%40example.com?")

    confirm = await mfa_client.post(
        "/auth/mfa/totp/confirm", json={"mfa_token": token, "code": _totp(secret, fake_clock)}
    )

    assert confirm.status_code == 200, confirm.text
    body = confirm.json()
    assert body["access_token"] and body["refresh_token"]
    codes = body["recovery_codes"]
    assert len(codes) == 10 == len(set(codes))
    assert all(len(c) == 9 and c[4] == "-" for c in codes)

    async with db.engine.connect() as conn:
        stored = (await conn.execute(select(MfaRecoveryCode.code_hash))).scalars().all()
        mfa_row = (await conn.execute(select(UserMfa))).one()
    # Só o HMAC fica no banco e o segredo TOTP fica cifrado
    assert len(stored) == 10 and not any(c.replace("-", "") in h for c in codes for h in stored)
    assert secret.encode() not in mfa_row.totp_secret_enc
    assert mfa_row.enabled_at is not None

    enabled = [e for e in audit.events if e.action == "auth.mfa.enabled"]
    assert len(enabled) == 1
    assert enabled[0].metadata == {"method": "totp", "recovery_codes": 10}

    # O mfa_token do 1º acesso é de uso único
    again = await mfa_client.post("/auth/mfa/totp/setup", json={"mfa_token": token})
    assert again.status_code == 401
    assert again.json()["detail"]["code"] == "invalid_mfa_token"

    me = await mfa_client.get(
        "/me",
        headers={
            "X-Internal-Token": "test-internal-token-0123456789",
            "X-User-Id": str(mfa_row.user_id),
            "X-User-Email": EMAIL,
        },
    )
    assert me.json()["mfa_enabled"] is True


async def test_confirm_without_setup_or_with_wrong_code(
    mfa_client: AsyncClient, notifier: InMemoryNotifier
) -> None:
    await _verified_user(mfa_client, notifier)
    token = (await _login(mfa_client))["mfa_token"]

    early = await mfa_client.post(
        "/auth/mfa/totp/confirm", json={"mfa_token": token, "code": "123456"}
    )
    assert early.status_code == 400
    assert early.json()["detail"]["code"] == "mfa_setup_not_started"

    await mfa_client.post("/auth/mfa/totp/setup", json={"mfa_token": token})
    wrong = await mfa_client.post(
        "/auth/mfa/totp/confirm", json={"mfa_token": token, "code": "000000"}
    )
    assert wrong.status_code == 400
    assert wrong.json()["detail"] == {
        "code": "invalid_mfa_code",
        "message": "Código incorreto.",
        "attempts_remaining": 4,
    }


async def test_login_with_mfa_asks_for_second_factor_and_totp_opens_session(
    mfa_client: AsyncClient,
    notifier: InMemoryNotifier,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
) -> None:
    secret, _ = await _enroll(mfa_client, notifier, fake_clock)

    body = await _login(mfa_client)
    assert body["mfa_required"] is True
    assert body["methods"] == ["totp", "email", "recovery_code"]
    assert "access_token" not in body

    res = await mfa_client.post(
        "/auth/mfa/verify",
        json={"mfa_token": body["mfa_token"], "method": "totp", "code": _totp(secret, fake_clock)},
    )

    assert res.status_code == 200, res.text
    assert res.json()["access_token"]
    succeeded = [e for e in audit.events if e.action == "auth.mfa.succeeded"]
    assert [e.metadata for e in succeeded] == [{"method": "totp"}]
    logins = [e for e in audit.events if e.action == "auth.session.login_succeeded"]
    assert logins[-1].metadata == {"mfa_method": "totp"}


async def test_totp_code_is_not_accepted_twice(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, fake_clock: FakeClock
) -> None:
    secret, _ = await _enroll(mfa_client, notifier, fake_clock)
    code = _totp(secret, fake_clock)

    first = await mfa_client.post(
        "/auth/mfa/verify",
        json={"mfa_token": (await _login(mfa_client))["mfa_token"], "method": "totp", "code": code},
    )
    replay = await mfa_client.post(
        "/auth/mfa/verify",
        json={"mfa_token": (await _login(mfa_client))["mfa_token"], "method": "totp", "code": code},
    )

    assert first.status_code == 200
    assert replay.status_code == 400
    assert replay.json()["detail"]["code"] == "invalid_mfa_code"


async def test_totp_accepts_one_step_of_clock_drift(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, fake_clock: FakeClock
) -> None:
    secret, _ = await _enroll(mfa_client, notifier, fake_clock)
    token = (await _login(mfa_client))["mfa_token"]
    fake_clock.advance(seconds=60)
    previous = pyotp.TOTP(secret).at(fake_clock.now(), counter_offset=-1)

    res = await mfa_client.post(
        "/auth/mfa/verify", json={"mfa_token": token, "method": "totp", "code": previous}
    )
    assert res.status_code == 200, res.text


async def test_five_failures_invalidate_the_mfa_token(
    mfa_client: AsyncClient,
    notifier: InMemoryNotifier,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
) -> None:
    secret, _ = await _enroll(mfa_client, notifier, fake_clock)
    token = (await _login(mfa_client))["mfa_token"]

    statuses = []
    for _ in range(5):
        res = await mfa_client.post(
            "/auth/mfa/verify", json={"mfa_token": token, "method": "totp", "code": "000000"}
        )
        statuses.append((res.status_code, res.json()["detail"]["code"]))

    assert statuses == [(400, "invalid_mfa_code")] * 4 + [(401, "mfa_locked")]
    # Nem o código certo passa depois do bloqueio
    after = await mfa_client.post(
        "/auth/mfa/verify",
        json={"mfa_token": token, "method": "totp", "code": _totp(secret, fake_clock)},
    )
    assert after.status_code == 401
    assert after.json()["detail"]["code"] == "mfa_locked"
    failed = [e for e in audit.events if e.action == "auth.mfa.failed"]
    assert len(failed) == 5
    assert all(e.outcome is AuditOutcome.FAILURE for e in failed)
    assert failed[-1].metadata == {"method": "totp", "failed_attempts": 5}


async def test_email_code_as_second_factor(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, fake_clock: FakeClock
) -> None:
    await _enroll(mfa_client, notifier, fake_clock)
    token = (await _login(mfa_client))["mfa_token"]

    sent = await mfa_client.post("/auth/mfa/email/send", json={"mfa_token": token})
    # Dentro do cooldown não sai outro código
    again = await mfa_client.post("/auth/mfa/email/send", json={"mfa_token": token})

    assert sent.status_code == again.status_code == 202
    emails = [n for n in notifier.sent if n.template == "mfa_code"]
    assert len(emails) == 1
    assert emails[0].to == EMAIL
    assert emails[0].data["name"] == "Ana Souza"
    assert emails[0].data["expires_in_minutes"] == 15
    code = emails[0].data["code"]

    res = await mfa_client.post(
        "/auth/mfa/verify", json={"mfa_token": token, "method": "email", "code": code}
    )
    assert res.status_code == 200, res.text

    # O código de e-mail também é de uso único
    other = (await _login(mfa_client))["mfa_token"]
    reuse = await mfa_client.post(
        "/auth/mfa/verify", json={"mfa_token": other, "method": "email", "code": code}
    )
    assert reuse.status_code == 400


async def test_expired_email_code_is_refused(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, fake_clock: FakeClock
) -> None:
    await _enroll(mfa_client, notifier, fake_clock)
    await mfa_client.post(
        "/auth/mfa/email/send", json={"mfa_token": (await _login(mfa_client))["mfa_token"]}
    )
    code = [n for n in notifier.sent if n.template == "mfa_code"][-1].data["code"]
    fake_clock.advance(minutes=16)

    token = (await _login(mfa_client))["mfa_token"]
    res = await mfa_client.post(
        "/auth/mfa/verify", json={"mfa_token": token, "method": "email", "code": code}
    )
    assert res.status_code == 400


async def test_recovery_code_works_once_and_is_audited(
    mfa_client: AsyncClient,
    notifier: InMemoryNotifier,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
) -> None:
    _, codes = await _enroll(mfa_client, notifier, fake_clock)
    # Minúsculas e sem hífen também valem
    typed = codes[0].lower().replace("-", "")

    first = await mfa_client.post(
        "/auth/mfa/verify",
        json={
            "mfa_token": (await _login(mfa_client))["mfa_token"],
            "method": "recovery_code",
            "code": typed,
        },
    )
    second = await mfa_client.post(
        "/auth/mfa/verify",
        json={
            "mfa_token": (await _login(mfa_client))["mfa_token"],
            "method": "recovery_code",
            "code": codes[0],
        },
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 400
    assert [e.action for e in audit.events].count("auth.mfa.recovery_code_used") == 1


async def test_mfa_token_rules(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, fake_clock: FakeClock
) -> None:
    secret, _ = await _enroll(mfa_client, notifier, fake_clock)
    verify_token = (await _login(mfa_client))["mfa_token"]

    # Token de verificação não serve para o setup, e já ativo não refaz o setup
    setup = await mfa_client.post("/auth/mfa/totp/setup", json={"mfa_token": verify_token})
    assert setup.status_code == 401

    garbage = await mfa_client.post(
        "/auth/mfa/verify", json={"mfa_token": "x.y.z", "method": "totp", "code": "123456"}
    )
    assert garbage.status_code == 401
    assert garbage.json()["detail"]["code"] == "invalid_mfa_token"

    fake_clock.advance(minutes=6)
    expired = await mfa_client.post(
        "/auth/mfa/verify",
        json={"mfa_token": verify_token, "method": "totp", "code": _totp(secret, fake_clock)},
    )
    assert expired.status_code == 401
    assert expired.json()["detail"]["code"] == "invalid_mfa_token"


async def test_access_token_is_not_an_mfa_token(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, fake_clock: FakeClock
) -> None:
    secret, _ = await _enroll(mfa_client, notifier, fake_clock)
    token = (await _login(mfa_client))["mfa_token"]
    session = await mfa_client.post(
        "/auth/mfa/verify",
        json={"mfa_token": token, "method": "totp", "code": _totp(secret, fake_clock)},
    )

    res = await mfa_client.post(
        "/auth/mfa/email/send", json={"mfa_token": session.json()["access_token"]}
    )
    assert res.status_code == 401


async def test_mfa_requests_are_validated(mfa_client: AsyncClient) -> None:
    for path, body in [
        ("/auth/mfa/totp/confirm", {"mfa_token": "t", "code": "12345"}),
        ("/auth/mfa/verify", {"mfa_token": "t", "method": "sms", "code": "123456"}),
        ("/auth/mfa/totp/setup", {}),
    ]:
        assert (await mfa_client.post(path, json=body)).status_code == 422, path


async def test_enabled_mfa_is_required_even_when_not_enforced(
    mfa_client: AsyncClient,
    client: AsyncClient,
    notifier: InMemoryNotifier,
    fake_clock: FakeClock,
) -> None:
    """MFA_ENFORCED=false só dispensa o setup; quem ativou o TOTP continua desafiado"""
    await _enroll(mfa_client, notifier, fake_clock)

    body = await _login(client)

    assert body["mfa_required"] is True


async def test_password_reset_keeps_mfa_required(
    mfa_client: AsyncClient, notifier: InMemoryNotifier, fake_clock: FakeClock
) -> None:
    """Critério do #19: redefinir a senha não desliga o segundo fator"""
    await _enroll(mfa_client, notifier, fake_clock)
    await mfa_client.post("/auth/password/forgot", json={"email": EMAIL})
    token = [n for n in notifier.sent if n.template == "password_reset"][-1].data["token"]
    reset = await mfa_client.post(
        "/auth/password/reset", json={"token": token, "new_password": "OutraSenha456"}
    )
    assert reset.status_code == 204

    res = await mfa_client.post("/auth/login", json={"email": EMAIL, "password": "OutraSenha456"})

    assert res.json()["mfa_required"] is True


async def test_logged_in_user_without_mfa_sets_it_up_through_me(
    client: AsyncClient,
    notifier: InMemoryNotifier,
    fake_clock: FakeClock,
    audit: InMemoryAuditLogger,
) -> None:
    """Sessão aberta com MFA_ENFORCED=false: a web manda para /mfa/configurar (#20)"""
    await _verified_user(client, notifier)
    session = await _login(client)
    assert "access_token" in session
    me = (await client.get("/me", headers=_internal(1))).json()
    assert me["mfa_enabled"] is False

    setup = await client.post("/me/mfa/totp/setup", headers=_internal(me["id"]))
    secret = setup.json()["secret"]
    wrong = await client.post(
        "/me/mfa/totp/confirm", json={"code": "000000"}, headers=_internal(me["id"])
    )
    assert wrong.status_code == 400
    assert wrong.json()["detail"] == {"code": "invalid_mfa_code", "message": "Código incorreto."}

    ok = await client.post(
        "/me/mfa/totp/confirm",
        json={"code": _totp(secret, fake_clock)},
        headers=_internal(me["id"]),
    )

    assert ok.status_code == 200, ok.text
    assert len(ok.json()["recovery_codes"]) == 10
    assert (await client.get("/me", headers=_internal(me["id"]))).json()["mfa_enabled"] is True
    again = await client.post("/me/mfa/totp/setup", headers=_internal(me["id"]))
    assert again.status_code == 409
    assert [e.action for e in audit.events].count("auth.mfa.enabled") == 1
    # Daqui em diante o login pede o 2º fator
    assert (await _login(client))["mfa_required"] is True


async def test_me_mfa_routes_require_the_session(client: AsyncClient) -> None:
    res = await client.post("/me/mfa/totp/setup")
    assert res.status_code == 401
    unknown = await client.post("/me/mfa/totp/setup", headers=_internal(999))
    assert unknown.status_code == 404


def _internal(user_id: int) -> dict[str, str]:
    return {
        "X-Internal-Token": "test-internal-token-0123456789",
        "X-User-Id": str(user_id),
        "X-User-Email": EMAIL,
    }
