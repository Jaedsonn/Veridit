"""Fixtures de teste para o `auth-service` (SQLite em memória + adaptadores determinísticos)."""

import base64
import io
import logging
import os
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path

import pytest
import structlog
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from auth_service.adapters.clock import FakeClock
from auth_service.adapters.cpf_protector import AesGcmCpfProtector
from auth_service.adapters.password_hasher import Argon2PasswordHasher
from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.config import Settings
from auth_service.main import create_app
from auth_service.models import Base, Tenant, TenantKind
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.logging import configure_logging
from veriditi_common.notifications import InMemoryNotifier
from veriditi_common.security import (
    INTERNAL_TOKEN_HEADER,
    TENANT_ID_HEADER,
    TENANT_ROLE_HEADER,
    USER_EMAIL_HEADER,
    USER_ID_HEADER,
)
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR

# O --import-mode=importlib não põe a pasta dos testes no sys.path; o auth_test_data precisa
sys.path.insert(0, str(Path(__file__).parent))

TOKEN = "test-internal-token-0123456789"
TEST_INTERNAL_TOKEN = TOKEN
TEST_PEPPER = "test-verification-pepper-0123456789"
TEST_CPF_ENCRYPTION_KEY = base64.b64encode(os.urandom(32)).decode()
TEST_CPF_HMAC_KEY = base64.b64encode(os.urandom(32)).decode()
TEST_MFA_KEY = Fernet.generate_key().decode()

RenderedLogs = Callable[[], str]


def gateway_headers(
    user_id: int, email: str = "pessoa@example.com", **extra: str
) -> dict[str, str]:
    """O que o gateway injeta depois de validar o JWT, na conta pessoal (tenant = usuário)"""
    return {
        INTERNAL_TOKEN_HEADER: TOKEN,
        USER_ID_HEADER: str(user_id),
        USER_EMAIL_HEADER: email,
        TENANT_ID_HEADER: str(user_id),
        TENANT_ROLE_HEADER: "admin",
        **extra,
    }


@pytest.fixture(scope="session")
def rsa_keypair() -> tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return priv_pem, pub_pem


@pytest.fixture
def settings(rsa_keypair: tuple[str, str]) -> Settings:
    priv_pem, pub_pem = rsa_keypair
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        service_name="auth",
        db_user="test",
        db_password=SecretStr("test"),
        internal_api_token=SecretStr(TOKEN),
        verification_pepper=SecretStr(TEST_PEPPER),
        verification_code_ttl_minutes=15,
        verification_max_attempts=5,
        verification_resend_cooldown_seconds=60,
        verification_max_resends_per_hour=5,
        jwt_private_key=SecretStr(priv_pem),
        jwt_public_key=pub_pem,
        access_token_ttl_seconds=900,
        refresh_token_ttl_days=7,
        cpf_encryption_key=SecretStr(TEST_CPF_ENCRYPTION_KEY),
        cpf_hmac_key=SecretStr(TEST_CPF_HMAC_KEY),
        mfa_encryption_key=SecretStr(TEST_MFA_KEY),
        # Os testes da Sprint 1 seguem com o login direto; os do MFA ligam por conta própria
        mfa_enforced=False,
    )


@pytest.fixture
def test_settings(settings: Settings) -> Settings:
    return settings


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def audit() -> InMemoryAuditLogger:
    return InMemoryAuditLogger()


@pytest.fixture
def audit_logger(audit: InMemoryAuditLogger) -> InMemoryAuditLogger:
    return audit


@pytest.fixture
def notifier() -> InMemoryNotifier:
    return InMemoryNotifier()


@pytest.fixture(scope="session")
def password_hasher() -> Argon2PasswordHasher:
    # Parâmetros rápidos do Argon2id para suíte de testes mantendo o algoritmo real
    return Argon2PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)


@pytest.fixture
def token_issuer(settings: Settings) -> PyJwtTokenIssuer:
    return PyJwtTokenIssuer(
        private_key_pem=settings.resolved_jwt_private_key(),
        public_key_pem=settings.resolved_jwt_public_key(),
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
        access_ttl_seconds=settings.access_token_ttl_seconds,
        refresh_ttl_days=settings.refresh_token_ttl_days,
    )


@pytest.fixture
def cpf_protector(settings: Settings) -> AesGcmCpfProtector:
    encryption_key, hmac_key = settings.resolved_cpf_keys()
    return AesGcmCpfProtector(encryption_key=encryption_key, hmac_key=hmac_key)


async def add_org_tenant_sentinel(database: Database) -> None:
    """O SQLite não tem os CHECKs de faixa nem o `AUTO_INCREMENT = 10^15` da 0010 (r2): um tenant
    sentinela logo abaixo do piso faz o próximo rowid (organização, #104) cair na faixa certa"""
    async with database.session_factory() as session:
        session.add(Tenant(id=ORG_TENANT_ID_FLOOR - 1, kind=TenantKind.LEGAL_ENTITY))
        await session.commit()


@pytest.fixture
async def db() -> AsyncIterator[Database]:
    database = Database("sqlite+aiosqlite:///:memory:")
    async with database.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await add_org_tenant_sentinel(database)
    yield database
    await database.dispose()


@pytest.fixture
async def client(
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
        settings=settings,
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
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac,
    ):
        yield ac


def _reset_logging() -> None:
    root = logging.getLogger()
    for handler in [h for h in root.handlers if h.name == "veriditi"]:
        root.removeHandler(handler)
    root.setLevel(logging.WARNING)
    structlog.reset_defaults()


@pytest.fixture
def reset_logging() -> Iterator[None]:
    """Desfaz o configure_logging, que mexe no root logger e no structlog"""
    yield
    _reset_logging()


@pytest.fixture
def rendered_logs(client: AsyncClient, reset_logging: None) -> RenderedLogs:
    """Saída do handler real, já redigida; pede o client antes porque o create_app reconfigura"""
    stream = io.StringIO()
    configure_logging("auth", stream=stream, level="DEBUG")
    return stream.getvalue
