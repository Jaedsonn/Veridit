"""Migration 0010 contra MySQL real (#103, §5.14): backfill, FKs compostas, CHECKs e GRANTs"""

import hashlib
import importlib.util
import os
import types
import uuid
from pathlib import Path

import pymysql
import pytest
from alembic import command
from alembic.config import Config

from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR

pytestmark = pytest.mark.mysql

VERSIONS = Path(__file__).parents[2] / "migrations" / "versions"

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
MIGRATOR_PASSWORD = os.environ.get("DB_MIGRATOR_PASSWORD", "m")
TABLE_ACCESS_DENIED = 1142
DUPLICATE_ENTRY = 1062
CHECK_VIOLATED = 3819
NO_REFERENCED_ROW = 1452
ROW_IS_REFERENCED = 1451


def _connect(user: str = "auth_svc", password: str = AUTH_PASSWORD) -> pymysql.Connection:
    return pymysql.connect(
        host=HOST, port=PORT, user=user, password=password, database="veriditi", autocommit=True
    )


def _user(cur: pymysql.cursors.Cursor, email: str) -> int:
    cur.execute(
        "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac) "
        "VALUES (%s, 'N', 'x', 'common', %s, %s)",
        (email, b"\x01" + os.urandom(39), hashlib.sha256(email.encode()).hexdigest()),
    )
    return int(cur.lastrowid)


def _refresh_token(cur: pymysql.cursors.Cursor, user_id: int) -> None:
    cur.execute(
        "INSERT INTO refresh_tokens (user_id, token_hash, family_id, expires_at) "
        "VALUES (%s, %s, %s, NOW(6) + INTERVAL 1 DAY)",
        (user_id, os.urandom(32).hex(), str(uuid.uuid4())),
    )


def _errno(exc: pytest.ExceptionInfo[pymysql.MySQLError]) -> int:
    return int(exc.value.args[0])


def _tenant(cur: pymysql.cursors.Cursor, kind: str) -> int:
    cur.execute("INSERT INTO tenants (kind) VALUES (%s)", (kind,))
    return int(cur.lastrowid)


def _organization(cur: pymysql.cursors.Cursor, creator: int, cnpj: str = "12ABC34501DE35") -> int:
    tenant_id = _tenant(cur, "legal_entity")
    cur.execute(
        "INSERT INTO organizations (tenant_id, cnpj, legal_name, created_by_user_id) "
        "VALUES (%s, %s, 'Escritório', %s)",
        (tenant_id, cnpj, creator),
    )
    return tenant_id


def test_backfill_gives_each_user_a_personal_tenant_with_the_same_id(migrated: Config) -> None:
    command.downgrade(migrated, "0009")
    with _connect() as conn, conn.cursor() as cur:
        # Buracos reais (N1 do QA): o 1062 do e-mail repetido consome o AUTO_INCREMENT
        users = []
        for i in range(4):
            users.append(_user(cur, f"u{i}@example.com"))
            with pytest.raises(pymysql.MySQLError) as hole:
                _user(cur, f"u{i}@example.com")
            assert _errno(hole) == DUPLICATE_ENTRY
        assert users[1] - users[0] == 2
        for user_id in users:
            _refresh_token(cur, user_id)
        _refresh_token(cur, users[0])

    command.upgrade(migrated, "head")

    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, kind FROM tenants ORDER BY id")
        assert cur.fetchall() == tuple((u, "person") for u in users)
        cur.execute("SELECT tenant_id, user_id, kind FROM person_tenants ORDER BY tenant_id")
        assert cur.fetchall() == tuple((u, u, "person") for u in users)
        cur.execute("SELECT COUNT(*) FROM refresh_tokens WHERE tenant_id IS NULL")
        assert cur.fetchone() == (0,)
        cur.execute("SELECT COUNT(*) FROM refresh_tokens WHERE tenant_id <> user_id")
        assert cur.fetchone() == (0,)
        cur.execute("SELECT COUNT(*) FROM organization_memberships")
        assert cur.fetchone() == (0,)
        # Organizações começam no piso, fora da faixa dos usuários (r2)
        assert _tenant(cur, "legal_entity") >= ORG_TENANT_ID_FLOOR


def test_ddl_matches_section_5_11(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        ddl = {}
        for table in ("organizations", "person_tenants", "refresh_tokens"):
            cur.execute(f"SHOW CREATE TABLE {table}")
            ddl[table] = cur.fetchone()[1]  # type: ignore[index]

    # O MySQL 8.4 aceita REGEXP_LIKE em CHECK (§5.14)
    assert "CONSTRAINT `ck_organizations_cnpj_format` CHECK" in ddl["organizations"]
    assert "regexp_like" in ddl["organizations"]
    assert (
        "FOREIGN KEY (`tenant_id`, `kind`) REFERENCES `tenants` (`id`, `kind`)"
        in ddl["person_tenants"]
    )
    assert (
        "KEY `ix_refresh_tokens_tenant_id_user_id` (`tenant_id`,`user_id`)" in ddl["refresh_tokens"]
    )
    # O índice composto serve à FK: o InnoDB não criou um índice automático só para ela
    assert "KEY `fk_refresh_tokens_tenant_id_tenants`" not in ddl["refresh_tokens"]


def _personal(cur: pymysql.cursors.Cursor, user_id: int) -> int:
    cur.execute("INSERT INTO tenants (id, kind) VALUES (%s, 'person')", (user_id,))
    cur.execute(
        "INSERT INTO person_tenants (tenant_id, user_id) VALUES (%s, %s)", (user_id, user_id)
    )
    return user_id


def test_subtypes_are_tied_to_the_tenant_kind(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        user_id = _user(cur, "ana@example.com")
        legal = _tenant(cur, "legal_entity")

        with pytest.raises(pymysql.MySQLError) as wrong_kind:
            cur.execute(
                "INSERT INTO person_tenants (tenant_id, kind, user_id) "
                "VALUES (%s, 'legal_entity', %s)",
                (legal, user_id),
            )
        assert _errno(wrong_kind) == CHECK_VIOLATED

        # Tenant `person` na faixa das organizações: o CHECK de faixa passa, a FK composta não
        with pytest.raises(pymysql.MySQLError) as other_kind:
            cur.execute(
                "INSERT INTO organizations (tenant_id, cnpj, legal_name, created_by_user_id) "
                "VALUES (%s, '11222333000181', 'X', %s)",
                (_tenant(cur, "person"), user_id),
            )
        assert _errno(other_kind) == NO_REFERENCED_ROW

        person = _personal(cur, user_id)
        with pytest.raises(pymysql.MySQLError) as change_kind:
            cur.execute("UPDATE tenants SET kind = 'legal_entity' WHERE id = %s", (person,))
        assert _errno(change_kind) in (ROW_IS_REFERENCED, NO_REFERENCED_ROW)

        with pytest.raises(pymysql.MySQLError) as second_person:
            cur.execute(
                "INSERT INTO person_tenants (tenant_id, user_id) VALUES (%s, %s)",
                (user_id, user_id),
            )
        assert _errno(second_person) == DUPLICATE_ENTRY


def test_id_range_checks_coexist_with_the_foreign_keys(migrated: Config) -> None:
    """r2: CHECK em coluna de FK RESTRICT é aceito pelo MySQL 8.4 (recusaria com CASCADE)"""
    with _connect() as conn, conn.cursor() as cur:
        ana = _user(cur, "ana@example.com")
        bruno = _user(cur, "bruno@example.com")
        _personal(cur, ana)
        cur.execute("INSERT INTO tenants (id, kind) VALUES (%s, 'person')", (bruno,))

        # tenant pessoal com id de outro usuário
        with pytest.raises(pymysql.MySQLError) as other_user:
            cur.execute(
                "INSERT INTO person_tenants (tenant_id, user_id) VALUES (%s, %s)", (bruno, ana)
            )
        assert _errno(other_user) == CHECK_VIOLATED
        with pytest.raises(pymysql.MySQLError) as moved:
            cur.execute("UPDATE person_tenants SET user_id = %s WHERE user_id = %s", (bruno, ana))
        assert _errno(moved) == CHECK_VIOLATED

        # organização abaixo do piso (id explícito na faixa dos usuários)
        cur.execute("INSERT INTO tenants (id, kind) VALUES (%s, 'legal_entity')", (bruno + 100,))
        with pytest.raises(pymysql.MySQLError) as low:
            cur.execute(
                "INSERT INTO organizations (tenant_id, cnpj, legal_name, created_by_user_id) "
                "VALUES (%s, '11222333000181', 'X', %s)",
                (bruno + 100, ana),
            )
        assert _errno(low) == CHECK_VIOLATED

        # INSERT explícito baixo não mexe no contador: o próximo automático segue no piso
        assert _organization(cur, ana) >= ORG_TENANT_ID_FLOOR


def test_backfill_can_be_rerun(migrated: Config) -> None:
    command.downgrade(migrated, "0009")
    with _connect() as conn, conn.cursor() as cur:
        users = [_user(cur, f"u{i}@example.com") for i in range(3)]
        _refresh_token(cur, users[0])
    command.upgrade(migrated, "head")

    with _connect("migrator", MIGRATOR_PASSWORD) as conn, conn.cursor() as cur:
        # Um usuário criado pelo código antigo na janela do deploy (sem tenant)
        late = _user(cur, "late@example.com")
        for _ in range(2):
            for statement in _migration().BACKFILL:
                cur.execute(statement)
        cur.execute("SELECT tenant_id, user_id FROM person_tenants ORDER BY user_id")
        assert cur.fetchall() == tuple((u, u) for u in [*users, late])
        cur.execute("SELECT COUNT(*) FROM refresh_tokens WHERE tenant_id IS NULL")
        assert cur.fetchone() == (0,)


def _migration() -> types.ModuleType:
    path = next(VERSIONS.glob("*_0010_create_tenants_and_memberships.py"))
    spec = importlib.util.spec_from_file_location("auth_0010", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("cnpj", ["abc", "12abc34501de35", "12ABC34501DEAB", "1234567890123"])
def test_cnpj_format_check(migrated: Config, cnpj: str) -> None:
    with _connect() as conn, conn.cursor() as cur:
        user_id = _user(cur, "ana@example.com")
        _organization(cur, user_id, "11222333000181")  # numérico continua válido
        with pytest.raises(pymysql.MySQLError) as bad:
            _organization(cur, user_id, cnpj)
        assert _errno(bad) == CHECK_VIOLATED


def test_second_membership_violates_the_primary_key(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        user_id = _user(cur, "ana@example.com")
        org = _organization(cur, user_id)
        insert = (
            "INSERT INTO organization_memberships (organization_id, user_id, role) "
            "VALUES (%s, %s, %s)"
        )
        cur.execute(insert, (org, user_id, "admin"))
        with pytest.raises(pymysql.MySQLError) as again:
            cur.execute(insert, (org, user_id, "member"))
        assert _errno(again) == DUPLICATE_ENTRY
        with pytest.raises(pymysql.MySQLError) as viewer:
            cur.execute(insert, (org, _user(cur, "bruno@example.com"), "viewer"))
        assert _errno(viewer) == 1265  # ENUM só com admin e member (D-U1)


def test_runtime_user_deletes_memberships_but_not_tenants(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        user_id = _user(cur, "ana@example.com")
        org = _organization(cur, user_id)
        cur.execute(
            "INSERT INTO organization_memberships (organization_id, user_id, role) "
            "VALUES (%s, %s, 'admin')",
            (org, user_id),
        )
        cur.execute("DELETE FROM organization_memberships WHERE organization_id = %s", (org,))
        assert cur.rowcount == 1
        for table in ("organizations", "person_tenants", "tenants"):
            with pytest.raises(pymysql.MySQLError) as denied:
                cur.execute(f"DELETE FROM {table}")  # noqa: S608
            assert _errno(denied) == TABLE_ACCESS_DENIED


def test_downgrade_revokes_and_drops(migrated: Config) -> None:
    command.downgrade(migrated, "0009")
    with _connect("migrator", MIGRATOR_PASSWORD) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'veriditi' "
            "AND table_name IN ('tenants', 'person_tenants', 'organizations', "
            "'organization_memberships')"
        )
        assert cur.fetchall() == ()
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = 'veriditi' "
            "AND table_name = 'refresh_tokens' AND column_name = 'tenant_id'"
        )
        assert cur.fetchone() == (0,)
    # O REVOKE veio antes do DROP: o MySQL não revoga privilégio de tabela apagada
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SHOW GRANTS FOR CURRENT_USER")
        grants = " ".join(row[0] for row in cur.fetchall())
    for table in ("tenants", "person_tenants", "organizations", "organization_memberships"):
        assert f"`{table}`" not in grants
    command.upgrade(migrated, "head")
