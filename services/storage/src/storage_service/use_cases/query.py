"""Módulo Consulta (#28, RF16/RF17): toda leitura do bucket passa pela Verificação

O arquivo é lido para um temporário enquanto o SHA-256 é calculado; só depois de o hash
conferir com o banco é que algo vai para quem pediu. Divergência é 409, auditada como
crítica, e nenhum byte é entregue.
"""

import json
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC
from ipaddress import ip_address
from typing import IO, Final

from storage_service.domain import (
    Evidence,
    EvidenceKind,
    EvidenceNotFoundError,
    EvidencePage,
    FileNotInEvidenceError,
    HashMatch,
    IntegrityViolationError,
    StoredFile,
    key_belongs_to,
)
from storage_service.ports import (
    Clock,
    EvidenceRepository,
    HasherFactory,
    ObjectStore,
    Timeline,
    TimelineEntry,
)
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome

# Até 8 MiB fica em memória; acima, o temporário vai para o disco
SPOOL_BYTES: Final = 8 * 1024 * 1024

README: Final = """Prova digital registrada pelo Veriditi
=====================================

Prova: {evidence_id}
URL capturada: {url}
Registrada em: {created_at} (UTC)

Arquivos e SHA-256 gravados no registro:
{files}

Como conferir por conta própria
-------------------------------
O hash de cada arquivo precisa ser igual ao da lista acima e ao do manifest.json.
O hash da prova é o SHA-256 do próprio manifest.json: {manifest_sha256}

Linux e macOS:
    sha256sum manifest.json {first}

Windows (PowerShell):
    Get-FileHash -Algorithm SHA256 manifest.json
    Get-FileHash -Algorithm SHA256 {first}

Também é possível conferir em {web_url}/verificar, que calcula o hash no navegador
sem enviar o arquivo.

linha-do-tempo.json traz os eventos de auditoria da prova (pedido, armazenamento e
downloads), da trilha encadeada por hash do Veriditi.
"""


@dataclass(slots=True)
class VerifiedFile:
    """Conteúdo já conferido, pronto para entregar; quem recebe fecha o arquivo

    `file` é None no pacote .zip, que não tem um hash gravado próprio.
    """

    file: StoredFile | None
    content: IO[bytes]
    filename: str

    def close(self) -> None:
        self.content.close()


@dataclass(frozen=True, slots=True)
class Actor:
    user_id: int
    # Tenant ativo da requisição: só as provas dele são visíveis (#109)
    tenant_id: int
    ip: str | None


def _filename(evidence: Evidence, file: StoredFile) -> str:
    return f"veriditi-{evidence.id}-{file.object_key.rsplit('/', 1)[-1]}"


class EvidenceQueries:
    def __init__(
        self,
        repository: EvidenceRepository,
        store: ObjectStore,
        audit: AuditLogger,
        hasher: HasherFactory,
        clock: Clock,
        timeline: Timeline,
        *,
        web_url: str,
    ) -> None:
        self._repository = repository
        self._store = store
        self._audit = audit
        self._hasher = hasher
        self._clock = clock
        self._timeline = timeline
        self._web_url = web_url

    async def list_for_tenant(
        self, actor: Actor, *, cursor: str | None, kind: EvidenceKind | None, limit: int
    ) -> EvidencePage:
        """Provas do tenant ativo, de qualquer membro (RF16 com o RF26)"""
        return await self._repository.list_for_tenant(
            actor.tenant_id, cursor=cursor, kind=kind, limit=limit
        )

    async def get(self, actor: Actor, evidence_id: uuid.UUID) -> Evidence:
        evidence = await self._owned(actor, evidence_id)
        await self._record(actor, evidence, "storage.evidence.viewed")
        return evidence

    async def download(
        self, actor: Actor, evidence_id: uuid.UUID, kind: EvidenceKind
    ) -> VerifiedFile:
        evidence = await self._owned(actor, evidence_id)
        file = evidence.file(kind)
        if file is None:
            raise FileNotInEvidenceError()
        verified = await self._verified(actor, evidence, file)
        await self._record(
            actor, evidence, "storage.evidence.downloaded", file=kind.value, sha256=file.sha256
        )
        return verified

    async def package(self, actor: Actor, evidence_id: uuid.UUID) -> VerifiedFile:
        """`.zip` com os arquivos conferidos, o manifest, um README e a linha do tempo"""
        evidence = await self._owned(actor, evidence_id)
        archive = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)  # noqa: SIM115
        try:
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for file in evidence.files:
                    verified = await self._verified(actor, evidence, file)
                    try:
                        name = file.object_key.rsplit("/", 1)[-1]
                        with zf.open(name, "w", force_zip64=True) as entry:
                            while chunk := verified.content.read(1024 * 1024):
                                entry.write(chunk)
                    finally:
                        verified.close()
                zf.writestr("README.txt", self._readme(evidence))
                zf.writestr("linha-do-tempo.json", await self._timeline_json(evidence))
        except BaseException:
            archive.close()
            raise
        archive.seek(0)
        await self._record(actor, evidence, "storage.evidence.downloaded", file="package")
        return VerifiedFile(file=None, content=archive, filename=f"veriditi-{evidence.id}.zip")

    async def timeline(self, actor: Actor, evidence_id: uuid.UUID) -> list[TimelineEntry]:
        """Linha do tempo da prova (#34): eventos da prova e da captura que a gerou"""
        evidence = await self._owned(actor, evidence_id)
        return await self._events(evidence)

    async def _events(self, evidence: Evidence) -> list[TimelineEntry]:
        entries = [
            *await self._timeline.events_for("capture", str(evidence.capture_id)),
            *await self._timeline.events_for("evidence", str(evidence.id)),
        ]
        return sorted(entries, key=lambda e: e.occurred_at)

    async def _timeline_json(self, evidence: Evidence) -> str:
        events = [
            {
                "occurred_at": e.occurred_at.astimezone(UTC).isoformat(),
                "service": e.service,
                "action": e.action,
                "outcome": e.outcome,
            }
            for e in await self._events(evidence)
        ]
        return json.dumps({"evidence_id": str(evidence.id), "events": events}, indent=2)

    def _readme(self, evidence: Evidence) -> str:
        names = [f.object_key.rsplit("/", 1)[-1] for f in evidence.files]
        content = [n for n in names if n != "manifest.json"]
        return README.format(
            evidence_id=evidence.id,
            url=evidence.url,
            created_at=evidence.created_at.astimezone(UTC).strftime("%d/%m/%Y %H:%M:%S"),
            files="\n".join(
                f"  {f.object_key.rsplit('/', 1)[-1]}  {f.sha256}" for f in evidence.files
            ),
            manifest_sha256=evidence.manifest_sha256,
            first=content[0] if content else "",
            web_url=self._web_url,
        )

    async def _owned(self, actor: Actor, evidence_id: uuid.UUID) -> Evidence:
        # A busca já filtra pelo tenant: prova de outro tenant responde igual à inexistente
        evidence = await self._repository.get(actor.tenant_id, evidence_id)
        if evidence is None:
            raise EvidenceNotFoundError()
        return evidence

    async def _verified(self, actor: Actor, evidence: Evidence, file: StoredFile) -> VerifiedFile:
        if not key_belongs_to(evidence.tenant_id, file.object_key):
            # Chave fora do prefixo do tenant: só um registro adulterado chega aqui. Nada é lido
            await self._record(
                actor,
                evidence,
                "storage.evidence.integrity_violation",
                outcome=AuditOutcome.FAILURE,
                severity="critical",
                file=file.kind.value,
                reason="key_outside_tenant",
            )
            raise IntegrityViolationError()
        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)  # noqa: SIM115
        hasher = self._hasher()
        try:
            async for chunk in self._store.read(file.object_key, file.version_id):
                hasher.update(chunk)
                spool.write(chunk)
            computed = hasher.hexdigest()
            if computed != file.sha256:
                await self._record(
                    actor,
                    evidence,
                    "storage.evidence.integrity_violation",
                    outcome=AuditOutcome.FAILURE,
                    severity="critical",
                    file=file.kind.value,
                    expected_sha256=file.sha256,
                    computed_sha256=computed,
                )
                raise IntegrityViolationError()
        except BaseException:
            spool.close()
            raise
        spool.seek(0)
        return VerifiedFile(file=file, content=spool, filename=_filename(evidence, file))

    async def _record(
        self,
        actor: Actor,
        evidence: Evidence,
        action: str,
        *,
        outcome: AuditOutcome = AuditOutcome.SUCCESS,
        **metadata: str,
    ) -> None:
        await self._audit.record(
            AuditEvent(
                occurred_at=self._clock(),
                service="storage",
                action=action,
                outcome=outcome,
                actor_id=actor.user_id,
                actor_ip=ip_address(actor.ip) if actor.ip else None,
                tenant_id=evidence.tenant_id,
                resource_type="evidence",
                resource_id=str(evidence.id),
                metadata=dict(metadata),
            )
        )


@dataclass(frozen=True, slots=True)
class VerifyResult:
    found: bool
    match: HashMatch | None


class VerifyHash:
    """Verificação pública (RF17): só diz se o hash foi registrado, quando e de que tipo"""

    def __init__(
        self,
        repository: EvidenceRepository,
        audit: AuditLogger,
        clock: Clock,
        *,
        hasher: HasherFactory,
    ) -> None:
        self._repository = repository
        self._audit = audit
        self._clock = clock
        # Para o arquivo enviado em vez do hash
        self.hasher = hasher

    async def execute(self, sha256: str, *, method: str, ip: str | None) -> VerifyResult:
        match = await self._repository.find_by_sha256(sha256)
        await self._audit.record(
            AuditEvent(
                occurred_at=self._clock(),
                service="storage",
                action="storage.verify.requested",
                outcome=AuditOutcome.SUCCESS,
                actor_ip=ip_address(ip) if ip else None,
                resource_type="hash",
                resource_id=sha256,
                metadata={"found": match is not None, "method": method},
            )
        )
        return VerifyResult(found=match is not None, match=match)
