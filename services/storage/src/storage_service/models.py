"""Modelos ORM do `storage` (docs/banco-de-dados.md §5.10)"""

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from storage_service.domain import EvidenceKind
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

EVIDENCE_CAPTURE_UNIQUE: Final = "uq_evidences_capture_id"


class Base(DeclarativeBase):
    """MetaData próprio do storage com a naming_convention do contrato"""

    metadata = make_metadata()


class EvidenceRecord(Base):
    """Uma prova por captura; nunca muda (o storage_svc só tem SELECT e INSERT)"""

    __tablename__ = "evidences"
    __table_args__ = (
        UniqueConstraint("capture_id", name=EVIDENCE_CAPTURE_UNIQUE),
        # "Minhas provas": WHERE user_id = :u ORDER BY created_at DESC, id DESC (REQ12)
        Index(None, "user_id", "created_at", "id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDStr(), primary_key=True)
    # Referências lógicas: captures é do capture e users é do auth
    capture_id: Mapped[uuid.UUID] = mapped_column(UUIDStr())
    user_id: Mapped[int] = mapped_column(BigInteger())
    # Hash da prova: SHA-256 do manifest canônico
    manifest_sha256: Mapped[str] = mapped_column(HashHex())
    # Fim do Object Lock COMPLIANCE do arquivo que vence primeiro
    retention_until: Mapped[datetime] = mapped_column(UTCDateTime())
    # Da captura (também no manifest), para listar sem abrir o bucket (REQ12, REQ13)
    title: Mapped[str | None] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(String(2048))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow()
    )


class EvidenceFileRecord(Base):
    """Metadados de cada objeto no bucket evidences, inclusive o manifest"""

    __tablename__ = "evidence_files"
    __table_args__ = (
        UniqueConstraint("evidence_id", "kind"),
        # Verificação pública por hash de arquivo ou de prova (#28)
        Index(None, "sha256"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    evidence_id: Mapped[uuid.UUID] = mapped_column(
        UUIDStr(), ForeignKey("evidences.id", ondelete="RESTRICT")
    )
    kind: Mapped[EvidenceKind] = mapped_column(str_enum(EvidenceKind, "kind"))
    object_key: Mapped[str] = mapped_column(ascii_string(255), unique=True)
    version_id: Mapped[str] = mapped_column(ascii_string(128))
    sha256: Mapped[str] = mapped_column(HashHex())
    size_bytes: Mapped[int] = mapped_column(BigInteger())
    content_type: Mapped[str] = mapped_column(ascii_string(100))
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow()
    )
