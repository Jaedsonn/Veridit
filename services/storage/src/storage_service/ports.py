"""Portas do armazenamento: os casos de uso só conhecem estas interfaces (DIP)"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from storage_service.domain import Evidence

Clock = Callable[[], datetime]


def system_clock() -> datetime:
    return datetime.now(UTC)


class Hasher(Protocol):
    def update(self, data: bytes | memoryview, /) -> None: ...

    def hexdigest(self) -> str: ...


HasherFactory = Callable[[], Hasher]


@dataclass(frozen=True, slots=True)
class StoredObject:
    version_id: str
    # Data até quando o Object Lock impede apagar ou sobrescrever a versão
    retain_until: datetime


class MultipartUpload(Protocol):
    """Envio em partes: nada fica visível no bucket antes do complete"""

    async def upload_part(self, data: bytes) -> None: ...

    async def complete(self) -> StoredObject: ...

    async def abort(self) -> None:
        """Descarta as partes; com o Object Lock é o único jeito de não gravar"""
        ...


class ObjectStore(Protocol):
    async def start_upload(self, key: str, content_type: str) -> MultipartUpload: ...

    async def put(self, key: str, data: bytes, content_type: str) -> StoredObject: ...


class DuplicateEvidenceError(Exception):
    """A captura já tem prova (UNIQUE de capture_id)"""


class EvidenceRepository(Protocol):
    async def exists_for_capture(self, capture_id: uuid.UUID) -> bool: ...

    async def save(self, evidence: Evidence) -> None:
        """Grava a prova e os arquivos numa transação; DuplicateEvidenceError se repetir"""
        ...
