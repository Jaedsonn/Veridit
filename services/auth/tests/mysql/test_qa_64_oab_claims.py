"""QA da #64 contra MySQL real: corrida de verificação e o downgrade da 0009"""

import asyncio
import hashlib
import os
from datetime import date

import pymysql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL

from auth_service.adapters.clock import SystemClock
from auth_service.adapters.repositories import SqlAlchemyOabRegistrationRepository
from auth_service.domain.errors import OabVerifiedElsewhereError
from auth_service.models import OabRegistrationKind, OabUf
from auth_service.use_cases.oab_registrations import (
    EvidenceKind,
    OperatorEvidence,
    ReviewDecision,
    ReviewOabRegistration,
    ReviewOabRegistrationCommand,
)
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
EVIDENCE = OperatorEvidence("qa", EvidenceKind.CNA_PUBLIC_LOOKUP, "consulta CNA")
ACCOUNTS = 6


def _connect(user: str = "auth_svc", password: str = AUTH_PASSWORD) -> pymysql.Connection:
    return pymysql.connect(
        host=HOST, port=PORT, user=user, password=password, database="veriditi", autocommit=True
    )


def _migrator() -> pymysql.Connection:
    return _connect("migrator", MIGRATOR_PASSWORD)


def _lawyer(cur: pymysql.cursors.Cursor, email: str, number: str, uf: str = "SP") -> int:
    cur.execute(
        "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac, oab_number, "
        "oab_uf, oab_kind) VALUES (%s, 'N', 'x', 'lawyer', %s, %s, %s, %s, 'principal')",
        (email, b"\x01" + os.urandom(39), hashlib.sha256(email.encode()).hexdigest(), number, uf),
    )
    return int(cur.lastrowid)


def _database() -> Database:
    url = URL.create(
        "mysql+aiomysql",
        username="auth_svc",
        password=AUTH_PASSWORD,
        host=HOST,
        port=PORT,
        database="veriditi",
        query={"charset": "utf8mb4"},
    )
    return Database(url.render_as_string(hide_password=False))


def test_concurrent_claims_and_concurrent_verifications_leave_one_verified(
    migrated: Config,
) -> None:
    """Corrida completa pela aplicação: N contas reivindicam o mesmo número ao mesmo tempo
    (todas entram, D-U6) e o operador verifica todas ao mesmo tempo (só uma fica verified)"""
    with _connect() as conn, conn.cursor() as cur:
        users = [_lawyer(cur, f"u{i}@example.com", str(1000 + i)) for i in range(ACCOUNTS)]

    async def claim(user_id: int) -> int:
        db = _database()
        try:
            async with db.session_factory() as session:
                reg = await SqlAlchemyOabRegistrationRepository(session).create(
                    user_id=user_id,
                    uf=OabUf.RJ,
                    number="4242",
                    kind=OabRegistrationKind.PRINCIPAL,
                    now=SystemClock().now(),
                )
                return reg.id
        finally:
            await db.dispose()

    async def verify(registration_id: int) -> str:
        db = _database()
        try:
            async with db.session_factory() as session:
                await ReviewOabRegistration(
                    SqlAlchemyOabRegistrationRepository(session),
                    InMemoryAuditLogger(),
                    SystemClock(),
                ).execute(
                    ReviewOabRegistrationCommand(
                        registration_id=registration_id,
                        decision=ReviewDecision.VERIFIED,
                        evidence=EVIDENCE,
                        inscribed_at=date(2019, 3, 1),
                    )
                )
            return "verified"
        except OabVerifiedElsewhereError:
            return "conflict"
        finally:
            await db.dispose()

    async def race() -> list[str]:
        ids = await asyncio.gather(*(claim(u) for u in users))
        assert len(set(ids)) == ACCOUNTS
        return list(await asyncio.gather(*(verify(i) for i in ids)))

    outcomes = asyncio.run(race())

    assert sorted(outcomes) == ["conflict"] * (ACCOUNTS - 1) + ["verified"]
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT status, COUNT(*) FROM oab_registrations WHERE oab_number = '4242' "
            "GROUP BY status ORDER BY status"
        )
        assert cur.fetchall() == (("pending", ACCOUNTS - 1), ("verified", 1))


def _two_accounts_with_same_supplementary(cur: pymysql.cursors.Cursor) -> tuple[int, int]:
    """users.oab_* diferentes (o UNIQUE de users volta sem erro), mas a mesma suplementar"""
    regs = []
    for email, principal in (("ana@example.com", "100"), ("bruno@example.com", "200")):
        user_id = _lawyer(cur, email, principal)
        cur.execute(
            "INSERT INTO oab_registrations (user_id, oab_uf, oab_number, oab_kind) "
            "VALUES (%s, 'RJ', '999', 'suplementar')",
            (user_id,),
        )
        regs.append(int(cur.lastrowid))
    return regs[0], regs[1]


def _restore_after_failed_downgrade(cfg: Config, duplicate: int) -> None:
    with _migrator() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM oab_registrations WHERE id = %s", (duplicate,))
        cur.execute("SHOW INDEX FROM users WHERE Key_name = 'uq_users_oab_uf_oab_number'")
        if cur.fetchall():
            cur.execute("ALTER TABLE users DROP INDEX uq_users_oab_uf_oab_number")
    command.downgrade(cfg, "0008")
    command.upgrade(cfg, "head")


def test_rejecting_the_duplicate_claim_does_not_unblock_the_downgrade(migrated: Config) -> None:
    """§11 manda o operador rejeitar a reivindicação errada antes de voltar, mas o UNIQUE da 0008
    vale para qualquer status: a rejeitada continua colidindo"""
    with _connect() as conn, conn.cursor() as cur:
        _, bruno_reg = _two_accounts_with_same_supplementary(cur)
        cur.execute(
            "UPDATE oab_registrations SET status = 'rejected', verified_at = NOW(6) WHERE id = %s",
            (bruno_reg,),
        )

    try:
        with pytest.raises(Exception, match="1062|Duplicate entry"):
            command.downgrade(migrated, "0008")
    finally:
        _restore_after_failed_downgrade(migrated, bruno_reg)


def test_failed_downgrade_can_be_rerun_after_fixing_the_data(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        _, bruno_reg = _two_accounts_with_same_supplementary(cur)

    with pytest.raises(Exception, match="1062|Duplicate entry"):
        command.downgrade(migrated, "0008")
    with _migrator() as conn, conn.cursor() as cur:
        # A falha veio antes de qualquer DDL: nenhum UNIQUE criado pela metade (era o 1061)
        cur.execute("SHOW INDEX FROM users WHERE Key_name = 'uq_users_oab_uf_oab_number'")
        assert cur.fetchall() == ()
        cur.execute("DELETE FROM oab_registrations WHERE id = %s", (bruno_reg,))

    # Corrigido o dado, o downgrade completa sem DDL manual; o upgrade devolve o head à fixture
    command.downgrade(migrated, "0008")
    command.upgrade(migrated, "head")
