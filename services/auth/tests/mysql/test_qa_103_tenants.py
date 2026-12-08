"""QA da #103 contra MySQL real: backfill com buracos no AUTO_INCREMENT de users e o que isso
faz com a regra `tenant_id = user_id` que o §12 promete ao payment (#107)"""

import asyncio
import hashlib
import os
from datetime import UTC, datetime

import pymysql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL

from auth_service.adapters.repositories import SqlAlchemyOrganizationRepository
from veriditi_common.db import Database
from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR

pytestmark = pytest.mark.mysql

HOST = os.environ.get("CONTRACT_DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("CONTRACT_DB_PORT", "3317"))
AUTH_PASSWORD = os.environ.get("AUTH_DB_PASSWORD", "a")
DUPLICATE_ENTRY = 1062


def _connect() -> pymysql.Connection:
    return pymysql.connect(
        host=HOST, port=PORT, user="auth_svc", password=AUTH_PASSWORD, database="veriditi",
        autocommit=True,
    )  # fmt: skip


def _user(cur: pymysql.cursors.Cursor, email: str) -> int:
    cur.execute(
        "INSERT INTO users (email, name, password_hash, user_type, cpf_enc, cpf_hmac) "
        "VALUES (%s, 'N', 'x', 'common', %s, %s)",
        (email, b"\x01" + os.urandom(39), hashlib.sha256(email.encode()).hexdigest()),
    )
    return int(cur.lastrowid)


def _burn_user_ids(cur: pymysql.cursors.Cursor, email: str, times: int) -> None:
    """Cadastro repetido com o mesmo e-mail: o 1062 consome o AUTO_INCREMENT (buraco real)"""
    for _ in range(times):
        with pytest.raises(pymysql.err.IntegrityError) as exc:
            _user(cur, email)
        assert exc.value.args[0] == DUPLICATE_ENTRY


def _database() -> Database:
    url = URL.create(
        "mysql+aiomysql", username="auth_svc", password=AUTH_PASSWORD, host=HOST, port=PORT,
        database="veriditi", query={"charset": "utf8mb4"},
    )  # fmt: skip
    return Database(url.render_as_string(hide_password=False))


async def _personal_tenant_via_app(user_id: int) -> int:
    db = _database()
    try:
        async with db.session_factory() as session:
            repo = SqlAlchemyOrganizationRepository(session)
            tenant_id = await repo.create_personal_tenant(
                user_id=user_id, now=datetime.now(UTC), commit=True
            )
            return tenant_id
    finally:
        await db.dispose()


def test_backfill_copies_ids_across_real_auto_increment_holes(migrated: Config) -> None:
    command.downgrade(migrated, "0009")
    with _connect() as conn, conn.cursor() as cur:
        first = _user(cur, "a@example.com")
        _burn_user_ids(cur, "a@example.com", 3)
        second = _user(cur, "b@example.com")
    assert second - first == 4  # buraco de 3 ids

    command.upgrade(migrated, "head")

    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT tenant_id, user_id FROM person_tenants ORDER BY user_id")
        assert cur.fetchall() == ((first, first), (second, second))


def test_personal_tenant_id_equals_user_id_after_0010_even_with_holes(migrated: Config) -> None:
    """Invertido de propósito na r2: o teste original do QA provava o D1 (o tenant pessoal de um
    usuário novo podia ter o id de outro usuário). Mesmos passos, com buracos antes e depois da
    0010: o tenant pessoal tem sempre `id = users.id`, e nenhum tenant abaixo do piso fica sem o
    usuário de mesmo id"""
    command.downgrade(migrated, "0009")
    with _connect() as conn, conn.cursor() as cur:
        ana = _user(cur, "ana@example.com")
        _burn_user_ids(cur, "ana@example.com", 2)
    command.upgrade(migrated, "head")

    with _connect() as conn, conn.cursor() as cur:
        bruno = _user(cur, "bruno@example.com")
        _burn_user_ids(cur, "bruno@example.com", 2)
        carla = _user(cur, "carla@example.com")
    users_after = [bruno, carla]
    with _connect() as conn, conn.cursor() as cur:
        users_after += [_user(cur, f"u{i}@example.com") for i in range(3)]
    tenants_after = [asyncio.run(_personal_tenant_via_app(u)) for u in users_after]

    assert tenants_after == users_after
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT tenant_id, user_id FROM person_tenants ORDER BY user_id")
        assert cur.fetchall() == tuple((u, u) for u in [ana, *users_after])
        cur.execute(
            "SELECT COUNT(*) FROM tenants t LEFT JOIN users u ON u.id = t.id "
            "WHERE t.id < %s AND u.id IS NULL",
            (ORG_TENANT_ID_FLOOR,),
        )
        assert cur.fetchone() == (0,)


async def _ensure_concurrently(user_id: int) -> list[tuple[int, bool]]:
    """Dois logins do mesmo usuário sem tenant: as duas sessões reparam ao mesmo tempo"""
    db = _database()
    try:
        async with db.session_factory() as s1, db.session_factory() as s2:
            r1 = SqlAlchemyOrganizationRepository(s1)
            r2 = SqlAlchemyOrganizationRepository(s2)
            now = datetime.now(UTC)
            # s1 insere e segura a transação; o INSERT de s2 espera o lock da chave e dá 1062
            first = await r1.ensure_personal_tenant(user_id=user_id, now=now)
            second_task = asyncio.create_task(r2.ensure_personal_tenant(user_id=user_id, now=now))
            await asyncio.sleep(0.3)
            await s1.commit()
            second = await second_task
            await s2.commit()
            return [first, second]
    finally:
        await db.dispose()


def test_concurrent_repair_creates_one_personal_tenant(migrated: Config) -> None:
    with _connect() as conn, conn.cursor() as cur:
        user_id = _user(cur, "janela@example.com")  # cadastro do código antigo: sem tenant
    results = asyncio.run(_ensure_concurrently(user_id))
    assert sorted(results, key=lambda r: r[1]) == [(user_id, False), (user_id, True)]
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM person_tenants WHERE user_id = %s", (user_id,))
        assert cur.fetchone() == (1,)
        cur.execute("SELECT COUNT(*) FROM tenants WHERE id = %s", (user_id,))
        assert cur.fetchone() == (1,)


def test_org_tenant_counter_starts_at_floor_and_ignores_personal_inserts(
    migrated: Config,
) -> None:
    with _connect() as conn, conn.cursor() as cur:
        user_id = _user(cur, "p@example.com")
    asyncio.run(_personal_tenant_via_app(user_id))
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO tenants (kind, created_at, updated_at) "
                    "VALUES ('legal_entity', UTC_TIMESTAMP(6), UTC_TIMESTAMP(6))")  # fmt: skip
        assert cur.lastrowid >= ORG_TENANT_ID_FLOOR
        with pytest.raises(pymysql.err.OperationalError) as exc:  # 3819
            cur.execute("UPDATE person_tenants SET tenant_id = %s WHERE user_id = %s",
                        (cur.lastrowid, user_id))  # fmt: skip
        assert exc.value.args[0] in (3819, 1452)
