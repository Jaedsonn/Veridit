"""ObjectStore sobre a API S3 do MinIO (#26) com aiobotocore

O bucket tem Object Lock COMPLIANCE com retenção padrão: o storage-svc não pode definir
retenção (a policy nega PutObjectRetention), então a data vem do HEAD da versão gravada.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Final

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session
from botocore.exceptions import BotoCoreError, ClientError

from storage_service.domain import ObjectStoreUnavailableError
from storage_service.ports import StoredObject

if TYPE_CHECKING:
    from types_aiobotocore_s3 import S3Client
    from types_aiobotocore_s3.type_defs import CompletedPartTypeDef


class S3MultipartUpload:
    def __init__(self, client: "S3Client", bucket: str, key: str, upload_id: str) -> None:
        self._client = client
        self._bucket = bucket
        self._key = key
        self._upload_id = upload_id
        self._parts: list[CompletedPartTypeDef] = []

    async def upload_part(self, data: bytes) -> None:
        number = len(self._parts) + 1
        try:
            res = await self._client.upload_part(
                Bucket=self._bucket,
                Key=self._key,
                UploadId=self._upload_id,
                PartNumber=number,
                Body=data,
            )
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreUnavailableError() from exc
        self._parts.append({"ETag": res["ETag"], "PartNumber": number})

    async def complete(self) -> StoredObject:
        try:
            res = await self._client.complete_multipart_upload(
                Bucket=self._bucket,
                Key=self._key,
                UploadId=self._upload_id,
                MultipartUpload={"Parts": self._parts},
            )
            return await _stored(self._client, self._bucket, self._key, res["VersionId"])
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreUnavailableError() from exc

    async def abort(self) -> None:
        await self._client.abort_multipart_upload(
            Bucket=self._bucket, Key=self._key, UploadId=self._upload_id
        )


async def _stored(client: "S3Client", bucket: str, key: str, version_id: str) -> StoredObject:
    head = await client.head_object(Bucket=bucket, Key=key, VersionId=version_id)
    retain_until: datetime | None = head.get("ObjectLockRetainUntilDate")
    if retain_until is None:
        # Bucket sem retenção padrão: prova sem Object Lock não pode ser aceita
        raise ObjectStoreUnavailableError("Bucket das provas sem Object Lock.")
    return StoredObject(version_id=version_id, retain_until=retain_until)


READ_CHUNK: Final = 1024 * 1024


class S3ObjectStore:
    def __init__(self, client: "S3Client", bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    async def start_upload(self, key: str, content_type: str) -> S3MultipartUpload:
        try:
            res = await self._client.create_multipart_upload(
                Bucket=self._bucket, Key=key, ContentType=content_type
            )
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreUnavailableError() from exc
        return S3MultipartUpload(self._client, self._bucket, key, res["UploadId"])

    async def read(self, key: str, version_id: str) -> AsyncIterator[bytes]:
        try:
            res = await self._client.get_object(Bucket=self._bucket, Key=key, VersionId=version_id)
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreUnavailableError() from exc
        async with res["Body"] as body:
            async for chunk in body.iter_chunks(READ_CHUNK):
                yield chunk

    async def put(self, key: str, data: bytes, content_type: str) -> StoredObject:
        try:
            res = await self._client.put_object(
                Bucket=self._bucket, Key=key, Body=data, ContentType=content_type
            )
            return await _stored(self._client, self._bucket, key, res["VersionId"])
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreUnavailableError() from exc


@asynccontextmanager
async def s3_client(
    *, endpoint: str, region: str, access_key: str, secret_key: str
) -> AsyncIterator["S3Client"]:
    config = AioConfig(
        signature_version="s3v4",
        # MinIO atende o bucket no caminho, não no subdomínio
        s3={"addressing_style": "path"},
        connect_timeout=5,
        read_timeout=60,
        retries={"max_attempts": 3, "mode": "standard"},
    )
    session = get_session()
    async with session.create_client(
        "s3",
        endpoint_url=endpoint,
        region_name=region,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=config,
    ) as client:
        yield client
