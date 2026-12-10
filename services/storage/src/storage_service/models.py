"""Modelos ORM do `storage` (docs/banco-de-dados.md §5.10 e o delta por tenant da §5.15)"""

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import BigInteger, CheckConstraint, Index, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from storage_service.domain import CaptureSource, EvidenceKind
from veriditi_common.db import make_metadata
from veriditi_common.db_types import (
    BigIntPK,
    HashHex,
    UTCDateTime,
    UtcNow,
    UUIDStr,
    ascii_string,
    str_enum,
    utcnow,
)
from veriditi_common.outbox import outbox_table

EVIDENCE_CAPTURE_UNIQUE: Final = "uq_evidences_tenant_id_capture_id"


class Base(DeclarativeBase):
    """MetaData próprio do storage com a naming_convention do contrato"""

    metadata = make_metadata()


class EvidenceRecord(Base):
    """Uma prova por captura; nunca muda (o storage_svc só tem SELECT e INSERT).

    Particionada por HASH(tenant_id) (#101, migration 0003): PK e UNIQUE começam pelo tenant, e
    `evidence_files` a referencia sem FK (erro 1506)
    """

    __tablename__ = "evidences"
    __table_args__ = (
        UniqueConstraint("tenant_id", "capture_id", name=EVIDENCE_CAPTURE_UNIQUE),
        # Provas do tenant: WHERE tenant_id = :t ORDER BY created_at DESC, id DESC (REQ12)
        Index(None, "tenant_id", "created_at", "id"),
        # id é UUID: o UNIQUE só de id seria 1503; a verificação pública chega pelo id sem tenant
        Index(None, "id"),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=False)
    id: Mapped[uuid.UUID] = mapped_column(UUIDStr(), primary_key=True)
    # Referências lógicas: captures é do capture e users é do auth
    capture_id: Mapped[uuid.UUID] = mapped_column(UUIDStr())
    # Quem pediu a captura; a prova é do tenant
    created_by_user_id: Mapped[int] = mapped_column(BigInteger())
    # Hash da prova: SHA-256 do manifest canônico
    manifest_sha256: Mapped[str] = mapped_column(HashHex())
    # Fim do Object Lock COMPLIANCE do arquivo que vence primeiro
    retention_until: Mapped[datetime] = mapped_column(UTCDateTime())
    # Da captura (também no manifest), para listar sem abrir o bucket (REQ12, REQ13)
    title: Mapped[str | None] = mapped_column(String(200))
    capture_source: Mapped[CaptureSource] = mapped_column(
        str_enum(CaptureSource, "capture_source"), server_default=CaptureSource.AUTOMATIC.value
    )
    url: Mapped[str] = mapped_column(String(2048))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow()
    )


class EvidenceFileRecord(Base):
    """Metadados de cada objeto no bucket evidences, inclusive o manifest.

    Sem `tenant_id` e não particionada: herda o tenant da prova pelo `evidence_id`, referência
    lógica (a FK para a tabela particionada saiu na 0003)
    """

    __tablename__ = "evidence_files"
    __table_args__ = (
        UniqueConstraint("evidence_id", "kind"),
        Index(None, "evidence_id"),
        # Verificação pública por hash de arquivo ou de prova (#28)
        Index(None, "sha256"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    evidence_id: Mapped[uuid.UUID] = mapped_column(UUIDStr())
    kind: Mapped[EvidenceKind] = mapped_column(str_enum(EvidenceKind, "kind"))
    object_key: Mapped[str] = mapped_column(ascii_string(255), unique=True)
    version_id: Mapped[str] = mapped_column(ascii_string(128))
    sha256: Mapped[str] = mapped_column(HashHex())
    size_bytes: Mapped[int] = mapped_column(BigInteger())
    content_type: Mapped[str] = mapped_column(ascii_string(100))
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow()
    )


# Outbox de eventos de auditoria e e-mails (ADR-031): o relay do serviço publica no Redis Streams
OUTBOX = outbox_table(Base.metadata, "storage")
