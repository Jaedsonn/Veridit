"""Migration 0009 e revisão do operador contra MySQL real (#64, D-U6, ADR-030)

- reivindicações pendentes de duas contas entram, inclusive em paralelo;
- a segunda `verified` do mesmo número dá 1062, e a mesma pessoa não reivindica duas vezes;
- revisões concorrentes da mesma inscrição deixam um só período aberto (`FOR UPDATE`);
- downgrade e upgrade, e o downgrade que falha quando duas contas têm o mesmo número.
"""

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
from auth_service.models import OabPeriodSituation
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
DUPLICATE_ENTRY = 1062
EVIDENCE = OperatorEvidence("maria", EvidenceKind.CNA_PUBLIC_LOOKUP, "consulta CNA")


def _connect(user: str = "auth_svc", password: str = AUTH_PASSWORD) -> pymysql.Connection:
    return pymysql.connect(
        host=HOST, port=PORT, user=user, password=password, database="veriditi", autocommit=True
    )


def _lawyer(cur: pymysql.cursors.Cursor, email: str, number: str = "100") -> int:
    # Sem o UNIQUE de users desde a 0009: duas contas podem informar o mesmo número
    cur.execute(
        "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac, oab_number, "
        "oab_uf, oab_kind) VALUES (%s, 'N', 'x', 'lawyer', %s, %s, %s, 'SP', 'principal')",
        (email, b"\x01" + os.urandom(39), hashlib.sha256(email.encode()).hexdigest(), number),
    )
    return int(cur.lastrowid)


def _claim(cur: pymysql.cursors.Cursor, user_id: int, number: str = "100", **extra: str) -> int:
    columns = ["user_id", "oab_uf", "oab_number", "oab_kind", *extra]
    cur.execute(
        f"INSERT INTO oab_registrations ({', '.join(columns)}) "  # noqa: S608
        f"VALUES ({', '.join(['%s'] * len(columns))})",
        (user_id, "SP", number, "principal", *extra.values()),
    )
    registration_id = int(cur.lastrowid)
    cur.execute(
        "INSERT INTO oab_situation_periods (oab_registration_id, situation, valid_from, source) "
        "VALUES (%s, 'active', NOW(6) - INTERVAL 1 DAY, 'manual')",
        (registration_id,),
    )
    return registration_id


def _verify(cur: pymysql.cursors.Cursor, registration_id: int) -> None:
    cur.execute(
        "UPDATE oab_registrations SET status = 'verified', verified_at = NOW(6), "
        "inscribed_at = '2019-03-01' WHERE id = %s",
        (registration_id,),
    )


def _auth_database() -> Database:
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


def test_ddl_has_claim_keys_and_transferred(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SHOW CREATE TABLE oab_registrations")
        registrations = cur.fetchone()[1]  # type: ignore[index]
        cur.execute("SHOW CREATE TABLE oab_situation_periods")
        periods = cur.fetchone()[1]  # type: ignore[index]
        cur.execute("SHOW CREATE TABLE users")
        users = cur.fetchone()[1]  # type: ignore[index]

    assert (
        "UNIQUE KEY `uq_oab_registrations_oab_uf_verified_number_oab_kind` "
        "(`oab_uf`,`verified_number`,`oab_kind`)"
    ) in registrations
    assert (
        "UNIQUE KEY `uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind` "
        "(`claim_user_id`,`oab_uf`,`oab_number`,`oab_kind`)"
    ) in registrations
    assert "uq_oab_registrations_oab_uf_oab_number_oab_kind" not in registrations
    assert "'cancelled','transferred') NOT NULL" in periods
    assert "uq_users_oab_uf_oab_number" not in users
    # O contract é outro commit (D-U7): as colunas e o CHECK de users continuam
    assert "`oab_number` varchar(6)" in users and "ck_users_oab_matches_type" in users


def test_pending_claims_of_two_accounts_and_one_verified(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        ana, bruno = _lawyer(cur, "ana@example.com"), _lawyer(cur, "bruno@example.com")
        ana_claim = _claim(cur, ana)
        bruno_claim = _claim(cur, bruno)

        # a mesma pessoa não reivindica duas vezes a mesma inscrição
        with pytest.raises(pymysql.err.IntegrityError) as again:
            _claim(cur, ana)
        assert again.value.args[0] == DUPLICATE_ENTRY

        _verify(cur, ana_claim)
        with pytest.raises(pymysql.err.IntegrityError) as second:
            _verify(cur, bruno_claim)
        assert second.value.args[0] == DUPLICATE_ENTRY
        assert "uq_oab_registrations_oab_uf_verified_number_oab_kind" in second.value.args[1]

        # rejeitada libera a reivindicação da mesma pessoa
        reject = "UPDATE oab_registrations SET status = 'rejected' WHERE id = %s"
        cur.execute(reject, (bruno_claim,))
        _claim(cur, bruno)


def test_concurrent_claims_from_two_accounts_both_enter(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        users = [_lawyer(cur, f"u{i}@example.com") for i in range(6)]

    def claim(user_id: int) -> None:
        with _connect() as conn, conn.cursor() as cur:
            _claim(cur, user_id, "555")

    async def race() -> None:
        await asyncio.gather(*(asyncio.to_thread(claim, user_id) for user_id in users))

    asyncio.run(race())
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM oab_registrations WHERE oab_number = '555'")
        assert cur.fetchone() == (6,)


def test_concurrent_reviews_leave_one_open_period(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        registration_id = _claim(cur, _lawyer(cur, "ana@example.com"))

    async def review(situation: OabPeriodSituation) -> None:
        db = _auth_database()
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
                        situation=situation,
                    )
                )
        finally:
            await db.dispose()

    async def race() -> None:
        situations = [OabPeriodSituation.SUSPENDED, OabPeriodSituation.LICENSED] * 3
        await asyncio.gather(*(review(s) for s in situations))

    asyncio.run(race())
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM oab_situation_periods "
            "WHERE oab_registration_id = %s AND valid_to IS NULL",
            (registration_id,),
        )
        assert cur.fetchone() == (1,)
        # Períodos fechados não se sobrepõem: cada fim é o início do seguinte
        cur.execute(
            "SELECT valid_from, valid_to FROM oab_situation_periods "
            "WHERE oab_registration_id = %s ORDER BY valid_from, id",
            (registration_id,),
        )
        rows = cur.fetchall()
    for (_, end), (start, _) in zip(rows, rows[1:], strict=False):
        assert end == start


def test_repository_maps_second_verification_to_domain_error(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        first = _claim(cur, _lawyer(cur, "ana@example.com"))
        second = _claim(cur, _lawyer(cur, "bruno@example.com"))
        _verify(cur, first)

    async def verify() -> type[Exception] | None:
        db = _auth_database()
        try:
            async with db.session_factory() as session:
                await ReviewOabRegistration(
                    SqlAlchemyOabRegistrationRepository(session),
                    InMemoryAuditLogger(),
                    SystemClock(),
                ).execute(
                    ReviewOabRegistrationCommand(
                        registration_id=second,
                        decision=ReviewDecision.VERIFIED,
                        evidence=EVIDENCE,
                        inscribed_at=date(2019, 3, 1),
                    )
                )
            return None
        except OabVerifiedElsewhereError as exc:
            return type(exc)
        finally:
            await db.dispose()

    assert asyncio.run(verify()) is OabVerifiedElsewhereError


def test_downgrade_restores_old_keys_and_maps_transferred(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        registration_id = _claim(cur, _lawyer(cur, "ana@example.com"))
        cur.execute(
            "UPDATE oab_situation_periods SET valid_to = NOW(6) WHERE oab_registration_id = %s",
            (registration_id,),
        )
        cur.execute(
            "INSERT INTO oab_situation_periods "
            "(oab_registration_id, situation, valid_from, source) "
            "VALUES (%s, 'transferred', NOW(6) + INTERVAL 1 SECOND, 'cna')",
            (registration_id,),
        )

    command.downgrade(migrated, "0008")

    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT situation FROM oab_situation_periods ORDER BY id")
        assert cur.fetchall() == (("active",), ("cancelled",))
        cur.execute("SHOW CREATE TABLE users")
        assert "uq_users_oab_uf_oab_number" in cur.fetchone()[1]  # type: ignore[index]
    command.upgrade(migrated, "head")


def test_downgrade_refuses_before_any_ddl_when_two_accounts_share_a_number(
    migrated: Config,
) -> None:
    with _connect() as conn, conn.cursor() as cur:
        ana = _lawyer(cur, "ana@example.com")
        bruno = _lawyer(cur, "bruno@example.com")
        transferred = _claim(cur, ana, "777")
        cur.execute(
            "UPDATE oab_situation_periods SET situation = 'transferred' "
            "WHERE oab_registration_id = %s",
            (transferred,),
        )

    with pytest.raises(RuntimeError, match="nada foi alterado") as refused:
        command.downgrade(migrated, "0008")
    assert f"users.id {ana},{bruno} com a OAB SP/100" in str(refused.value)

    # Nada mudou: nem índice criado, nem `transferred` convertido, e a versão segue 0009
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SHOW CREATE TABLE users")
        assert "uq_users_oab_uf_oab_number" not in cur.fetchone()[1]  # type: ignore[index]
        cur.execute(
            "SELECT situation FROM oab_situation_periods WHERE oab_registration_id = %s",
            (transferred,),
        )
        assert cur.fetchone() == ("transferred",)
    with _connect("migrator", MIGRATOR_PASSWORD) as conn, conn.cursor() as cur:
        cur.execute("SELECT version_num FROM alembic_version_auth")
        assert cur.fetchone() == ("0009",)

    # Corrigido o dado como migrator (o auth_svc não tem DELETE), o downgrade roda do zero
    with _connect("migrator", MIGRATOR_PASSWORD) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM users WHERE id = %s", (bruno,))
    command.downgrade(migrated, "0008")
    command.upgrade(migrated, "head")
