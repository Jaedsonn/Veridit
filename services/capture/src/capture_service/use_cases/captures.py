"""Casos de uso da captura (RF12, #29): pedir, consultar e processar no worker

O pedido é uma mini saga: debitar os créditos, gravar a captura `queued` e enfileirar o job.
Se um passo depois do débito falhar, o débito é estornado (compensação). O processamento
roda no `capture-worker`: escolhe a estratégia pelo tipo, entrega os arquivos ao storage e
notifica; falha definitiva vira `failed` com estorno automático.
"""

import asyncio
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
from typing import Final

from capture_service.domain import (
    BlockedUrlError,
    Capture,
    CaptureDevice,
    CaptureNotFoundError,
    CaptureRejectedError,
    CaptureStatus,
    CaptureType,
    DependencyUnavailableError,
    IdempotencyKeyReusedError,
)
from capture_service.ports import (
    CaptureJob,
    CapturePage,
    CaptureQueue,
    CaptureRepository,
    Clock,
    Credits,
    DuplicateCaptureError,
    EvidenceStore,
    StoredEvidence,
    StrategyRegistry,
    UrlGuard,
)
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.logging import get_logger
from veriditi_common.notifications import NotificationRequest, NotificationTemplate, Notifier

log = get_logger(__name__)

# Motivos que a pessoa lê no e-mail de falha
FAILURE_REASONS: Final[dict[str, str]] = {
    "timeout": "O site demorou demais para responder.",
    "blocked_url": "O endereço não é de um site público.",
    "capture_type_unavailable": "Este tipo de captura está indisponível no momento.",
    "capture_failed": "Não foi possível abrir o site para a captura.",
    "storage_failed": "Não foi possível guardar a prova.",
    "queue_unavailable": "O serviço de captura estava indisponível.",
    "auth_required": "A página pede login; o Veriditi só captura páginas públicas.",
    "video_too_large": "O vídeo da navegação ficou grande demais para ser guardado.",
}


@dataclass(frozen=True, slots=True)
class RequestCaptureCommand:
    user_id: int
    # Tenant ativo da requisição (X-Tenant-Id): dono da captura e carteira que paga (#108, #109)
    tenant_id: int
    email: str | None
    ip: str | None
    type: CaptureType
    title: str
    url: str
    notes: str | None
    idempotency_key: str
    device: CaptureDevice = CaptureDevice.DESKTOP
    duration_seconds: int | None = None


class CaptureAudit:
    def __init__(self, audit: AuditLogger) -> None:
        self._audit = audit

    async def record(
        self,
        verb: str,
        capture: Capture,
        *,
        now: datetime,
        ip: str | None = None,
        outcome: AuditOutcome = AuditOutcome.SUCCESS,
        actor_id: int | None = None,
        **metadata: str | int,
    ) -> None:
        """`actor_id` padrão é o autor; o worker age em nome dele"""
        actor_id = capture.created_by_user_id if actor_id is None else actor_id
        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="capture",
                action=f"capture.capture.{verb}",
                outcome=outcome,
                actor_id=actor_id,
                actor_ip=ip_address(ip) if ip else None,
                # Explícito: o worker não tem requisição de onde herdar o tenant (#110)
                tenant_id=capture.tenant_id,
                resource_type="capture",
                resource_id=str(capture.id),
                metadata={"type": capture.type.value, **metadata},
            )
        )


class RequestCapture:
    def __init__(
        self,
        repository: CaptureRepository,
        credits: Credits,
        queue: CaptureQueue,
        guard: UrlGuard,
        audit: AuditLogger,
        clock: Clock,
        *,
        prices: dict[CaptureType, int],
    ) -> None:
        self._repository = repository
        self._credits = credits
        self._queue = queue
        self._guard = guard
        self._audit = CaptureAudit(audit)
        self._clock = clock
        self._prices = prices

    async def execute(self, cmd: RequestCaptureCommand) -> tuple[Capture, bool]:
        """`(captura, criada)`; repetir a chave com o mesmo pedido devolve a mesma captura"""
        existing = await self._repository.get_by_idempotency_key(cmd.tenant_id, cmd.idempotency_key)
        if existing is not None:
            return self._replay(existing, cmd), False

        await self._guard.ensure_public(cmd.url)
        now = self._clock()
        capture = Capture(
            id=uuid.uuid4(),
            tenant_id=cmd.tenant_id,
            created_by_user_id=cmd.user_id,
            type=cmd.type,
            title=cmd.title,
            url=cmd.url,
            notes=cmd.notes,
            status=CaptureStatus.QUEUED,
            credits_charged=self._prices[cmd.type],
            evidence_id=None,
            manifest_sha256=None,
            error_code=None,
            attempts=0,
            requested_at=now,
            started_at=None,
            finished_at=None,
            device=cmd.device,
            duration_seconds=cmd.duration_seconds,
        )
        # 1. Débito: sem saldo é 402 e nada mais acontece
        await self._credits.debit(
            tenant_id=cmd.tenant_id,
            actor_user_id=cmd.user_id,
            amount=capture.credits_charged,
            reference_id=str(capture.id),
            notify_email=cmd.email,
        )
        # 2. Registro; se falhar, o débito volta
        try:
            await self._repository.create(capture, idempotency_key=cmd.idempotency_key)
        except DuplicateCaptureError:
            await self._credits.refund(tenant_id=cmd.tenant_id, reference_id=str(capture.id))
            raced = await self._repository.get_by_idempotency_key(
                cmd.tenant_id, cmd.idempotency_key
            )
            if raced is None:
                raise
            return self._replay(raced, cmd), False
        except BaseException:
            await self._credits.refund(tenant_id=cmd.tenant_id, reference_id=str(capture.id))
            raise
        # 3. Fila; fora do ar, a captura falha na hora e o débito volta
        try:
            await self._queue.enqueue(capture.id, notify_email=cmd.email)
        except DependencyUnavailableError:
            await self._repository.transition(
                capture.tenant_id,
                capture.id,
                from_statuses=(CaptureStatus.QUEUED,),
                to=CaptureStatus.FAILED,
                now=now,
                error_code="queue_unavailable",
            )
            await self._credits.refund(tenant_id=cmd.tenant_id, reference_id=str(capture.id))
            await self._audit.record(
                "failed",
                capture,
                now=now,
                ip=cmd.ip,
                outcome=AuditOutcome.FAILURE,
                error_code="queue_unavailable",
            )
            raise

        await self._audit.record(
            "requested", capture, now=now, ip=cmd.ip, credits=capture.credits_charged
        )
        return capture, True

    @staticmethod
    def _replay(existing: Capture, cmd: RequestCaptureCommand) -> Capture:
        mine = (existing.type, existing.url, existing.title, existing.device)
        same = mine == (cmd.type, cmd.url, cmd.title, cmd.device) and (
            existing.duration_seconds == cmd.duration_seconds
        )
        if not same:
            raise IdempotencyKeyReusedError()
        return existing


class CaptureQueries:
    def __init__(self, repository: CaptureRepository) -> None:
        self._repository = repository

    async def get(self, tenant_id: int, capture_id: uuid.UUID) -> Capture:
        capture = await self._repository.get(tenant_id, capture_id)
        # De outro tenant responde igual à inexistente (anti-IDOR): a busca já filtra pelo tenant
        if capture is None:
            raise CaptureNotFoundError()
        return capture

    async def list_for_tenant(
        self, tenant_id: int, *, cursor: str | None, limit: int
    ) -> CapturePage:
        """Todas as capturas do tenant ativo, de qualquer membro (RF26)"""
        return await self._repository.list_for_tenant(tenant_id, cursor=cursor, limit=limit)


class RetryLater(Exception):  # noqa: N818
    """Falha que ainda tem tentativa: o worker devolve o job para a fila"""


class _PermanentFailure(Exception):  # noqa: N818
    def __init__(self, error_code: str) -> None:
        super().__init__(error_code)
        self.error_code = error_code


class ProcessCapture:
    """O job do worker; idempotente por capture_id (a fila entrega pelo menos uma vez)"""

    def __init__(
        self,
        repository: CaptureRepository,
        registry: StrategyRegistry,
        evidence_store: EvidenceStore,
        credits: Credits,
        guard: UrlGuard,
        notifier: Notifier,
        audit: AuditLogger,
        clock: Clock,
        *,
        timeouts: dict[CaptureType, float],
        workdir: Path | None = None,
    ) -> None:
        self._repository = repository
        self._registry = registry
        self._evidence_store = evidence_store
        self._credits = credits
        self._guard = guard
        self._notifier = notifier
        self._audit = CaptureAudit(audit)
        self._clock = clock
        self._timeouts = timeouts
        self._workdir = workdir

    async def execute(
        self,
        capture_id: uuid.UUID,
        *,
        attempt: int,
        max_tries: int,
        notify_email: str | None,
    ) -> None:
        capture = await self._repository.get_any(capture_id)
        if capture is None or capture.status.final:
            # Reentrega de um job que já terminou: nada a fazer
            return
        started = await self._repository.transition(
            capture.tenant_id,
            capture.id,
            from_statuses=(CaptureStatus.QUEUED, CaptureStatus.PROCESSING, CaptureStatus.STORING),
            to=CaptureStatus.PROCESSING,
            now=self._clock(),
            count_attempt=True,
        )
        if not started:
            return
        await self._audit.record("started", capture, now=self._clock(), attempt=attempt)

        try:
            stored = await self._run(capture)
        except _PermanentFailure as failure:
            await self._fail(capture, failure.error_code, notify_email)
            return
        except Exception as exc:
            error_code = "timeout" if isinstance(exc, TimeoutError) else "capture_failed"
            log.warning(
                "capture_attempt_failed",
                capture_id=str(capture.id),
                attempt=attempt,
                error_type=type(exc).__name__,
            )
            if attempt < max_tries:
                raise RetryLater(error_code) from exc
            await self._fail(capture, error_code, notify_email)
            return

        now = self._clock()
        await self._repository.transition(
            capture.tenant_id,
            capture.id,
            from_statuses=(CaptureStatus.STORING,),
            to=CaptureStatus.COMPLETED,
            now=now,
            evidence_id=stored.evidence_id,
            manifest_sha256=stored.manifest_sha256,
        )
        await self._audit.record(
            "completed",
            capture,
            now=now,
            evidence_id=str(stored.evidence_id),
            manifest_sha256=stored.manifest_sha256,
        )
        if notify_email:
            await self._notifier.send(
                NotificationRequest(
                    idempotency_key=f"capture_receipt:{capture.id}",
                    template=NotificationTemplate.CAPTURE_RECEIPT.value,
                    to=notify_email,
                    data={
                        "title": capture.title,
                        "url": capture.url,
                        "type": capture.type.value,
                        "sha256": stored.manifest_sha256,
                        "evidence_id": str(stored.evidence_id),
                        "captured_at": now.isoformat(),
                    },
                )
            )

    async def _run(self, capture: Capture) -> StoredEvidence:
        strategy = self._registry.get(capture.type)
        if strategy is None:
            raise _PermanentFailure("capture_type_unavailable")
        try:
            # De novo no worker: o DNS pode ter mudado desde o pedido (DNS rebinding)
            await self._guard.ensure_public(capture.url)
        except BlockedUrlError:
            raise _PermanentFailure("blocked_url") from None

        with tempfile.TemporaryDirectory(prefix="captura-", dir=self._workdir) as tmp:
            job = CaptureJob(
                capture_id=capture.id,
                url=capture.url,
                workdir=Path(tmp),
                device=capture.device,
                duration_seconds=capture.duration_seconds,
            )
            try:
                result = await asyncio.wait_for(
                    strategy.capture(job), timeout=self._timeouts[capture.type]
                )
            except CaptureRejectedError as rejected:
                raise _PermanentFailure(rejected.error_code) from None
            await self._repository.transition(
                capture.tenant_id,
                capture.id,
                from_statuses=(CaptureStatus.PROCESSING,),
                to=CaptureStatus.STORING,
                now=self._clock(),
            )
            try:
                return await self._evidence_store.store(capture, result)
            except DependencyUnavailableError as exc:
                raise RuntimeError("storage indisponível") from exc

    async def _fail(self, capture: Capture, error_code: str, notify_email: str | None) -> None:
        now = self._clock()
        changed = await self._repository.transition(
            capture.tenant_id,
            capture.id,
            from_statuses=(CaptureStatus.QUEUED, CaptureStatus.PROCESSING, CaptureStatus.STORING),
            to=CaptureStatus.FAILED,
            now=now,
            error_code=error_code,
        )
        if not changed:
            return
        # O estorno volta para a carteira que pagou: a do tenant da captura
        refunded = await self._credits.refund(
            tenant_id=capture.tenant_id, reference_id=str(capture.id)
        )
        await self._audit.record(
            "failed",
            capture,
            now=now,
            outcome=AuditOutcome.FAILURE,
            error_code=error_code,
            refunded=int(refunded),
        )
        reason = FAILURE_REASONS.get(error_code, FAILURE_REASONS["capture_failed"])
        if notify_email:
            await self._notifier.send(
                NotificationRequest(
                    idempotency_key=f"capture_failed:{capture.id}",
                    template=NotificationTemplate.CAPTURE_FAILED.value,
                    to=notify_email,
                    data={
                        "title": capture.title,
                        "url": capture.url,
                        "type": capture.type.value,
                        "reason": reason,
                        "refunded_credits": capture.credits_charged if refunded else 0,
                    },
                )
            )
