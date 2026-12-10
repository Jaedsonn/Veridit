"""Migration 0011 contra MySQL real (#104): ENUM, downgrade e os privilégios que o lock usa"""

import hashlib
import os
import uuid

import pymysql
import pytest
from alembic import command
from alembic.config import Config

from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
TABLE_ACCESS_DENIED = 1142
OLD_ENUM = "enum('rotated','logout','reuse_detected','password_reset')"
NEW_ENUM = "enum('rotated','logout','reuse_detected','password_reset','membership_removed')"


def _connect() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST,
        port=PORT,
        user="auth_svc",
        password=AUTH_PASSWORD,
        database="veriditi",
        autocommit=True,
    )


def _column_type() -> str:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COLUMN_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = 'veriditi' "
            "AND TABLE_NAME = 'refresh_tokens' AND COLUMN_NAME = 'revoke_reason'"
        )
        return str(cur.fetchone()[0])  # type: ignore[index]


def _grants() -> set[str]:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SHOW GRANTS")
        # A outbox (0013) some neste downgrade: o que se compara são os grants das demais tabelas
        return {str(row[0]) for row in cur.fetchall() if "auth_outbox" not in str(row[0])}


def _seed(cur: pymysql.cursors.Cursor) -> tuple[int, int]:
    """Um usuário, uma organização com CNPJ alfanumérico e uma sessão no tenant dela"""
    cur.execute(
        "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac) "
        "VALUES ('ana@example.com', 'N', 'x', 'common', %s, %s)",
        (b"\x01" + os.urandom(39), hashlib.sha256(b"ana").hexdigest()),
    )
    user_id = int(cur.lastrowid)
    cur.execute("INSERT INTO tenants (kind) VALUES ('legal_entity')")
    org = int(cur.lastrowid)
    cur.execute(
        "INSERT INTO organizations (tenant_id, cnpj, legal_name, created_by_user_id) "
        "VALUES (%s, '12ABC34501DE35', 'Escritório', %s)",
        (org, user_id),
    )
    cur.execute(
        "INSERT INTO organization_memberships (organization_id, user_id, role) "
        "VALUES (%s, %s, 'admin')",
        (org, user_id),
    )
    cur.execute(
        "INSERT INTO refresh_tokens (user_id, tenant_id, token_hash, family_id, expires_at) "
        "VALUES (%s, %s, %s, %s, NOW(6) + INTERVAL 1 DAY)",
        (user_id, org, os.urandom(32).hex(), str(uuid.uuid4())),
    )
    return user_id, org


def test_runtime_user_can_lock_and_revoke_but_not_delete_organizations(migrated: Config) -> None:
    assert _column_type() == NEW_ENUM
    with _connect() as conn, conn.cursor() as cur:
        _, org = _seed(cur)
        assert org >= ORG_TENANT_ID_FLOOR

        # FOR UPDATE pede SELECT + UPDATE ou DELETE: os GRANTs da 0010 bastam
        conn.begin()
        cur.execute("SELECT tenant_id FROM organizations WHERE tenant_id = %s FOR UPDATE", (org,))
        assert cur.fetchall() == ((org,),)
        cur.execute(
            "SELECT user_id FROM organization_memberships WHERE organization_id = %s FOR UPDATE",
            (org,),
        )
        assert len(cur.fetchall()) == 1
        conn.rollback()

        cur.execute(
            "UPDATE refresh_tokens SET revoked_at = NOW(6), revoke_reason = 'membership_removed' "
            "WHERE tenant_id = %s",
            (org,),
        )
        assert cur.rowcount == 1
        with pytest.raises(pymysql.MySQLError) as denied:
            cur.execute("DELETE FROM organizations WHERE tenant_id = %s", (org,))
        assert denied.value.args[0] == TABLE_ACCESS_DENIED


def test_downgrade_maps_the_reason_to_logout_and_keeps_the_grants(migrated: Config) -> None:
    grants = _grants()
    with _connect() as conn, conn.cursor() as cur:
        _seed(cur)
        cur.execute(
            "UPDATE refresh_tokens SET revoked_at = NOW(6), revoke_reason = 'membership_removed'"
        )

    command.downgrade(migrated, "0010")

    assert _column_type() == OLD_ENUM
    assert _grants() == grants
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT revoke_reason FROM refresh_tokens")
        assert cur.fetchall() == (("logout",),)

    command.upgrade(migrated, "head")
    assert _column_type() == NEW_ENUM
