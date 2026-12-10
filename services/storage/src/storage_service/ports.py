"""Portas do armazenamento: os casos de uso só conhecem estas interfaces (DIP)"""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from storage_service.domain import Evidence, EvidenceKind, EvidencePage, HashMatch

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

    def read(self, key: str, version_id: str) -> AsyncIterator[bytes]:
        """Conteúdo da versão gravada, em pedaços; a versão fixa o que o banco registrou"""
        ...


class DuplicateEvidenceError(Exception):
    """A captura já tem prova (UNIQUE de tenant_id + capture_id)"""


class EvidenceRepository(Protocol):
    """Toda consulta de prova leva o tenant (RNF09), sem default. A exceção é `find_by_sha256`,
    a verificação pública, que só lê `evidence_files` e nunca devolve o dono"""

    async def exists_for_capture(self, tenant_id: int, capture_id: uuid.UUID) -> bool: ...

    async def save(self, evidence: Evidence) -> None:
        """Grava a prova e os arquivos numa transação; DuplicateEvidenceError se repetir"""
        ...

    async def get(self, tenant_id: int, evidence_id: uuid.UUID) -> Evidence | None: ...

    async def list_for_tenant(
        self, tenant_id: int, *, cursor: str | None, kind: EvidenceKind | None, limit: int
    ) -> EvidencePage:
        """Mais recentes primeiro; o cursor é opaco (created_at e id da última da página)"""
        ...

    async def find_by_sha256(self, sha256: str) -> HashMatch | None:
        """Registro mais antigo com esse hash de arquivo ou de prova (manifest)"""
        ...


@dataclass(frozen=True, slots=True)
class TimelineEntry:
    occurred_at: datetime
    action: str
    outcome: str
    service: str


class Timeline(Protocol):
    """Eventos de auditoria de um recurso, lidos do monitoring (#34)"""

    async def events_for(self, resource_type: str, resource_id: str) -> list[TimelineEntry]: ...


@dataclass(frozen=True, slots=True)
class ReportAuthor:
    name: str
    cpf_masked: str


ReportProfile = Callable[[int, str], Awaitable[ReportAuthor]]
ReportRenderer = Callable[[Evidence, str, ReportAuthor | None, bytes | None], Awaitable[bytes]]
