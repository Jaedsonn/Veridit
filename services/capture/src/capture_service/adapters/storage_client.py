"""Entrega dos arquivos ao storage (#27): POST /internal/evidences em multipart"""

import json
import uuid
from contextlib import ExitStack
from datetime import UTC

import httpx
from pydantic import SecretStr

from capture_service.domain import Capture, DependencyUnavailableError
from capture_service.ports import CaptureResult, StoredEvidence
from veriditi_common.logging import get_logger
from veriditi_common.security import INTERNAL_TOKEN_HEADER

log = get_logger(__name__)


class HttpEvidenceStore:
    def __init__(self, client: httpx.AsyncClient, base_url: str, token: SecretStr) -> None:
        self._client = client
        self._url = f"{base_url.rstrip('/')}/internal/evidences"
        self._token = token

    async def find(self, capture: Capture) -> StoredEvidence | None:
        try:
            res = await self._client.get(
                f"{self._url}/by-capture/{capture.tenant_id}/{capture.id}",
                headers={INTERNAL_TOKEN_HEADER: self._token.get_secret_value()},
                timeout=5.0,
            )
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError() from exc
        if res.status_code == 404:
            return None
        if res.status_code != 200:
            raise DependencyUnavailableError()
        return self._receipt(res)

    async def store(self, capture: Capture, result: CaptureResult) -> StoredEvidence:
        metadata = {
            "capture_id": str(capture.id),
            "tenant_id": capture.tenant_id,
            "created_by_user_id": capture.created_by_user_id,
            "url": capture.url,
            "title": capture.title,
            "started_at": result.started_at.astimezone(UTC).isoformat(),
            "finished_at": result.finished_at.astimezone(UTC).isoformat(),
            "user_agent": result.user_agent,
            "egress_ip": result.egress_ip,
            "details": (
                {"device": capture.device.value, **result.details}
                if not result.interactive
                else result.details
            ),
        }
        if result.interactive:
            metadata["capture_source"] = "interactive"
        with ExitStack() as stack:
            # Arquivos abertos: o httpx envia em streaming, sem o vídeo inteiro em memória
            files = [
                (f.kind, (f.path.name, stack.enter_context(f.path.open("rb")), f.content_type))
                for f in result.files
            ]
            try:
                res = await self._client.post(
                    self._url,
                    data={"metadata": json.dumps(metadata)},
                    files=files,
                    headers={INTERNAL_TOKEN_HEADER: self._token.get_secret_value()},
                    timeout=httpx.Timeout(10.0, read=120.0, write=120.0),
                )
            except httpx.HTTPError as exc:
                raise DependencyUnavailableError() from exc
        if res.status_code != 201:
            log.error(
                "capture_store_rejected", status_code=res.status_code, capture_id=str(capture.id)
            )
            raise DependencyUnavailableError()
        return self._receipt(res)

    @staticmethod
    def _receipt(res: httpx.Response) -> StoredEvidence:
        body = res.json()
        return StoredEvidence(
            evidence_id=uuid.UUID(body["evidence_id"]), manifest_sha256=body["manifest_sha256"]
        )
