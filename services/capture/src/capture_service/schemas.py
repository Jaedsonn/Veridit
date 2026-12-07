"""Contratos HTTP da captura (pelo gateway, com sessão)"""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, HttpUrl, StringConstraints, field_validator

from capture_service.domain import Capture, CaptureDevice, CaptureStatus, CaptureType

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
IdempotencyKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,80}$")]


class CaptureCreate(BaseModel):
    """REQ08 / Apêndice A: título do registro e endereço do site"""

    model_config = ConfigDict(extra="forbid")

    type: CaptureType
    title: Title
    url: HttpUrl
    notes: Notes | None = None
    device: CaptureDevice = CaptureDevice.DESKTOP

    @field_validator("url")
    @classmethod
    def _http_only(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme not in ("http", "https") or len(str(value)) > 2048:
            raise ValueError("Use um endereço http ou https de até 2048 caracteres.")
        return value


class CaptureOut(BaseModel):
    id: uuid.UUID
    type: CaptureType
    device: CaptureDevice
    title: str
    url: str
    notes: str | None
    status: CaptureStatus
    credits_charged: int
    evidence_id: uuid.UUID | None
    manifest_sha256: str | None
    error_code: str | None
    attempts: int
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def of(cls, capture: Capture) -> "CaptureOut":
        return cls(
            id=capture.id,
            type=capture.type,
            device=capture.device,
            title=capture.title,
            url=capture.url,
            notes=capture.notes,
            status=capture.status,
            credits_charged=capture.credits_charged,
            evidence_id=capture.evidence_id,
            manifest_sha256=capture.manifest_sha256,
            error_code=capture.error_code,
            attempts=capture.attempts,
            requested_at=capture.requested_at,
            started_at=capture.started_at,
            finished_at=capture.finished_at,
        )


class CapturePageOut(BaseModel):
    items: list[CaptureOut]
    next_cursor: str | None


class PricesOut(BaseModel):
    """Créditos por tipo, para a tela de nova captura mostrar o custo (#32)"""

    screenshot: int
    video: int
