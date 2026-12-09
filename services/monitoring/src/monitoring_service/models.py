import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import DDL, JSON, BigInteger, CheckConstraint, Index, SmallInteger, String, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from veriditi_common.audit import AuditOutcome
from veriditi_common.db import make_metadata
from veriditi_common.db_types import (
    BigIntPK,
    HashHex,
    UTCDateTime,
    UtcNow,
    UUIDStr,
    str_enum,
    utcnow,
)

EVENT_ID_UNIQUE: Final = "uq_audit_events_event_id"


class Base(DeclarativeBase):
    """MetaData próprio do monitoring com a naming_convention do contrato"""

    metadata = make_metadata()


class AuditEventRecord(Base):
    """Trilha append-only e encadeada por hash (docs/banco-de-dados.md §5.5, #34)"""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index(None, "actor_id", "occurred_at"),
        Index(None, "action", "occurred_at"),
        # Atividades do próprio usuário, mais recentes primeiro (RF20)
        Index(None, "actor_id", "id"),
        # Linha do tempo de um recurso, como a prova (#28)
        Index(None, "resource_type", "resource_id"),
        # Trilha do tenant por período e paginada por id, mais recentes primeiro (RF20, #110)
        Index(None, "tenant_id", "occurred_at"),
        Index(None, "tenant_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    event_id: Mapped[uuid.UUID] = mapped_column(UUIDStr(), unique=True)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime())
    received_at: Mapped[datetime] = mapped_column(UTCDateTime(), server_default=UtcNow())
    service: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(80))
    outcome: Mapped[AuditOutcome] = mapped_column(str_enum(AuditOutcome, "outcome"))
    # Em qual tenant a ação ocorreu (ref. lógica a tenants.id, sem FK: ADR-015); NULL = sem tenant
    tenant_id: Mapped[int | None] = mapped_column(BigInteger())
    actor_id: Mapped[int | None] = mapped_column(BigInteger())
    actor_ip: Mapped[str | None] = mapped_column(String(45))
    request_id: Mapped[uuid.UUID | None] = mapped_column(UUIDStr())
    resource_type: Mapped[str | None] = mapped_column(String(40))
    resource_id: Mapped[str | None] = mapped_column(String(64))
    # metadata é reservado no declarativo; none_as_null grava NULL de SQL, não o JSON null
    metadata_: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON(none_as_null=True))
    # hash = SHA-256(prev_hash || json canônico do evento); o 1º evento encadeia no GENESIS
    prev_hash: Mapped[str] = mapped_column(HashHex())
    hash: Mapped[str] = mapped_column(HashHex(), unique=True)


class AuditChainHead(Base):
    """Cabeça da cadeia, uma linha só: o SELECT ... FOR UPDATE nela serializa os INSERTs

    Também denuncia o corte do fim da trilha: apagar os últimos eventos não deixa um
    prev_hash quebrado, mas a cabeça continua apontando para o hash que sumiu.
    """

    __tablename__ = "audit_chain_head"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"),)

    id: Mapped[int] = mapped_column(SmallInteger(), primary_key=True, autoincrement=False)
    last_event_id: Mapped[int] = mapped_column(BigInteger())
    last_hash: Mapped[str] = mapped_column(HashHex())
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow()
    )


# A migration 0002 grava a linha da cabeça; o create_all dos testes faz o mesmo
event.listen(
    AuditChainHead.__table__,
    "after_create",
    DDL(
        "INSERT INTO audit_chain_head (id, last_event_id, last_hash) "
        "VALUES (1, 0, '0000000000000000000000000000000000000000000000000000000000000000')"
    ),
)
