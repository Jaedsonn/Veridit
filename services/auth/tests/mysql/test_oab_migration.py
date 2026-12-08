"""Migration 0008 contra MySQL real: inscrições da OAB, histórico da situação e GRANTs

Roda em head: as regras que a 0009 mudou estão anotadas aqui e testadas na própria 0009.
"""

import hashlib
import os

import pymysql
import pytest
from alembic import command
from alembic.config import Config

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
TABLE_ACCESS_DENIED = 1142
DUPLICATE_ENTRY = 1062
CHECK_VIOLATED = 3819


def _connect() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST, port=PORT, user="auth_svc", password=AUTH_PASSWORD, database="veriditi",
        autocommit=True,
    )  # fmt: skip


def _user(cur: pymysql.cursors.Cursor, email: str, user_type: str = "lawyer") -> int:
    digest = hashlib.sha256(email.encode()).hexdigest()
    # número derivado do e-mail: o UNIQUE de users.oab_* continua valendo
    oab = (str(int(digest[:6], 16) % 99999 + 1), "SP", "principal")
    number, uf, kind = oab if user_type == "lawyer" else (None, None, None)
    cur.execute(
        "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac, oab_number, "
        "oab_uf, oab_kind) VALUES (%s, 'N', 'x', %s, %s, %s, %s, %s, %s)",
        (email, user_type, b"\x01" + os.urandom(39), digest, number, uf, kind),
    )
    return int(cur.lastrowid)


def _registration(
    cur: pymysql.cursors.Cursor,
    user_id: int,
    uf: str,
    number: str,
    kind: str = "principal",
    **extra: str,
) -> int:
    columns = ["user_id", "oab_uf", "oab_number", "oab_kind", *extra]
    cur.execute(
        f"INSERT INTO oab_registrations ({', '.join(columns)}) "  # noqa: S608
        f"VALUES ({', '.join(['%s'] * len(columns))})",
        (user_id, uf, number, kind, *extra.values()),
    )
    return int(cur.lastrowid)


def test_backfill_copies_oab_from_users(migrated: Config) -> None:
    command.downgrade(migrated, "0007")
    with _connect() as conn, conn.cursor() as cur:
        lawyer = _user(cur, "adv@example.com")
        _user(cur, "pessoa@example.com", user_type="common")

    command.upgrade(migrated, "head")

    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT user_id, oab_kind, situation, status, inscribed_at, ended_at "
            "FROM oab_registrations"
        )
        assert cur.fetchall() == ((lawyer, "principal", "active", "pending", None, None),)
        cur.execute("SELECT situation, valid_to, source FROM oab_situation_periods")
        assert cur.fetchall() == (("active", None, "manual"),)
        # contract fica para depois: users ainda tem a OAB
        cur.execute("SELECT COUNT(*) FROM users WHERE oab_number IS NOT NULL")
        assert cur.fetchone() == (1,)


def test_registration_constraints(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        ana = _user(cur, "ana@example.com")
        bruno = _user(cur, "bruno@example.com")
        _registration(cur, ana, "SP", "100", "principal")

        # mesma inscrição (UF, número, categoria) em outra conta: desde a 0009 é reivindicação
        # pendente (D-U6); a chave só vale para a verificada (test_oab_claims_migration.py)
        _registration(cur, bruno, "SP", "100", "principal")

        # segunda principal ativa do mesmo advogado, em outra UF
        with pytest.raises(pymysql.err.IntegrityError) as exc:
            _registration(cur, ana, "MG", "200", "principal")
        assert exc.value.args[0] == DUPLICATE_ENTRY

        # segunda inscrição ativa na mesma seccional
        with pytest.raises(pymysql.err.IntegrityError) as exc:
            _registration(cur, ana, "SP", "300", "suplementar")
        assert exc.value.args[0] == DUPLICATE_ENTRY

        # outra seccional, outra categoria: vale
        _registration(cur, ana, "RJ", "300", "suplementar")

        # situação e ended_at coerentes
        with pytest.raises(pymysql.err.OperationalError) as exc:
            _registration(cur, bruno, "BA", "1", "suplementar", situation="inactive")
        assert exc.value.args[0] == CHECK_VIOLATED

        # verificada exige as duas datas
        with pytest.raises(pymysql.err.OperationalError) as exc:
            _registration(cur, bruno, "BA", "2", "suplementar", status="verified")
        assert exc.value.args[0] == CHECK_VIOLATED


def test_rejected_and_inactive_registrations_free_the_slot(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        ana = _user(cur, "ana@example.com")
        old = _registration(cur, ana, "SP", "100", "estagiario")
        cur.execute(
            "UPDATE oab_registrations SET situation = 'inactive', ended_at = NOW(6) WHERE id = %s",
            (old,),
        )
        # estagiário encerrado na UF: o advogado da mesma UF entra
        _registration(cur, ana, "SP", "5000", "principal")


def test_period_history_answers_was_active_on_date(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        reg = _registration(cur, _user(cur, "ana@example.com"), "SP", "100")
        rows = (
            ("active", "2020-01-01", "2026-03-01"),
            ("suspended", "2026-03-01", "2026-06-01"),
            ("active", "2026-06-01", None),
        )
        for situation, start, end in rows:
            cur.execute(
                "INSERT INTO oab_situation_periods "
                "(oab_registration_id, situation, valid_from, valid_to, source) "
                "VALUES (%s, %s, %s, %s, 'cna')",
                (reg, situation, start, end),
            )

        def active_on(moment: str) -> int:
            cur.execute(
                "SELECT COUNT(*) FROM oab_situation_periods WHERE oab_registration_id = %s "
                "AND situation = 'active' AND valid_from <= %s "
                "AND (valid_to IS NULL OR valid_to > %s)",
                (reg, moment, moment),
            )
            return int(cur.fetchone()[0])  # type: ignore[index]

        assert active_on("2025-05-01") == 1
        assert active_on("2026-04-15") == 0  # suspensa
        assert active_on("2026-12-01") == 1


def test_period_constraints(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        reg = _registration(cur, _user(cur, "ana@example.com"), "SP", "100")
        sql = (
            "INSERT INTO oab_situation_periods "
            "(oab_registration_id, situation, valid_from, valid_to, source) "
            "VALUES (%s, 'suspended', %s, %s, 'cna')"
        )
        cur.execute(sql, (reg, "2026-01-01", None))
        with pytest.raises(pymysql.err.IntegrityError) as exc:  # segundo período aberto
            cur.execute(sql, (reg, "2026-02-01", None))
        assert exc.value.args[0] == DUPLICATE_ENTRY
        with pytest.raises(pymysql.err.OperationalError) as exc:  # fim antes do início
            cur.execute(sql, (reg, "2026-02-01", "2026-01-01"))
        assert exc.value.args[0] == CHECK_VIOLATED


@pytest.mark.parametrize("table", ["oab_registrations", "oab_situation_periods"])
def test_runtime_user_has_no_delete(migrated: Config, table: str) -> None:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {table}")  # noqa: S608
        with pytest.raises(pymysql.err.OperationalError) as exc:
            cur.execute(f"DELETE FROM {table}")  # noqa: S608
        assert exc.value.args[0] == TABLE_ACCESS_DENIED


def test_downgrade_drops_tables_and_revokes(migrated: Config) -> None:
    command.downgrade(migrated, "0007")
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SHOW TABLES LIKE 'oab_%'")
        assert cur.fetchall() == ()
    command.upgrade(migrated, "head")
