"""Fixtures dos testes contra MySQL real (make db-test-contract)"""

import os
from collections.abc import Iterator
from pathlib import Path

import pymysql
import pytest
from alembic import command
from alembic.config import Config

from auth_service.config import get_settings

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"
HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
# Filhas antes de users (FK RESTRICT)
AUTH_TABLES = (
    "mfa_challenges",
    "mfa_recovery_codes",
    "user_mfa",
    "oab_situation_periods",
    "oab_registrations",
    "refresh_tokens",
    "organization_memberships",
    "organizations",
    "person_tenants",
    "tenants",
    "email_verification_codes",
    "password_reset_tokens",
    "users",
)


def _purge_auth_tables() -> None:
    """Esvazia as tabelas antes do downgrade: o da 0009 falha (1062) se duas contas
    informaram o mesmo número (#64), e o base apaga tudo de qualquer jeito"""
    with (
        pymysql.connect(
            host=HOST, port=PORT, user="migrator", password=MIGRATOR_PASSWORD,
            database="veriditi", autocommit=True,
        ) as conn,
        conn.cursor() as cur,
    ):  # fmt: skip
        cur.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'veriditi'"
        )
        existing = {row[0] for row in cur.fetchall()}
        for table in AUTH_TABLES:
            if table in existing:
                cur.execute(f"DELETE FROM {table}")  # noqa: S608


@pytest.fixture
def migrated(monkeypatch: pytest.MonkeyPatch) -> Iterator[Config]:
    # Síncrono de propósito: o env.py chama asyncio.run e não pode rodar dentro de um loop
    for key, value in {
        "DB_HOST": HOST,
        "DB_PORT": str(PORT),
        "DB_NAME": "veriditi",
        "DB_USER": "auth_svc",
        "DB_MIGRATOR_USER": "migrator",
        "DB_MIGRATOR_PASSWORD": MIGRATOR_PASSWORD,
    }.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "head")
    yield cfg
    _purge_auth_tables()
    command.downgrade(cfg, "base")
    get_settings.cache_clear()


@pytest.fixture
def auth_database_url(migrated: Config) -> str:
    """URL do runtime (auth_svc) já com o schema em head"""
    return f"mysql+aiomysql://auth_svc:{AUTH_PASSWORD}@{HOST}:{PORT}/veriditi"
