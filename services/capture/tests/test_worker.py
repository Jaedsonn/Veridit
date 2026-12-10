"""ProcessCapture (#29): o job do worker com estratégia falsa e banco SQLite"""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest

from capture_service.adapters.sqlalchemy_repo import SqlAlchemyCaptureRepository
from capture_service.domain import CaptureStatus, CaptureType
from capture_service.ports import CapturedFile, CaptureJob, CaptureResult, StrategyRegistry
from capture_service.use_cases.captures import (
    ProcessCapture,
    RequestCapture,
    RequestCaptureCommand,
    RetryLater,
)
from veriditi_common.audit import AuditOutcome, InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.notifications import InMemoryNotifier

AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
PRICES = {CaptureType.SCREENSHOT: 1, CaptureType.VIDEO: 3}


@dataclass
class FakeStrategy:
    type: CaptureType = CaptureType.SCREENSHOT
    fail_times: int = 0
    hang: bool = False
    calls: int = 0

    async def capture(self, job: CaptureJob) -> CaptureResult:
        self.calls += 1
        if self.hang:
            await asyncio.sleep(10)
        if self.calls <= self.fail_times:
            raise RuntimeError("navegador caiu")
        path = job.workdir / "screenshot.png"
        path.write_bytes(b"png")  # noqa: ASYNC240
        return CaptureResult(
            files=[CapturedFile(kind="screenshot", content_type="image/png", path=path)],
            user_agent="UA",
            egress_ip="203.0.113.20",
            started_at=AT,
            finished_at=AT,
        )


class Harness:
    def __init__(self, db: Database, fakes: dict[str, Any]) -> None:
        self.db = db
        self.fakes = fakes
        self.audit = InMemoryAuditLogger()
        self.notifier = InMemoryNotifier()
        self.strategy = FakeStrategy()
        self.registry = StrategyRegistry()
        self.registry.register(self.strategy)

    async def request(
        self, url: str = "https://exemplo.com.br/", *, tenant_id: int = 7
    ) -> uuid.UUID:
        async with self.db.session_factory() as session:
            capture, _ = await RequestCapture(
                SqlAlchemyCaptureRepository(session),
                self.fakes["credits"],
                self.fakes["queue"],
                self.fakes["guard"],
                self.audit,
                lambda: AT,
                prices=PRICES,
            ).execute(
                RequestCaptureCommand(
                    user_id=7,
                    tenant_id=tenant_id,
                    email="ana@x.com",
                    ip=None,
                    type=CaptureType.SCREENSHOT,
                    title="Post",
                    url=url,
                    notes=None,
                    idempotency_key=uuid.uuid4().hex,
                )
            )
        return capture.id

    async def process(
        self,
        capture_id: uuid.UUID,
        attempt: int = 1,
        limit_s: float = 5,
    ) -> None:
        async with self.db.session_factory() as session:
            await ProcessCapture(
                SqlAlchemyCaptureRepository(session),
                self.registry,
                self.fakes["store"],
                self.fakes["credits"],
                self.fakes["guard"],
                self.notifier,
                self.audit,
                lambda: AT,
                timeouts={CaptureType.SCREENSHOT: limit_s, CaptureType.VIDEO: limit_s},
            ).execute(
                capture_id,
                attempt=attempt,
                max_tries=2,
                notify_email="ana@x.com",
            )

    async def capture(self, capture_id: uuid.UUID) -> Any:
        async with self.db.session_factory() as session:
            return await SqlAlchemyCaptureRepository(session).get_any(capture_id)

    def actions(self) -> list[str]:
        return [e.action for e in self.audit.events]


@pytest.fixture
def harness(db: Database, credits: Any, queue: Any, guard: Any, evidence_store: Any) -> Harness:
    return Harness(
        db, {"credits": credits, "queue": queue, "guard": guard, "store": evidence_store}
    )


async def test_success_stores_completes_and_sends_the_receipt(
    harness: Harness, evidence_store: Any, credits: Any
) -> None:
    capture_id = await harness.request()

    await harness.process(capture_id)

    capture = await harness.capture(capture_id)
    assert capture.status is CaptureStatus.COMPLETED
    assert capture.evidence_id is not None
    assert capture.manifest_sha256 == "ab" * 32
    assert capture.attempts == 1
    assert capture.started_at is not None and capture.finished_at is not None
    assert evidence_store.names == [["png"]]
    assert harness.actions()[-2:] == ["capture.capture.started", "capture.capture.completed"]
    [receipt] = harness.notifier.sent
    assert receipt.template == "capture_receipt"
    assert receipt.idempotency_key == f"capture_receipt:{capture_id}"
    assert receipt.data["evidence_id"] == str(capture.evidence_id)
    assert credits.refunds == []

    # Reentrega do mesmo job: nada muda
    await harness.process(capture_id)
    assert len(evidence_store.stored) == 1


async def test_first_failure_retries_and_second_succeeds(harness: Harness) -> None:
    harness.strategy.fail_times = 1
    capture_id = await harness.request()

    with pytest.raises(RetryLater):
        await harness.process(capture_id, attempt=1)
    await harness.process(capture_id, attempt=2)

    capture = await harness.capture(capture_id)
    assert (capture.status, capture.attempts) == (CaptureStatus.COMPLETED, 2)


async def test_last_attempt_fails_refunds_and_notifies(harness: Harness, credits: Any) -> None:
    harness.strategy.fail_times = 5
    capture_id = await harness.request()

    await harness.process(capture_id, attempt=2)

    capture = await harness.capture(capture_id)
    assert (capture.status, capture.error_code) == (CaptureStatus.FAILED, "capture_failed")
    assert credits.refunds == [str(capture_id)]
    assert credits.balance == 10
    failed = [e for e in harness.audit.events if e.action == "capture.capture.failed"]
    assert failed[0].outcome is AuditOutcome.FAILURE
    assert failed[0].metadata["refunded"] == 1
    [mail] = harness.notifier.sent
    assert mail.template == "capture_failed"
    assert mail.data["refunded_credits"] == 1


async def test_failure_refunds_the_organization_wallet_that_paid(
    harness: Harness, credits: Any
) -> None:
    org = 10**15 + 3
    harness.strategy.fail_times = 5
    capture_id = await harness.request(tenant_id=org)

    # O job leva só o id: o tenant que paga e recebe o estorno vem da linha da captura (#109)
    await harness.process(capture_id, attempt=2)

    assert credits.debit_tenants == {str(capture_id): org}
    assert credits.debit_actors == {str(capture_id): 7}
    assert credits.refund_tenants == [org]
    assert credits.refunds == [str(capture_id)]
    assert credits.balance == 10


async def test_worker_events_carry_the_tenant_of_the_capture(harness: Harness) -> None:
    """O worker não tem requisição de onde herdar o tenant: ele vai explícito (#110, #109)"""
    org = 10**15 + 3
    capture_id = await harness.request(tenant_id=org)

    await harness.process(capture_id)

    events = [e for e in harness.audit.events if e.action.startswith("capture.capture.")]
    assert [e.action for e in events] == [
        "capture.capture.requested",
        "capture.capture.started",
        "capture.capture.completed",
    ]
    assert {e.tenant_id for e in events} == {org}
    assert {e.actor_id for e in events} == {7}
    stored = await harness.capture(capture_id)
    assert (stored.tenant_id, stored.created_by_user_id) == (org, 7)


async def test_timeout_is_a_failure_with_its_own_code(harness: Harness) -> None:
    harness.strategy.hang = True
    capture_id = await harness.request()

    await harness.process(capture_id, attempt=2, limit_s=0.05)

    capture = await harness.capture(capture_id)
    assert (capture.status, capture.error_code) == (CaptureStatus.FAILED, "timeout")


async def test_missing_strategy_and_blocked_url_fail_without_retry(
    harness: Harness, guard: Any
) -> None:
    harness.registry.strategies.clear()
    no_strategy = await harness.request()
    await harness.process(no_strategy, attempt=1)
    assert (await harness.capture(no_strategy)).error_code == "capture_type_unavailable"

    harness.registry.register(harness.strategy)
    rebinding = await harness.request(url="https://muda.exemplo/")
    # O DNS passou a apontar para dentro depois do pedido
    guard.blocked.add("https://muda.exemplo/")
    await harness.process(rebinding, attempt=1)
    assert (await harness.capture(rebinding)).error_code == "blocked_url"


async def test_storage_down_retries_then_fails(harness: Harness, evidence_store: Any) -> None:
    evidence_store.down = True
    capture_id = await harness.request()

    with pytest.raises(RetryLater):
        await harness.process(capture_id, attempt=1)
    await harness.process(capture_id, attempt=2)

    assert (await harness.capture(capture_id)).status is CaptureStatus.FAILED


async def test_worker_down_leaves_the_capture_queued(harness: Harness, queue: Any) -> None:
    capture_id = await harness.request()
    # Sem worker, o job só espera na fila
    assert (await harness.capture(capture_id)).status is CaptureStatus.QUEUED
    assert queue.jobs == [(str(capture_id), "ana@x.com")]
