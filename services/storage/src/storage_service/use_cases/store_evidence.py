"""Guarda uma prova (RF15, #27): SHA-256 em streaming, envio em partes e manifest

A API entrega o corpo em pedaços: `start` com os metadados da captura e, para cada arquivo,
`begin_file`, `write` e `end_file`; no fim, `finish`. O hash é calculado em blocos de 1 MiB
enquanto as partes vão para o Object Storage, então nem o vídeo inteiro fica em memória.

Com o Object Lock, objeto gravado não sai mais do bucket. Por isso nenhum envio é concluído
antes de todos os arquivos chegarem com o hash conferido: um hash divergente aborta os
envios em partes e nada fica gravado.
"""

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from storage_service.domain import (
    CONTENT_TYPES,
    MANIFEST_CONTENT_TYPE,
    UPLOADABLE,
    CaptureMetadata,
    Evidence,
    EvidenceAlreadyStoredError,
    EvidenceKind,
    FileTooLargeError,
    HashMismatchError,
    InvalidEvidenceError,
    StoredFile,
    manifest_key,
    object_key,
)
from storage_service.ports import (
    Clock,
    DuplicateEvidenceError,
    EvidenceRepository,
    Hasher,
    HasherFactory,
    MultipartUpload,
    ObjectStore,
)
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome

logger = logging.getLogger(__name__)

HASH_BLOCK_BYTES: Final = 1024 * 1024
MANIFEST_VERSION: Final = 1


def canonical_json(document: dict[str, Any]) -> bytes:
    """Serialização canônica: qualquer pessoa recalcula o mesmo hash a partir do manifest"""
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(slots=True)
class _PendingFile:
    kind: EvidenceKind
    key: str
    content_type: str
    expected_sha256: str | None
    upload: MultipartUpload
    hasher: Hasher
    buffer: bytearray = field(default_factory=bytearray)
    size: int = 0
    sha256: str | None = None
    # Concluído: virou objeto no bucket e não há mais o que abortar
    done: bool = False


class StoreEvidence:
    def __init__(
        self,
        store: ObjectStore,
        repository: EvidenceRepository,
        audit: AuditLogger,
        clock: Clock,
        hasher: HasherFactory,
        *,
        part_bytes: int,
        max_file_bytes: int,
        system_version: str,
    ) -> None:
        self.store = store
        self.repository = repository
        self.audit = audit
        self.clock = clock
        self.hasher = hasher
        self.part_bytes = part_bytes
        self.max_file_bytes = max_file_bytes
        self.system_version = system_version

    async def start(self, capture: CaptureMetadata) -> "EvidenceUpload":
        # Checagem barata antes de mandar bytes; a UNIQUE do banco resolve a corrida
        if await self.repository.exists_for_capture(capture.tenant_id, capture.capture_id):
            raise EvidenceAlreadyStoredError()
        return EvidenceUpload(self, capture)


class EvidenceUpload:
    """Um envio de prova em andamento; `abort` desfaz tudo que ainda não foi concluído"""

    def __init__(self, owner: StoreEvidence, capture: CaptureMetadata) -> None:
        self._owner = owner
        self._capture = capture
        self._evidence_id = uuid.uuid4()
        self._files: list[_PendingFile] = []
        self._current: _PendingFile | None = None

    async def begin_file(
        self, kind: str, content_type: str, expected_sha256: str | None = None
    ) -> None:
        if self._current is not None:
            raise InvalidEvidenceError("Arquivo anterior ainda não terminou.")
        try:
            parsed = EvidenceKind(kind)
        except ValueError:
            raise InvalidEvidenceError(f"Tipo de arquivo desconhecido: {kind}.") from None
        if parsed not in UPLOADABLE:
            raise InvalidEvidenceError("O manifest é gerado pelo armazenamento.")
        if any(f.kind is parsed for f in self._files):
            raise InvalidEvidenceError(f"Arquivo {parsed.value} enviado mais de uma vez.")
        ext = CONTENT_TYPES[parsed].get(content_type)
        if ext is None:
            raise InvalidEvidenceError(f"Tipo {content_type!r} não aceito para {parsed.value}.")

        key = object_key(self._capture.tenant_id, self._capture.capture_id, parsed, ext)
        upload = await self._owner.store.start_upload(key, content_type)
        self._current = _PendingFile(
            kind=parsed,
            key=key,
            content_type=content_type,
            expected_sha256=expected_sha256,
            upload=upload,
            hasher=self._owner.hasher(),
        )
        self._files.append(self._current)

    async def write(self, data: bytes) -> None:
        current = self._require_current()
        current.size += len(data)
        if current.size > self._owner.max_file_bytes:
            raise FileTooLargeError()
        current.buffer += data
        part = self._owner.part_bytes
        while len(current.buffer) >= part:
            chunk = bytes(current.buffer[:part])
            del current.buffer[:part]
            await self._send(current, chunk)

    async def end_file(self) -> None:
        current = self._require_current()
        if current.size == 0:
            raise InvalidEvidenceError(f"Arquivo {current.kind.value} vazio.")
        if current.buffer:
            await self._send(current, bytes(current.buffer))
            current.buffer.clear()
        current.sha256 = current.hasher.hexdigest()
        self._current = None
        if current.expected_sha256 is not None and current.expected_sha256 != current.sha256:
            await self._audit_failure(
                "hash_mismatch", kind=current.kind.value, sha256=current.sha256
            )
            raise HashMismatchError()

    async def finish(self) -> Evidence:
        if self._current is not None:
            raise InvalidEvidenceError("Envio terminou no meio de um arquivo.")
        if not self._files:
            raise InvalidEvidenceError("Envie ao menos um arquivo da prova.")

        stored: list[StoredFile] = []
        retain_until: list[datetime] = []
        for pending in self._files:
            obj = await pending.upload.complete()
            pending.done = True
            assert pending.sha256 is not None
            stored.append(
                StoredFile(
                    kind=pending.kind,
                    object_key=pending.key,
                    version_id=obj.version_id,
                    sha256=pending.sha256,
                    size_bytes=pending.size,
                    content_type=pending.content_type,
                )
            )
            retain_until.append(obj.retain_until)

        now = self._owner.clock()
        manifest = canonical_json(self._manifest(stored, now))
        manifest_hasher = self._owner.hasher()
        manifest_hasher.update(manifest)
        manifest_sha256 = manifest_hasher.hexdigest()
        capture = self._capture
        manifest_object = manifest_key(capture.tenant_id, capture.capture_id)
        obj = await self._owner.store.put(manifest_object, manifest, MANIFEST_CONTENT_TYPE)
        stored.append(
            StoredFile(
                kind=EvidenceKind.MANIFEST,
                object_key=manifest_object,
                version_id=obj.version_id,
                sha256=manifest_sha256,
                size_bytes=len(manifest),
                content_type=MANIFEST_CONTENT_TYPE,
            )
        )
        retain_until.append(obj.retain_until)

        evidence = Evidence(
            id=self._evidence_id,
            capture_id=capture.capture_id,
            tenant_id=capture.tenant_id,
            created_by_user_id=capture.created_by_user_id,
            manifest_sha256=manifest_sha256,
            retention_until=min(retain_until),
            files=tuple(stored),
            created_at=now,
            url=capture.url,
            started_at=capture.started_at,
            finished_at=capture.finished_at,
            title=capture.title,
            capture_source=capture.capture_source,
        )
        try:
            await self._owner.repository.save(evidence)
        except DuplicateEvidenceError:
            # Outra chamada com a mesma captura gravou primeiro; estas versões ficam órfãs
            # no bucket até o fim da retenção
            logger.warning(
                "prova duplicada: versões órfãs no bucket",
                extra={"capture_id": str(capture.capture_id)},
            )
            raise EvidenceAlreadyStoredError() from None

        await self._owner.audit.record(
            AuditEvent(
                service="storage",
                action="storage.evidence.stored",
                outcome=AuditOutcome.SUCCESS,
                actor_id=capture.created_by_user_id,
                # Chamada interna, sem requisição de usuário: o tenant vai explícito (#110)
                tenant_id=capture.tenant_id,
                resource_type="evidence",
                resource_id=str(evidence.id),
                metadata={
                    "capture_id": str(capture.capture_id),
                    "manifest_sha256": manifest_sha256,
                    "files": {f.kind.value: f.sha256 for f in stored},
                },
            )
        )
        return evidence

    async def abort(self) -> None:
        """Chamado pela API em qualquer falha; seguro para chamar mais de uma vez"""
        for pending in self._files:
            if pending.done:
                continue
            pending.done = True
            try:
                await pending.upload.abort()
            except Exception:
                # Parte esquecida não vira objeto; a regra de ciclo de vida do bucket limpa
                logger.warning("falha ao abortar envio em partes", extra={"key": pending.key})

    def _require_current(self) -> _PendingFile:
        if self._current is None:
            raise InvalidEvidenceError("Dados fora de um arquivo.")
        return self._current

    async def _send(self, pending: _PendingFile, chunk: bytes) -> None:
        view = memoryview(chunk)
        for offset in range(0, len(view), HASH_BLOCK_BYTES):
            pending.hasher.update(view[offset : offset + HASH_BLOCK_BYTES])
        await pending.upload.upload_part(chunk)

    def _manifest(self, files: list[StoredFile], stored_at: datetime) -> dict[str, Any]:
        capture = self._capture
        return {
            "manifest_version": MANIFEST_VERSION,
            "evidence_id": str(self._evidence_id),
            "capture_id": str(capture.capture_id),
            # Dono e autor ficam no manifest, protegidos pelo hash da prova (#109)
            "tenant_id": capture.tenant_id,
            "created_by_user_id": capture.created_by_user_id,
            "url": capture.url,
            "title": capture.title,
            "started_at": _utc(capture.started_at),
            "finished_at": _utc(capture.finished_at),
            "stored_at": _utc(stored_at),
            "user_agent": capture.user_agent,
            "egress_ip": capture.egress_ip,
            "system_version": self._owner.system_version,
            "details": (
                {**capture.details, "capture_source": capture.capture_source.value}
                if capture.capture_source.value == "interactive"
                else capture.details
            ),
            "files": [
                {
                    "kind": f.kind.value,
                    "name": f.object_key.rsplit("/", 1)[-1],
                    "content_type": f.content_type,
                    "size_bytes": f.size_bytes,
                    "sha256": f.sha256,
                }
                for f in sorted(files, key=lambda f: f.kind.value)
            ],
        }

    async def _audit_failure(self, reason: str, **metadata: str) -> None:
        await self._owner.audit.record(
            AuditEvent(
                service="storage",
                action="storage.evidence.stored",
                outcome=AuditOutcome.FAILURE,
                actor_id=self._capture.created_by_user_id,
                tenant_id=self._capture.tenant_id,
                resource_type="capture",
                resource_id=str(self._capture.capture_id),
                metadata={"reason": reason, **metadata},
            )
        )
