"""Migration 0012 contra MySQL real (#105): backfill dos NULL, NOT NULL e downgrade"""

import hashlib
import os
import uuid

import pymysql
import pytest
from alembic import command
from alembic.config import Config

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
NOT_NULL_VIOLATED = 1048


def _connect() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user="auth_svc",
        password=AUTH_PASSWORD,
        database="veriditi",
        autocommit=True,
    )


def _user(cur: pymysql.cursors.Cursor, email: str) -> int:
    cur.execute(
        "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac) "
        "VALUES (%s, 'N', 'x', 'common', %s, %s)",
        (email, b"\x01" + os.urandom(39), hashlib.sha256(email.encode()).hexdigest()),
    )
    return int(cur.lastrowid)


def _personal_tenant(cur: pymysql.cursors.Cursor, user_id: int) -> None:
    cur.execute("INSERT INTO tenants (id, kind) VALUES (%s, 'person')", (user_id,))
    cur.execute(
        "INSERT INTO person_tenants (tenant_id, user_id) VALUES (%s, %s)", (user_id, user_id)
    )


def _token(cur: pymysql.cursors.Cursor, user_id: int, tenant_id: int | None) -> None:
    cur.execute(
        "INSERT INTO refresh_tokens (user_id, tenant_id, token_hash, family_id, expires_at) "
        "VALUES (%s, %s, %s, %s, NOW(6) + INTERVAL 1 DAY)",
        (user_id, tenant_id, os.urandom(32).hex(), str(uuid.uuid4())),
    )


def _nullable() -> str:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT IS_NULLABLE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = 'veriditi' "
            "AND TABLE_NAME = 'refresh_tokens' AND COLUMN_NAME = 'tenant_id'"
        )
        return str(cur.fetchone()[0])  # type: ignore[index]


def _tokens() -> list[tuple[int, int | None]]:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT user_id, tenant_id FROM refresh_tokens ORDER BY id")
        return list(cur.fetchall())


def test_upgrade_fills_the_nulls_and_downgrade_keeps_the_rows(migrated: Config) -> None:
    command.downgrade(migrated, "0011")
    assert _nullable() == "YES"
    with _connect() as conn, conn.cursor() as cur:
        with_tenant = _user(cur, "ana@example.com")
        _personal_tenant(cur, with_tenant)
        # Cadastro na janela do deploy da 0010: sem tenant pessoal
        without_tenant = _user(cur, "bruno@example.com")
        untouched = _user(cur, "carla@example.com")
        cur.execute("INSERT INTO tenants (kind) VALUES ('legal_entity')")
        org = int(cur.lastrowid)
        _token(cur, with_tenant, None)
        _token(cur, with_tenant, org)
        _token(cur, without_tenant, None)
        _token(cur, without_tenant, None)

    command.upgrade(migrated, "head")

    expected = [
        (with_tenant, with_tenant),
        (with_tenant, org),
        (without_tenant, without_tenant),
        (without_tenant, without_tenant),
    ]
    assert _nullable() == "NO"
    assert _tokens() == expected
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT tenant_id, user_id FROM person_tenants ORDER BY tenant_id")
        # Só ganha tenant quem tinha token sem ele
        assert cur.fetchall() == ((with_tenant, with_tenant), (without_tenant, without_tenant))
        assert untouched not in (with_tenant, without_tenant)
        with pytest.raises(pymysql.MySQLError) as null:
            _token(cur, with_tenant, None)
        assert null.value.args[0] == NOT_NULL_VIOLATED

    command.downgrade(migrated, "0011")
    assert _nullable() == "YES"
    assert _tokens() == expected

    command.upgrade(migrated, "head")
    assert _nullable() == "NO"
    command.check(migrated)
