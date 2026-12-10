import base64
import json
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from veriditi_common.tenancy import ORG_TENANT_ID_FLOOR

from .conftest import START, FakeCredits, FakeQueue, gateway_headers

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII="
)
TENANT_ID = ORG_TENANT_ID_FLOOR + 42
OTHER_TENANT_ID = ORG_TENANT_ID_FLOOR + 99
METADATA = {
    "tenant_id": str(TENANT_ID),
    "actor_id": "10",
    "type": "screenshot",
    "url": "https://example.com/area",
    "title": "Print interativo",
    "started_at": START.isoformat(),
    "finished_at": START.isoformat(),
}


@pytest.fixture
async def storage(app: FastAPI) -> AsyncIterator[list[bytes]]:
    receipts: dict[str, dict[str, str]] = {}
    received: list[bytes] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            identity = request.url.path.rsplit("/", 1)[1]
            receipt = receipts.get(identity)
            return httpx.Response(200, json=receipt) if receipt else httpx.Response(404)
        body = await request.aread()
        received.append(body)
        metadata = json.loads(next(line for line in body.splitlines() if line.startswith(b"{")))
        assert metadata["tenant_id"] == TENANT_ID
        assert metadata["created_by_user_id"] == 10
        assert metadata["capture_source"] == "interactive"
        assert metadata["egress_ip"] is None
        assert "device" not in metadata["details"]
        assert PNG in body
        receipt = {"evidence_id": str(uuid.uuid4()), "manifest_sha256": "29" * 32}
        receipts[metadata["capture_id"]] = receipt
        # O armazenamento concluiu, mas a primeira resposta se perdeu.
        raise httpx.ReadTimeout("lost response")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        original = app.state.http
        app.state.http = http
        try:
            yield received
        finally:
            app.state.http = original


def upload(
    client: httpx.AsyncClient, key: str, *, media: bytes = PNG, active_tenant: int = TENANT_ID
):
    headers = gateway_headers(10, **{"X-Tenant-Id": str(active_tenant), "Idempotency-Key": key})
    return client.post(
        "/captures/interactive",
        headers=headers,
        data={"metadata": json.dumps(METADATA)},
        files={"media": ("print.png", media, "image/png")},
    )


async def test_lost_storage_response_reuses_receipt_and_debit(
    client: httpx.AsyncClient, credits: FakeCredits, queue: FakeQueue, storage: list[bytes]
) -> None:
    key = str(uuid.uuid4())
    first = await upload(client, key)
    second = await upload(client, key)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert len(storage) == 1
    assert credits.balance == 9
    assert list(credits.debit_tenants.values()) == [TENANT_ID]
    assert not queue.jobs


@pytest.mark.parametrize(
    ("media", "tenant", "status"), [(b"invalid", TENANT_ID, 422), (PNG, OTHER_TENANT_ID, 409)]
)
async def test_rejects_invalid_media_or_changed_tenant_before_debit(
    client: httpx.AsyncClient,
    credits: FakeCredits,
    storage: list[bytes],
    media: bytes,
    tenant: int,
    status: int,
) -> None:
    response = await upload(client, str(uuid.uuid4()), media=media, active_tenant=tenant)
    assert response.status_code == status
    assert not storage
    assert not credits.debits
