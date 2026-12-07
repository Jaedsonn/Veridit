"""Domínio do armazenamento: tipos de arquivo de uma prova, prova gravada e erros"""

import enum
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final


class EvidenceKind(enum.StrEnum):
    SCREENSHOT = "screenshot"
    VIDEO = "video"
    HTML = "html"
    # Gerado aqui; a captura nunca envia
    MANIFEST = "manifest"


# Tipos aceitos por arquivo e a extensão da chave no bucket
CONTENT_TYPES: Final[dict[EvidenceKind, dict[str, str]]] = {
    EvidenceKind.SCREENSHOT: {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"},
    EvidenceKind.VIDEO: {"video/webm": "webm", "video/mp4": "mp4"},
    EvidenceKind.HTML: {"text/html": "html"},
}
UPLOADABLE: Final = frozenset(CONTENT_TYPES)
MANIFEST_CONTENT_TYPE: Final = "application/json"


def object_key(user_id: int, capture_id: uuid.UUID, kind: EvidenceKind, ext: str) -> str:
    """{user_id}/{capture_id}/{kind}.{ext} (docs/banco-de-dados.md §8)"""
    return f"{user_id}/{capture_id}/{kind.value}.{ext}"


@dataclass(frozen=True, slots=True)
class CaptureMetadata:
    """O que a captura informa sobre a coleta; vai inteiro para o manifest"""

    capture_id: uuid.UUID
    user_id: int
    url: str
    started_at: datetime
    finished_at: datetime
    user_agent: str
    egress_ip: str
    # Título do registro (REQ08); opcional para quem chama sem ele
    title: str | None = None
    # Metadados do navegador (#30), copiados para o manifest
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class StoredFile:
    kind: EvidenceKind
    object_key: str
    version_id: str
    sha256: str
    size_bytes: int
    content_type: str


@dataclass(frozen=True, slots=True)
class Evidence:
    id: uuid.UUID
    capture_id: uuid.UUID
    user_id: int
    manifest_sha256: str
    retention_until: datetime
    files: tuple[StoredFile, ...]
    created_at: datetime
    # Da captura, repetidos do manifest para listar sem abrir o bucket (REQ12, REQ13)
    url: str
    started_at: datetime
    finished_at: datetime
    title: str | None = None

    def file(self, kind: EvidenceKind) -> StoredFile | None:
        return next((f for f in self.files if f.kind is kind), None)


@dataclass(frozen=True, slots=True)
class EvidencePage:
    items: list[Evidence]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class HashMatch:
    """Resposta da verificação pública: nunca o dono nem o conteúdo"""

    registered_at: datetime
    kind: EvidenceKind


class StorageError(Exception):
    code: str = "storage_error"
    message: str = "Não foi possível guardar a prova."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message


class InvalidEvidenceError(StorageError):
    code = "invalid_evidence"
    message = "Envio de prova inválido."


class UnsupportedMediaTypeError(StorageError):
    code = "unsupported_media_type"
    message = "Envie as provas como multipart/form-data."


class HashMismatchError(StorageError):
    code = "hash_mismatch"
    message = "O SHA-256 calculado não confere com o informado pelo emissor."


class FileTooLargeError(StorageError):
    code = "file_too_large"
    message = "Arquivo da prova acima do tamanho máximo."


class EvidenceAlreadyStoredError(StorageError):
    code = "evidence_exists"
    message = "Esta captura já tem uma prova guardada."


class ObjectStoreUnavailableError(StorageError):
    code = "object_store_unavailable"
    message = "Object Storage indisponível. Tente novamente em instantes."


class EvidenceNotFoundError(StorageError):
    """Inexistente ou de outra pessoa: as duas respostas são iguais (anti-IDOR)"""

    code = "evidence_not_found"
    message = "Prova não encontrada."


class FileNotInEvidenceError(StorageError):
    code = "file_not_found"
    message = "Esta prova não tem o arquivo pedido."


class IntegrityViolationError(StorageError):
    """O hash do objeto lido não confere com o gravado: nada é entregue"""

    code = "integrity_violation"
    message = "O arquivo não passou na verificação de integridade e não foi entregue."
