"""Contratos HTTP do storage (só a captura chama, pela rede interna)"""

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    IPvAnyAddress,
    StringConstraints,
    model_validator,
)

from storage_service.domain import CaptureMetadata, Evidence, EvidenceKind, StoredFile


class CaptureMetadataIn(BaseModel):
    """Parte `metadata` do multipart: JSON com o que a captura sabe da coleta"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    capture_id: uuid.UUID
    user_id: int = Field(gt=0, le=2**63 - 1)
    url: HttpUrl
    started_at: AwareDatetime
    finished_at: AwareDatetime
    user_agent: Annotated[str, StringConstraints(min_length=1, max_length=512)]
    egress_ip: IPvAnyAddress

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.finished_at < self.started_at:
            raise ValueError("finished_at antes de started_at")
        if len(str(self.url)) > 2048:
            raise ValueError("url acima de 2048 caracteres")
        return self

    def to_domain(self) -> CaptureMetadata:
        return CaptureMetadata(
            capture_id=self.capture_id,
            user_id=self.user_id,
            url=str(self.url),
            started_at=self.started_at,
            finished_at=self.finished_at,
            user_agent=self.user_agent,
            egress_ip=str(self.egress_ip),
        )


class StoredFileOut(BaseModel):
    kind: EvidenceKind
    sha256: str
    size_bytes: int
    content_type: str
    version_id: str

    @classmethod
    def of(cls, file: StoredFile) -> "StoredFileOut":
        return cls(
            kind=file.kind,
            sha256=file.sha256,
            size_bytes=file.size_bytes,
            content_type=file.content_type,
            version_id=file.version_id,
        )


class EvidenceOut(BaseModel):
    evidence_id: uuid.UUID
    capture_id: uuid.UUID
    # Hash da prova (SHA-256 do manifest canônico)
    manifest_sha256: str
    retention_until: datetime
    files: list[StoredFileOut]
    created_at: datetime

    @classmethod
    def of(cls, evidence: Evidence) -> "EvidenceOut":
        return cls(
            evidence_id=evidence.id,
            capture_id=evidence.capture_id,
            manifest_sha256=evidence.manifest_sha256,
            retention_until=evidence.retention_until,
            files=[StoredFileOut.of(f) for f in evidence.files],
            created_at=evidence.created_at,
        )
