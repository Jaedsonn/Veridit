"""Contratos HTTP do storage (só a captura chama, pela rede interna)"""

import json
import uuid
from datetime import datetime
from typing import Annotated, Final, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    IPvAnyAddress,
    JsonValue,
    StringConstraints,
    model_validator,
)

from storage_service.domain import CaptureMetadata, Evidence, EvidenceKind, StoredFile

MAX_DETAILS_BYTES: Final = 64 * 1024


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
    # Do navegador (#30): URL final, status, título, TLS, requisições; vai inteiro ao manifest
    details: dict[str, JsonValue] | None = None
    # Título do registro (REQ08), que a captura (#29) recebe da pessoa
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.finished_at < self.started_at:
            raise ValueError("finished_at antes de started_at")
        if len(str(self.url)) > 2048:
            raise ValueError("url acima de 2048 caracteres")
        if self.details is not None and len(json.dumps(self.details)) > MAX_DETAILS_BYTES:
            raise ValueError("details acima de 64 KiB")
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
            title=self.title,
            details=self.details or {},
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


class EvidenceSummaryOut(BaseModel):
    """Item de "Minhas provas" (REQ12): o status é sempre concluída; em andamento é a captura"""

    evidence_id: uuid.UUID
    capture_id: uuid.UUID
    title: str | None
    url: str
    started_at: datetime
    finished_at: datetime
    kinds: list[EvidenceKind]
    manifest_sha256: str
    created_at: datetime

    @classmethod
    def of(cls, evidence: Evidence) -> "EvidenceSummaryOut":
        return cls(
            evidence_id=evidence.id,
            capture_id=evidence.capture_id,
            title=evidence.title,
            url=evidence.url,
            started_at=evidence.started_at,
            finished_at=evidence.finished_at,
            kinds=[f.kind for f in evidence.files if f.kind is not EvidenceKind.MANIFEST],
            manifest_sha256=evidence.manifest_sha256,
            created_at=evidence.created_at,
        )


class EvidencePageOut(BaseModel):
    items: list[EvidenceSummaryOut]
    next_cursor: str | None


class EvidenceDetailOut(EvidenceSummaryOut):
    """Detalhe (REQ13): contagens por tipo e a pessoa responsável, com os hashes e a retenção"""

    retention_until: datetime
    images: int
    videos: int
    owner_email: str
    files: list[StoredFileOut]

    @classmethod
    def detail(cls, evidence: Evidence, owner_email: str) -> "EvidenceDetailOut":
        summary = EvidenceSummaryOut.of(evidence)
        return cls(
            **summary.model_dump(),
            retention_until=evidence.retention_until,
            images=sum(f.kind is EvidenceKind.SCREENSHOT for f in evidence.files),
            videos=sum(f.kind is EvidenceKind.VIDEO for f in evidence.files),
            owner_email=owner_email,
            files=[StoredFileOut.of(f) for f in evidence.files],
        )


class TimelineEventOut(BaseModel):
    occurred_at: datetime
    service: str
    action: str
    outcome: str


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A web normaliza, mas quem cola o hash de outra ferramenta pode mandar maiúsculas
    sha256: Annotated[
        str,
        StringConstraints(strip_whitespace=True, pattern=r"^[0-9a-fA-F]{64}$"),
        AfterValidator(str.lower),
    ]


class VerifyOut(BaseModel):
    """Sem dono, sem conteúdo e sem o id da prova: só se o hash foi registrado e quando"""

    found: bool
    registered_at: datetime | None = None
    kind: EvidenceKind | None = None
