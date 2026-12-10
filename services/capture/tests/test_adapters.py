"""Adaptadores da captura: SSRF, carteira, storage, fila arq e o job do worker"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from arq import Retry
from pydantic import SecretStr
from redis.exceptions import ConnectionError as RedisConnectionError

from capture_service import worker
from capture_service.adapters.arq_queue import JOB_FUNCTION, QUEUE_NAME, ArqCaptureQueue
from capture_service.adapters.payment_client import HttpCredits
from capture_service.adapters.storage_client import HttpEvidenceStore
from capture_service.adapters.url_guard import DnsUrlGuard
from capture_service.domain import (
    BlockedUrlError,
    Capture,
    CaptureStatus,
    CaptureType,
    DependencyUnavailableError,
    InsufficientCreditsError,
)
from capture_service.ports import CapturedFile, CaptureResult
from capture_service.use_cases import captures

TOKEN = SecretStr("test-internal-token-0123456789")
AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _resolver(table: dict[str, list[str]]) -> Any:
    async def resolve(host: str, port: int) -> list[str]:
        if host not in table:
            raise OSError("nome não encontrado")
        return table[host]

    return resolve


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.0.1/admin",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://interno.exemplo/",
        "http://misto.exemplo/",
        "http://user:senha@exemplo.com/",
        "file:///etc/passwd",
        "http://nao-existe.exemplo/",
        "http://exemplo.com:99999/",
    ],
)
async def test_guard_blocks_internal_and_odd_addresses(url: str) -> None:
    guard = DnsUrlGuard(
        _resolver(
            {
                "localhost": ["127.0.0.1"],
                "interno.exemplo": ["172.20.0.3"],
                # Um único IP interno basta para bloquear
                "misto.exemplo": ["93.184.215.14", "10.0.0.1"],
                "exemplo.com": ["93.184.215.14"],
            }
        )
    )
    with pytest.raises(BlockedUrlError):
        await guard.ensure_public(url)


async def test_guard_allows_public_sites() -> None:
    guard = DnsUrlGuard(_resolver({"exemplo.com.br": ["93.184.215.14", "2606:2800:21f::1"]}))
    await guard.ensure_public("https://exemplo.com.br/noticia?id=1")
    await guard.ensure_public("http://93.184.215.14:8080/")


async def test_credits_client_maps_payment_answers() -> None:
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        credits = HttpCredits(client, "http://payment.test", TOKEN)
        debit = mock.post("http://payment.test/internal/credits/debit")

        debit.respond(200, json={})
        await credits.debit(
            tenant_id=10**15 + 3,
            actor_user_id=7,
            amount=1,
            reference_id="c1",
            notify_email="a@x.com",
        )
        sent = json.loads(debit.calls.last.request.content)
        assert sent == {
            "tenant_id": 10**15 + 3,
            "actor_user_id": 7,
            "amount": 1,
            "reference_id": "c1",
            "notify_email": "a@x.com",
        }
        assert debit.calls.last.request.headers["X-Internal-Token"] == TOKEN.get_secret_value()

        debit.respond(402, json={"detail": {"code": "insufficient_credits"}})
        with pytest.raises(InsufficientCreditsError):
            await credits.debit(
                tenant_id=7, actor_user_id=7, amount=1, reference_id="c2", notify_email=None
            )
        debit.respond(500)
        with pytest.raises(DependencyUnavailableError):
            await credits.debit(
                tenant_id=7, actor_user_id=7, amount=1, reference_id="c3", notify_email=None
            )
        debit.mock(side_effect=httpx.ConnectError("fora"))
        with pytest.raises(DependencyUnavailableError):
            await credits.debit(
                tenant_id=7, actor_user_id=7, amount=1, reference_id="c4", notify_email=None
            )

        refund = mock.post("http://payment.test/internal/credits/refund")
        refund.respond(200, json={})
        assert await credits.refund(tenant_id=10**15 + 3, reference_id="c1") is True
        assert json.loads(refund.calls.last.request.content) == {
            "tenant_id": 10**15 + 3,
            "reference_id": "c1",
        }
        refund.respond(404)
        assert await credits.refund(tenant_id=7, reference_id="c9") is False
        refund.respond(503)
        assert await credits.refund(tenant_id=7, reference_id="c1") is False
        refund.mock(side_effect=httpx.ConnectError("fora"))
        assert await credits.refund(tenant_id=7, reference_id="c1") is False


def _capture() -> Capture:
    return Capture(
        id=uuid.uuid4(),
        user_id=7,
        type=CaptureType.SCREENSHOT,
        title="Post",
        url="https://exemplo.com.br/",
        notes=None,
        status=CaptureStatus.STORING,
        credits_charged=1,
        evidence_id=None,
        manifest_sha256=None,
        error_code=None,
        attempts=1,
        requested_at=AT,
        started_at=AT,
        finished_at=None,
    )


async def test_evidence_store_sends_multipart_with_metadata(tmp_path: Path) -> None:
    shot = tmp_path / "screenshot.png"
    shot.write_bytes(b"\x89PNG")
    result = CaptureResult(
        files=[CapturedFile(kind="screenshot", content_type="image/png", path=shot)],
        user_agent="UA",
        egress_ip="203.0.113.20",
        started_at=AT,
        finished_at=AT,
    )
    capture = _capture()
    evidence_id = uuid.uuid4()
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        route = mock.post("http://storage.test/internal/evidences").respond(
            201, json={"evidence_id": str(evidence_id), "manifest_sha256": "ab" * 32}
        )
        store = HttpEvidenceStore(client, "http://storage.test", TOKEN)

        stored = await store.store(capture, result)

        body = route.calls.last.request.content
        assert b'name="metadata"' in body
        assert f'"capture_id": "{capture.id}"'.encode() in body
        assert b'"title": "Post"' in body
        assert b'name="screenshot"; filename="screenshot.png"' in body
        assert b"\x89PNG" in body
        assert stored.evidence_id == evidence_id

        route.respond(503)
        with pytest.raises(DependencyUnavailableError):
            await store.store(capture, result)
        route.mock(side_effect=httpx.ConnectError("fora"))
        with pytest.raises(DependencyUnavailableError):
            await store.store(capture, result)


class _FakeArq:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[Any, ...]] = []

    async def enqueue_job(self, *args: Any, **kwargs: Any) -> None:
        if self.error:
            raise self.error
        self.calls.append((args, kwargs))


async def test_arq_queue_uses_the_capture_id_as_job_id() -> None:
    redis = _FakeArq()
    capture_id = uuid.uuid4()

    await ArqCaptureQueue(redis).enqueue(  # type: ignore[arg-type]
        capture_id, tenant_id=10**15 + 3, notify_email="a@x.com"
    )

    assert redis.calls == [
        (
            (JOB_FUNCTION, str(capture_id), "a@x.com", 10**15 + 3),
            {"_job_id": f"capture:{capture_id}", "_queue_name": QUEUE_NAME},
        )
    ]
    down = ArqCaptureQueue(_FakeArq(RedisConnectionError("fora")))  # type: ignore[arg-type]
    with pytest.raises(DependencyUnavailableError):
        await down.enqueue(capture_id, tenant_id=7, notify_email=None)


async def test_worker_job_maps_retry_later_to_arq_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    class FakeProcess:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def execute(self, capture_id: uuid.UUID, **kwargs: Any) -> None:
            calls.append({"capture_id": capture_id, **kwargs})
            if kwargs["attempt"] == 1:
                raise captures.RetryLater("capture_failed")

    class FakeDb:
        async def session(self) -> Any:
            yield None

    monkeypatch.setattr(worker, "ProcessCapture", FakeProcess)
    ctx: dict[str, Any] = {
        "db": FakeDb(),
        "registry": None,
        "store": None,
        "credits": None,
        "guard": None,
        "notifier": None,
        "audit": None,
        "job_try": 1,
    }
    capture_id = uuid.uuid4()

    with pytest.raises(Retry):
        await worker.process_capture(ctx, str(capture_id), "a@x.com")
    ctx["job_try"] = 2
    await worker.process_capture(ctx, str(capture_id), None, 10**15 + 3)

    assert [c["attempt"] for c in calls] == [1, 2]
    assert calls[0]["max_tries"] == 2
    # Job antigo (sem o tenant) segue como None; o caso de uso decide o tenant pessoal
    assert [c["tenant_id"] for c in calls] == [None, 10**15 + 3]
    assert worker.WorkerSettings.queue_name == QUEUE_NAME
