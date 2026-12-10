"""Domínio da captura: tipos, estados e erros"""

import enum
import uuid
from dataclasses import dataclass
from datetime import datetime


class CaptureType(enum.StrEnum):
    SCREENSHOT = "screenshot"
    VIDEO = "video"


class CaptureDevice(enum.StrEnum):
    """Viewport da captura: desktop 1366×768 ou emulação de celular"""

    DESKTOP = "desktop"
    MOBILE = "mobile"


class CaptureStatus(enum.StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    STORING = "storing"
    COMPLETED = "completed"
    FAILED = "failed"

    @property
    def final(self) -> bool:
        return self in (CaptureStatus.COMPLETED, CaptureStatus.FAILED)


@dataclass(frozen=True, slots=True)
class Capture:
    id: uuid.UUID
    # Dono da captura e da prova: a conta pessoal ou a organização (#109)
    tenant_id: int
    # Quem pediu (autor); a prova continua do tenant se a pessoa sair
    created_by_user_id: int
    type: CaptureType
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
    device: CaptureDevice = CaptureDevice.DESKTOP
    # Só no vídeo (#31): quanto tempo a navegação é gravada
    duration_seconds: int | None = None


class CaptureError(Exception):
    code: str = "capture_error"
    message: str = "Não foi possível registrar a captura."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message


class BlockedUrlError(CaptureError):
    """Endereço fora da internet pública (SSRF): loopback, rede privada, metadados de nuvem"""

    code = "blocked_url"
    message = "Este endereço não pode ser capturado. Use um site público (http ou https)."


class InsufficientCreditsError(CaptureError):
    code = "insufficient_credits"
    message = "Saldo de créditos insuficiente para esta captura."


class CaptureNotFoundError(CaptureError):
    code = "capture_not_found"
    message = "Captura não encontrada."


class IdempotencyKeyReusedError(CaptureError):
    code = "idempotency_key_reused"
    message = "Esta chave de idempotência já foi usada em outra captura."


class DependencyUnavailableError(CaptureError):
    """Pagamento ou fila fora do ar: nada foi cobrado (ou foi estornado)"""

    code = "capture_unavailable"
    message = "Não foi possível registrar a captura agora. Tente novamente em instantes."


class CaptureRejectedError(CaptureError):
    """Repetir não adianta (ex.: a página pede login): falha sem nova tentativa"""

    code = "capture_rejected"

    def __init__(self, error_code: str, message: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
