import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from capture_service.config import Settings
from capture_service.domain import (
    BlockedUrlError,
    Capture,
    DependencyUnavailableError,
    InsufficientCreditsError,
)
from capture_service.main import create_app
from capture_service.models import Base
from capture_service.ports import CaptureResult, StoredEvidence
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier
from veriditi_common.security import (
    INTERNAL_TOKEN_HEADER,
    TENANT_ID_HEADER,
    TENANT_ROLE_HEADER,
    USER_EMAIL_HEADER,
    USER_ID_HEADER,
)

TOKEN = "test-internal-token-0123456789"
START = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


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


class FakeClock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


@dataclass
class FakeCredits:
    balance: int = 10
    down: bool = False
    debits: dict[str, int] = field(default_factory=dict)
    refunds: list[str] = field(default_factory=list)
    # Em qual tenant e por quem cada débito foi feito, e em qual tenant cada estorno foi pedido
    debit_tenants: dict[str, int] = field(default_factory=dict)
    debit_actors: dict[str, int] = field(default_factory=dict)
    refund_tenants: list[int] = field(default_factory=list)

    async def debit(
        self,
        *,
        tenant_id: int,
        actor_user_id: int,
        amount: int,
        reference_id: str,
        notify_email: str | None,
    ) -> None:
        if self.down:
            raise DependencyUnavailableError()
        if amount > self.balance:
            raise InsufficientCreditsError()
        self.balance -= amount
        self.debits[reference_id] = amount
        self.debit_tenants[reference_id] = tenant_id
        self.debit_actors[reference_id] = actor_user_id

    async def refund(self, *, tenant_id: int, reference_id: str) -> bool:
        self.refund_tenants.append(tenant_id)
        # Como o payment: o estorno só acha o débito do mesmo tenant
        if self.debit_tenants.get(reference_id) != tenant_id:
            return False
        if reference_id not in self.refunds:
            self.balance += self.debits[reference_id]
            self.refunds.append(reference_id)
        return True


@dataclass
class FakeQueue:
    down: bool = False
    jobs: list[tuple[str, str | None]] = field(default_factory=list)
    job_tenants: list[int] = field(default_factory=list)

    async def enqueue(
        self, capture_id: object, *, tenant_id: int, notify_email: str | None
    ) -> None:
        if self.down:
            raise DependencyUnavailableError()
        self.jobs.append((str(capture_id), notify_email))
        self.job_tenants.append(tenant_id)


@dataclass
class FakeGuard:
    blocked: set[str] = field(default_factory=lambda: {"http://169.254.169.254/"})

    async def ensure_public(self, url: str) -> None:
        if url in self.blocked:
            raise BlockedUrlError()


@dataclass
class FakeEvidenceStore:
    down: bool = False
    stored: list[tuple[Capture, CaptureResult]] = field(default_factory=list)
    names: list[list[str]] = field(default_factory=list)

    async def store(self, capture: Capture, result: CaptureResult) -> StoredEvidence:
        if self.down:
            raise DependencyUnavailableError()
        # O diretório temporário ainda existe aqui
        self.names.append([Path(f.path).read_bytes().decode() for f in result.files])  # noqa: ASYNC240
        self.stored.append((capture, result))
        return StoredEvidence(evidence_id=uuid.uuid4(), manifest_sha256="ab" * 32)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_password="test",  # type: ignore[arg-type]
        internal_api_token=TOKEN,  # type: ignore[arg-type]
    )


@pytest.fixture
async def db() -> AsyncIterator[Database]:
    database = Database("sqlite+aiosqlite:///:memory:")
    async with database.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield database
    await database.dispose()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def audit() -> InMemoryAuditLogger:
    return InMemoryAuditLogger()


@pytest.fixture
def notifier() -> InMemoryNotifier:
    return InMemoryNotifier()


@pytest.fixture
def credits() -> FakeCredits:
    return FakeCredits()


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
def guard() -> FakeGuard:
    return FakeGuard()


@pytest.fixture
def evidence_store() -> FakeEvidenceStore:
    return FakeEvidenceStore()


@pytest.fixture
async def app(
    settings: Settings,
    db: Database,
    audit: InMemoryAuditLogger,
    credits: FakeCredits,
    queue: FakeQueue,
    guard: FakeGuard,
    clock: FakeClock,
) -> AsyncIterator[FastAPI]:
    application = create_app(
        settings, db, audit, credits=credits, queue=queue, url_guard=guard, clock=clock
    )
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
