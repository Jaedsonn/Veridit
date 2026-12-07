"""S3ObjectStore contra o MinIO do projeto, com o bucket e o usuário do init.sh (#26)

Roda com `make storage-test-s3`: o envio em partes vira uma versão com Object Lock, o abort
não deixa objeto e o storage-svc não consegue apagar o que gravou.
"""

import hashlib
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError

from storage_service.adapters.s3_store import S3ObjectStore, s3_client
from storage_service.config import MIB

pytestmark = pytest.mark.minio

ENDPOINT = os.environ.get("STORAGE_TEST_S3_ENDPOINT", "http://127.0.0.1:9100")
ACCESS_KEY = os.environ.get("STORAGE_S3_ACCESS_KEY", "storage-svc")
SECRET_KEY = os.environ.get("STORAGE_S3_SECRET_KEY", "teste-storage-senha")
BUCKET = "evidences"


@pytest.fixture
async def client() -> AsyncIterator[object]:
    async with s3_client(
        endpoint=ENDPOINT, region="us-east-1", access_key=ACCESS_KEY, secret_key=SECRET_KEY
    ) as c:
        yield c


async def test_multipart_upload_becomes_a_locked_version(client: object) -> None:
    store = S3ObjectStore(client, BUCKET)  # type: ignore[arg-type]
    key = f"teste/{uuid.uuid4()}/video.webm"
    parts = [b"a" * (5 * MIB), b"b" * 1234]

    upload = await store.start_upload(key, "video/webm")
    for part in parts:
        await upload.upload_part(part)
    stored = await upload.complete()

    assert stored.version_id
    now = datetime.now(UTC)
    assert now < stored.retain_until <= now + timedelta(days=1, minutes=1)
    res = await client.get_object(  # type: ignore[attr-defined]
        Bucket=BUCKET, Key=key, VersionId=stored.version_id
    )
    async with res["Body"] as body:
        data = await body.read()
    assert hashlib.sha256(data).digest() == hashlib.sha256(b"".join(parts)).digest()
    assert res["ContentType"] == "video/webm"
    assert res["ObjectLockMode"] == "COMPLIANCE"

    with pytest.raises(ClientError):
        await client.delete_object(  # type: ignore[attr-defined]
            Bucket=BUCKET, Key=key, VersionId=stored.version_id
        )


async def test_read_returns_exactly_the_recorded_version(client: object) -> None:
    store = S3ObjectStore(client, BUCKET)  # type: ignore[arg-type]
    key = f"teste/{uuid.uuid4()}/html.html"
    first = await store.put(key, b"<p>original</p>", "text/html")
    # Mesma chave de novo: versão nova, e a antiga continua lá (Object Lock)
    await store.put(key, b"<p>outra</p>", "text/html")

    data = b"".join([chunk async for chunk in store.read(key, first.version_id)])

    assert data == b"<p>original</p>"


async def test_put_returns_version_and_retention(client: object) -> None:
    store = S3ObjectStore(client, BUCKET)  # type: ignore[arg-type]
    stored = await store.put(f"teste/{uuid.uuid4()}/manifest.json", b"{}", "application/json")
    assert stored.version_id
    assert stored.retain_until > datetime.now(UTC)


async def test_abort_leaves_no_object(client: object) -> None:
    store = S3ObjectStore(client, BUCKET)  # type: ignore[arg-type]
    key = f"teste/{uuid.uuid4()}/html.html"

    upload = await store.start_upload(key, "text/html")
    await upload.upload_part(b"<p>descartado</p>")
    await upload.abort()

    with pytest.raises(ClientError) as exc:
        await client.head_object(Bucket=BUCKET, Key=key)  # type: ignore[attr-defined]
    assert exc.value.response["Error"]["Code"] in {"404", "NoSuchKey"}
