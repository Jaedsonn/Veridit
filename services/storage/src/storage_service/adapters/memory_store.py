"""ObjectStore em memória para os testes, com a semântica que importa do MinIO

Cada gravação vira uma versão nova com retenção; objeto concluído não pode ser apagado.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from storage_service.domain import ObjectStoreUnavailableError
from storage_service.ports import Clock, StoredObject


@dataclass(slots=True)
class MemoryObject:
    data: bytes
    content_type: str
    version_id: str
    retain_until: datetime


@dataclass(slots=True)
class InMemoryUpload:
    store: "InMemoryObjectStore"
    key: str
    content_type: str
    parts: list[bytes] = field(default_factory=list)
    state: str = "open"

    async def upload_part(self, data: bytes) -> None:
        assert self.state == "open", self.state
        if self.store.down:
            raise ObjectStoreUnavailableError()
        self.parts.append(data)

    async def complete(self) -> StoredObject:
        assert self.state == "open", self.state
        self.state = "completed"
        return self.store._write(self.key, b"".join(self.parts), self.content_type)

    async def abort(self) -> None:
        assert self.state == "open", self.state
        self.state = "aborted"


class InMemoryObjectStore:
    def __init__(self, clock: Clock, *, retention_days: int = 1) -> None:
        self._clock = clock
        self._retention = timedelta(days=retention_days)
        self.objects: dict[str, list[MemoryObject]] = {}
        self.uploads: list[InMemoryUpload] = []
        # Simula o MinIO fora do ar no meio do envio
        self.down = False

    async def start_upload(self, key: str, content_type: str) -> InMemoryUpload:
        upload = InMemoryUpload(self, key, content_type)
        self.uploads.append(upload)
        return upload

    async def put(self, key: str, data: bytes, content_type: str) -> StoredObject:
        return self._write(key, data, content_type)

    async def read(self, key: str, version_id: str) -> AsyncIterator[bytes]:
        obj = next(o for o in self.objects[key] if o.version_id == version_id)
        for start in range(0, len(obj.data), 64 * 1024):
            yield obj.data[start : start + 64 * 1024]

    def tamper(self, key: str, data: bytes) -> None:
        """Simula o objeto adulterado fora do Veriditi (no MinIO real o Object Lock impede)"""
        self.objects[key][-1].data = data

    def latest(self, key: str) -> bytes:
        return self.objects[key][-1].data

    def _write(self, key: str, data: bytes, content_type: str) -> StoredObject:
        stored = StoredObject(
            version_id=uuid.uuid4().hex, retain_until=self._clock() + self._retention
        )
        self.objects.setdefault(key, []).append(
            MemoryObject(data, content_type, stored.version_id, stored.retain_until)
        )
        return stored
