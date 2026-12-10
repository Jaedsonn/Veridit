"""Portas da captura: os casos de uso só conhecem estas interfaces (DIP)"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from capture_service.domain import Capture, CaptureDevice, CaptureStatus, CaptureType

Clock = Callable[[], datetime]


def system_clock() -> datetime:
    return datetime.now(UTC)


class DuplicateCaptureError(Exception):
    """(tenant_id, idempotency_key) já existe"""


@dataclass(frozen=True, slots=True)
class CapturePage:
    items: list[Capture]
    next_cursor: str | None


class CaptureRepository(Protocol):
    """Consultas de leitura levam o tenant (RNF09), sem default. A exceção é `get_any`: o worker
    recebe só o id da captura (jobs anteriores ao #108 nem trazem o tenant)"""

    async def create(self, capture: Capture, *, idempotency_key: str) -> None:
        """DuplicateCaptureError se a chave já foi usada no tenant"""
        ...

    async def get(self, tenant_id: int, capture_id: uuid.UUID) -> Capture | None: ...

    async def get_any(self, capture_id: uuid.UUID) -> Capture | None:
        """Pelo id, sem tenant (uma sonda por partição): só o worker usa"""
        ...

    async def get_by_idempotency_key(self, tenant_id: int, key: str) -> Capture | None: ...

    async def list_for_tenant(
        self, tenant_id: int, *, cursor: str | None, limit: int
    ) -> CapturePage:
        """Mais recentes primeiro; cursor opaco"""
        ...

    async def transition(
        self,
        tenant_id: int,
        capture_id: uuid.UUID,
        *,
        from_statuses: tuple[CaptureStatus, ...],
        to: CaptureStatus,
        now: datetime,
        evidence_id: uuid.UUID | None = None,
        manifest_sha256: str | None = None,
        error_code: str | None = None,
        count_attempt: bool = False,
    ) -> bool:
        """UPDATE condicional pelo status atual; False se outro processo já mudou"""
        ...


class Credits(Protocol):
    """Carteira do payment (#24) pela rede interna; a referência é o id da captura.

    O saldo é do tenant do contexto da requisição (#108); `actor_user_id` é quem agiu
    """

    async def debit(
        self,
        *,
        tenant_id: int,
        actor_user_id: int,
        amount: int,
        reference_id: str,
        notify_email: str | None,
    ) -> None:
        """InsufficientCreditsError sem saldo; DependencyUnavailableError com o payment fora"""
        ...

    async def refund(self, *, tenant_id: int, reference_id: str) -> bool:
        """True se devolveu (ou já tinha devolvido); False se não conseguiu agora"""
        ...


class CaptureQueue(Protocol):
    async def enqueue(self, capture_id: uuid.UUID, *, notify_email: str | None) -> None:
        """DependencyUnavailableError se a fila estiver fora"""
        ...


class UrlGuard(Protocol):
    async def ensure_public(self, url: str) -> None:
        """BlockedUrlError se o endereço não é da internet pública (SSRF)"""
        ...


@dataclass(frozen=True, slots=True)
class CapturedFile:
    """Arquivo produzido pela estratégia, num diretório temporário do worker"""

    kind: str  # screenshot | video | html (os nomes do storage)
    content_type: str
    path: Path


@dataclass(frozen=True, slots=True)
class CaptureResult:
    files: list[CapturedFile]
    user_agent: str
    egress_ip: str | None
    started_at: datetime
    finished_at: datetime
    # Vai para o manifest: URL final, status, título, TLS, requisições (#30)
    details: dict[str, Any] = field(default_factory=dict)
    interactive: bool = False


@dataclass(frozen=True, slots=True)
class CaptureJob:
    capture_id: uuid.UUID
    url: str
    workdir: Path
    device: CaptureDevice = CaptureDevice.DESKTOP
    duration_seconds: int | None = None


class CaptureStrategy(Protocol):
    """Uma forma de capturar (tela, vídeo...): um tipo novo é uma estratégia nova (OCP)"""

    type: CaptureType

    async def capture(self, job: CaptureJob) -> CaptureResult: ...


@dataclass(frozen=True, slots=True)
class StoredEvidence:
    evidence_id: uuid.UUID
    manifest_sha256: str


class EvidenceStore(Protocol):
    """Storage (#27): grava os arquivos e devolve a prova"""

    async def store(self, capture: Capture, result: CaptureResult) -> StoredEvidence: ...


@dataclass(slots=True)
class StrategyRegistry:
    strategies: dict[CaptureType, CaptureStrategy] = field(default_factory=dict)

    def register(self, strategy: CaptureStrategy) -> None:
        self.strategies[strategy.type] = strategy

    def get(self, capture_type: CaptureType) -> CaptureStrategy | None:
        return self.strategies.get(capture_type)
