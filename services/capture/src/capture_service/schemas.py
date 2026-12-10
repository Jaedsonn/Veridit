"""Contratos HTTP da captura (pelo gateway, com sessão)"""

import uuid
from datetime import datetime
from typing import Annotated, Final

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

from capture_service.domain import Capture, CaptureDevice, CaptureStatus, CaptureType

DEFAULT_VIDEO_SECONDS: Final = 30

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
    # Só no vídeo; sem valor, 30 s
    duration_seconds: Annotated[int, Field(ge=10, le=60)] | None = None

    @field_validator("url")
    @classmethod
    def _http_only(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme not in ("http", "https") or len(str(value)) > 2048:
            raise ValueError("Use um endereço http ou https de até 2048 caracteres.")
        return value

    @model_validator(mode="after")
    def _duration_only_for_video(self) -> "CaptureCreate":
        if self.type is CaptureType.VIDEO:
            if self.duration_seconds is None:
                self.duration_seconds = DEFAULT_VIDEO_SECONDS
        elif self.duration_seconds is not None:
            raise ValueError("duration_seconds só vale para type=video")
        return self


class CaptureOut(BaseModel):
    id: uuid.UUID
    type: CaptureType
    device: CaptureDevice
    duration_seconds: int | None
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
    # Quem pediu: com o tenant, a lista mostra as capturas de todos os membros (#109)
    created_by_user_id: int

    @classmethod
    def of(cls, capture: Capture) -> "CaptureOut":
        return cls(
            id=capture.id,
            type=capture.type,
            device=capture.device,
            duration_seconds=capture.duration_seconds,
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
            created_by_user_id=capture.created_by_user_id,
        )


class CapturePageOut(BaseModel):
    items: list[CaptureOut]
    next_cursor: str | None


class PricesOut(BaseModel):
    """Créditos por tipo, para a tela de nova captura mostrar o custo (#32)"""

    screenshot: int
    video: int
