"""encadeamento de hash em audit_events e a cabeça da cadeia (#34, §5.5)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07
"""

import json
import uuid
from collections.abc import Sequence
from datetime import UTC
from typing import Any

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

from monitoring_service.chain import GENESIS, canonical_event, chain_hash
from veriditi_common.migrations import grant_table_privileges, revoke_table_privileges

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A cabeça muda a cada evento; audit_events continua só com SELECT e INSERT
HEAD_PRIVILEGES = ["SELECT", "UPDATE"]


def _hash() -> mysql.CHAR:
    return mysql.CHAR(64, charset="ascii", collation="ascii_bin")


def _metadata(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    return json.loads(raw) if isinstance(raw, str | bytes) else dict(raw)


def _backfill(bind: sa.engine.Connection) -> tuple[int, str]:
    """Encadeia os eventos que já existiam, na ordem do id"""
    rows = bind.execute(
        sa.text(
            "SELECT id, event_id, occurred_at, received_at, service, action, outcome, actor_id,"
            " actor_ip, request_id, resource_type, resource_id, metadata"
            " FROM audit_events ORDER BY id"
        )
    ).mappings()
    prev, last_id = GENESIS, 0
    for row in rows.all():
        digest = chain_hash(
            prev,
            canonical_event(
                event_id=uuid.UUID(row["event_id"]),
                occurred_at=row["occurred_at"].replace(tzinfo=UTC),
                received_at=row["received_at"].replace(tzinfo=UTC),
                service=row["service"],
                action=row["action"],
                outcome=row["outcome"],
                actor_id=row["actor_id"],
                actor_ip=row["actor_ip"],
                request_id=uuid.UUID(row["request_id"]) if row["request_id"] else None,
                resource_type=row["resource_type"],
                resource_id=row["resource_id"],
                metadata=_metadata(row["metadata"]),
            ),
        )
        bind.execute(
            sa.text("UPDATE audit_events SET prev_hash = :p, hash = :h WHERE id = :id"),
            {"p": prev, "h": digest, "id": row["id"]},
        )
        prev, last_id = digest, row["id"]
    return last_id, prev


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("prev_hash", _hash(), nullable=True))
    op.add_column("audit_events", sa.Column("hash", _hash(), nullable=True))
    bind = op.get_bind()
    last_id, last_hash = _backfill(bind)
    op.alter_column("audit_events", "prev_hash", existing_type=_hash(), nullable=False)
    op.alter_column("audit_events", "hash", existing_type=_hash(), nullable=False)
    op.create_unique_constraint(op.f("uq_audit_events_hash"), "audit_events", ["hash"])
    op.create_index(op.f("ix_audit_events_actor_id_id"), "audit_events", ["actor_id", "id"])
    op.create_index(
        op.f("ix_audit_events_resource_type_resource_id"),
        "audit_events",
        ["resource_type", "resource_id"],
    )

    op.create_table(
        "audit_chain_head",
        sa.Column("id", mysql.SMALLINT(), autoincrement=False, nullable=False),
        sa.Column("last_event_id", mysql.BIGINT(), nullable=False),
        sa.Column("last_hash", _hash(), nullable=False),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_chain_head")),
        sa.CheckConstraint("id = 1", name=op.f("ck_audit_chain_head_single_row")),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
    )
    bind.execute(
        sa.text("INSERT INTO audit_chain_head (id, last_event_id, last_hash) VALUES (1, :i, :h)"),
        {"i": last_id, "h": last_hash},
    )
    grant_table_privileges(
        bind,
        table="audit_chain_head",
        privileges=HEAD_PRIVILEGES,
        user=context.config.attributes["runtime_db_user"],
    )


def downgrade() -> None:
    revoke_table_privileges(
        op.get_bind(),
        table="audit_chain_head",
        privileges=HEAD_PRIVILEGES,
        user=context.config.attributes["runtime_db_user"],
    )
    op.drop_table("audit_chain_head")
    op.drop_index(op.f("ix_audit_events_resource_type_resource_id"), table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_actor_id_id"), table_name="audit_events")
    op.drop_constraint(op.f("uq_audit_events_hash"), "audit_events", type_="unique")
    op.drop_column("audit_events", "hash")
    op.drop_column("audit_events", "prev_hash")
