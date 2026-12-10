"""GRANT/REVOKE do usuário de runtime, chamados pela migration que cria a tabela"""

import re
from collections.abc import Callable, Iterable

from sqlalchemy import text
from sqlalchemy.engine import Connection

# Ordem fixa deixa o SQL gerado estável entre execuções
_PRIVILEGE_ORDER = ("SELECT", "INSERT", "UPDATE", "DELETE")
ALLOWED_PRIVILEGES = frozenset(_PRIVILEGE_ORDER)  # DDL é exclusivo do `migrator`

# GRANT não aceita bind parameters em nomes: whitelist evita injeção
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_HOST = re.compile(r"^[A-Za-z0-9_.%-]{1,255}$")


def _check(kind: str, value: str, pattern: re.Pattern[str] = _IDENTIFIER) -> None:
    if not pattern.match(value):
        raise ValueError(f"{kind} inválido para GRANT/REVOKE: {value!r}")


def _privilege_list(privileges: Iterable[str]) -> str:
    requested = {p.upper() for p in privileges}
    if not requested:
        raise ValueError("Informe ao menos um privilégio")
    if invalid := requested - ALLOWED_PRIVILEGES:
        raise ValueError(
            f"Privilégios não permitidos: {sorted(invalid)}; use {sorted(ALLOWED_PRIVILEGES)}"
        )
    return ", ".join(p for p in _PRIVILEGE_ORDER if p in requested)


def _target(schema: str, table: str, user: str, host: str) -> tuple[str, str]:
    _check("schema", schema)
    _check("tabela", table)
    _check("usuário", user)
    _check("host", host, _HOST)
    return f"`{schema}`.`{table}`", f"'{user}'@'{host}'"


def grant_sql(
    privileges: Iterable[str], *, schema: str, table: str, user: str, host: str = "%"
) -> str:
    obj, account = _target(schema, table, user, host)
    return f"GRANT {_privilege_list(privileges)} ON {obj} TO {account}"


def revoke_sql(
    privileges: Iterable[str], *, schema: str, table: str, user: str, host: str = "%"
) -> str:
    """Idempotente: o downgrade pode rodar mesmo sem o GRANT ou o usuário existirem"""
    obj, account = _target(schema, table, user, host)
    return (
        f"REVOKE IF EXISTS {_privilege_list(privileges)} ON {obj} "
        f"FROM {account} IGNORE UNKNOWN USER"
    )


def _execute(
    build: Callable[..., str],
    bind: Connection,
    *,
    table: str,
    privileges: Iterable[str],
    user: str,
    schema: str | None,
    host: str,
) -> None:
    # No SQLite dos testes não existem usuários nem privilégios
    if bind.dialect.name != "mysql":
        return
    schema = schema or str(bind.execute(text("SELECT DATABASE()")).scalar_one())
    # text() escapa o '%' do host para o paramstyle pyformat do driver
    bind.execute(text(build(privileges, schema=schema, table=table, user=user, host=host)))


def grant_table_privileges(
    bind: Connection,
    *,
    table: str,
    privileges: Iterable[str],
    user: str,
    schema: str | None = None,
    host: str = "%",
) -> None:
    _execute(
        grant_sql, bind, table=table, privileges=privileges, user=user, schema=schema, host=host
    )


def revoke_table_privileges(
    bind: Connection,
    *,
    table: str,
    privileges: Iterable[str],
    user: str,
    schema: str | None = None,
    host: str = "%",
) -> None:
    """Chamar no downgrade antes do DROP: o MySQL não revoga GRANT de tabela removida"""
    _execute(
        revoke_sql, bind, table=table, privileges=privileges, user=user, schema=schema, host=host
    )


OUTBOX_PRIVILEGES = ["SELECT", "INSERT", "UPDATE", "DELETE"]


def create_outbox_table(bind: Connection, service: str, *, user: str) -> None:
    """DDL congelada da `<serviço>_outbox` (ADR-031) e o GRANT só nela.

    Escrita à mão, e não derivada de `veriditi_common.outbox.outbox_table`, para a migration não
    mudar junto com a lib; o `alembic check` pega a divergência entre as duas.
    """
    import sqlalchemy as sa
    from alembic import op
    from sqlalchemy.dialects import mysql

    table = f"{service}_outbox"
    _check("tabela", table)
    op.create_table(
        table,
        sa.Column("id", mysql.BIGINT(), autoincrement=True, nullable=False),
        sa.Column(
            "event_id", mysql.CHAR(36, charset="ascii", collation="ascii_bin"), nullable=False
        ),
        sa.Column(
            "stream", mysql.VARCHAR(40, charset="ascii", collation="ascii_bin"), nullable=False
        ),
        sa.Column("payload", mysql.JSON(), nullable=False),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.Column("published_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("attempts", mysql.INTEGER(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("event_id", name=op.f(f"uq_{table}_event_id")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    op.create_index(op.f(f"ix_{table}_published_at_id"), table, ["published_at", "id"])
    grant_table_privileges(bind, table=table, privileges=OUTBOX_PRIVILEGES, user=user)


def drop_outbox_table(bind: Connection, service: str, *, user: str) -> None:
    from alembic import op

    table = f"{service}_outbox"
    _check("tabela", table)
    revoke_table_privileges(bind, table=table, privileges=OUTBOX_PRIVILEGES, user=user)
    op.drop_table(table)
