from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from storage_service.adapters.memory_store import InMemoryObjectStore
from storage_service.adapters.memory_timeline import InMemoryTimeline
from storage_service.config import MIB, Settings
from storage_service.main import create_app
from storage_service.models import Base
from storage_service.ports import ReportAuthor
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.security import (
    INTERNAL_TOKEN_HEADER,
    TENANT_ID_HEADER,
    TENANT_ROLE_HEADER,
    USER_EMAIL_HEADER,
    USER_ID_HEADER,
)

TOKEN = "test-internal-token-0123456789"
START = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)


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


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_password="test",  # type: ignore[arg-type]
        internal_api_token=TOKEN,  # type: ignore[arg-type]
        upload_part_bytes=5 * MIB,
        max_evidence_file_bytes=16 * MIB,
        system_version="0.1.0-test",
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
def store(clock: FakeClock) -> InMemoryObjectStore:
    return InMemoryObjectStore(clock, retention_days=1825)


@pytest.fixture
def timeline() -> InMemoryTimeline:
    return InMemoryTimeline()


async def report_profile(user_id: int, _email: str) -> ReportAuthor:
    return ReportAuthor(f"Autora {user_id}", "***.123.456-**")


@pytest.fixture
async def app(
    settings: Settings,
    db: Database,
    audit: InMemoryAuditLogger,
    store: InMemoryObjectStore,
    clock: FakeClock,
    timeline: InMemoryTimeline,
) -> AsyncIterator[FastAPI]:
    application = create_app(
        settings,
        db,
        audit,
        object_store=store,
        clock=clock,
        timeline=timeline,
        report_profile=report_profile,
    )
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
