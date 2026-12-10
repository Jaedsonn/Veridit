"""Modelos ORM do `capture` (docs/banco-de-dados.md §5.12 e o delta por tenant da §5.15)"""

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from capture_service.domain import CaptureDevice, CaptureStatus, CaptureType
from veriditi_common.db import make_metadata
from veriditi_common.db_types import (
    HashHex,
    UTCDateTime,
    UtcNow,
    UUIDStr,
    ascii_string,
    str_enum,
    utcnow,
)
from veriditi_common.outbox import outbox_table

IDEMPOTENCY_UNIQUE: Final = "uq_captures_tenant_id_idempotency_key"


class Base(DeclarativeBase):
    metadata = make_metadata()


class CaptureRecord(Base):
    """Registro da captura (REQ08); a prova fica no storage, aqui só o evidence_id lógico.

    Particionada por HASH(tenant_id) (#101, migration 0004): a PK e a UNIQUE começam pelo tenant
    """

    __tablename__ = "captures"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name=IDEMPOTENCY_UNIQUE),
        # Capturas do tenant ativo, mais recentes primeiro (REQ12)
        Index(None, "tenant_id", "requested_at", "id"),
        # id é UUID: o UNIQUE só de id seria 1503; o worker busca por id sem o tenant
        Index(None, "id"),
        CheckConstraint("credits_charged > 0", name="credits_positive"),
        CheckConstraint(
            "(type = 'video' AND duration_seconds BETWEEN 10 AND 60)"
            " OR (type <> 'video' AND duration_seconds IS NULL)",
            name="duration_matches_type",
        ),
        CheckConstraint(
            "status <> 'completed' OR evidence_id IS NOT NULL", name="completed_has_evidence"
        ),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=False)
    id: Mapped[uuid.UUID] = mapped_column(UUIDStr(), primary_key=True)
    # Quem pediu: referência lógica a users.id (auth)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger())
    type: Mapped[CaptureType] = mapped_column(str_enum(CaptureType, "type"))
    # Viewport da captura (#30): desktop 1366×768 ou celular emulado
    device: Mapped[CaptureDevice] = mapped_column(
        str_enum(CaptureDevice, "device"), server_default=CaptureDevice.DESKTOP.value
    )
    # Só no vídeo (#31), de 10 a 60 s
    duration_seconds: Mapped[int | None] = mapped_column(
        SmallInteger().with_variant(mysql.TINYINT(), "mysql")
    )
    title: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(2048))
    notes: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[CaptureStatus] = mapped_column(
        str_enum(CaptureStatus, "status"), server_default=CaptureStatus.QUEUED.value
    )
    credits_charged: Mapped[int] = mapped_column(Integer())
    # Referência lógica a evidences.id (storage)
    evidence_id: Mapped[uuid.UUID | None] = mapped_column(UUIDStr())
    manifest_sha256: Mapped[str | None] = mapped_column(HashHex())
    error_code: Mapped[str | None] = mapped_column(ascii_string(40))
    attempts: Mapped[int] = mapped_column(
        SmallInteger().with_variant(mysql.TINYINT(), "mysql"), server_default="0"
    )
    idempotency_key: Mapped[str] = mapped_column(ascii_string(80))
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime())
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow()
    )


# Outbox de eventos de auditoria e e-mails (ADR-031): o relay do serviço publica no Redis Streams
OUTBOX = outbox_table(Base.metadata, "capture")
