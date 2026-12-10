"""Registro da mídia produzida na aba que a pessoa compartilhou no navegador."""

import hashlib
import json
import uuid
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from capture_service.adapters.storage_client import HttpEvidenceStore
from capture_service.dependencies import CreatorDep, SettingsDep, prices
from capture_service.domain import Capture, CaptureStatus, CaptureType, DependencyUnavailableError
from capture_service.ports import CapturedFile, CaptureResult, StoredEvidence
from veriditi_common.errors import error_body
from veriditi_common.interactive_capture import MAX_INTERACTIVE_MEDIA_BYTES, MAX_INTERACTIVE_SECONDS

router = APIRouter(prefix="/captures", tags=["captures"])
_NAMESPACE = uuid.UUID("fa989917-99a8-4def-af86-036b5b538ff2")
_FORMATS = {
    CaptureType.SCREENSHOT: ("image/png", ".png"),
    CaptureType.VIDEO: ("video/webm", ".webm"),
}


class UploadMetadata(BaseModel):
    tenant_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    actor_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    type: CaptureType
    title: str = Field(min_length=1, max_length=120)
    url: HttpUrl
    started_at: AwareDatetime
    finished_at: AwareDatetime

    @model_validator(mode="after")
    def validate_capture(self) -> "UploadMetadata":
        self.title = self.title.strip()
        duration = self.finished_at - self.started_at
        max_duration = MAX_INTERACTIVE_SECONDS if self.type is CaptureType.VIDEO else 0
        if (
            not self.title
            or self.url.username is not None
            or self.url.password is not None
            or len(str(self.url)) > 2048
            or not timedelta(0) <= duration <= timedelta(seconds=max_duration)
            or (self.type is CaptureType.VIDEO and not duration)
        ):
            raise ValueError("Dados da captura inválidos.")
        return self


def _invalid(message: str) -> HTTPException:
    return HTTPException(422, detail=error_body("invalid_interactive_capture", message)["detail"])


def _prepare_media(upload: UploadFile, metadata: UploadMetadata, path: Path) -> str:
    """Copia para arquivo temporário e calcula a identidade do envio em uma passagem."""
    if upload.size is None or not 16 <= upload.size <= MAX_INTERACTIVE_MEDIA_BYTES:
        raise _invalid("Envie um arquivo de mídia de até 16 MiB.")
    if upload.content_type != _FORMATS[metadata.type][0]:
        raise _invalid("Envie um print PNG ou uma gravação WebM.")
    header = upload.file.read(64)
    if metadata.type is CaptureType.SCREENSHOT:
        upload.file.seek(-12, 2)
        valid = (
            header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            and upload.file.read(12) == b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
        )
    else:
        valid = header.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in header
    if not valid:
        raise _invalid("Arquivo de mídia inválido.")
    upload.file.seek(0)
    digest = hashlib.sha256()
    with path.open("wb") as target:
        while chunk := upload.file.read(256 * 1024):
            digest.update(chunk)
            target.write(chunk)
    return digest.hexdigest()


@router.post("/interactive", status_code=status.HTTP_201_CREATED)
async def save_interactive_capture(
    request: Request,
    user: CreatorDep,
    settings: SettingsDep,
    key: Annotated[uuid.UUID, Header(alias="Idempotency-Key")],
) -> StoredEvidence:
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "multipart/form-data":
        raise _invalid("Envie os dados e o arquivo da captura.")
    async with request.form(max_files=1, max_fields=1, max_part_size=8192) as form:
        raw_metadata, upload = form.get("metadata"), form.get("media")
        if not isinstance(raw_metadata, str) or not isinstance(upload, UploadFile):
            raise _invalid("Envie os dados e o arquivo da captura.")
        try:
            metadata = UploadMetadata.model_validate_json(raw_metadata)
        except (ValidationError, OverflowError):
            raise _invalid("Confira o título, o endereço e o horário da captura.") from None
        if metadata.tenant_id != str(user.tenant_id) or metadata.actor_id != str(user.id):
            raise HTTPException(
                409,
                detail={
                    "code": "capture_tenant_changed",
                    "message": "Volte à conta usada para iniciar esta captura antes de salvar.",
                },
            )

        content_type, suffix = _FORMATS[metadata.type]
        with TemporaryDirectory(prefix="veridit-interactive-") as directory:
            path = Path(directory) / f"{metadata.type.value}{suffix}"
            digest = await run_in_threadpool(_prepare_media, upload, metadata, path)
            state = request.app.state
            moment = state.clock()
            # Escopo por conta, autor e conteúdo. O reenvio dos mesmos bytes reutiliza a
            # referência do débito e a UNIQUE por captura do storage, inclusive entre réplicas.
            identity = json.dumps(
                [user.tenant_id, user.id, str(key), digest, metadata.model_dump(mode="json")],
                sort_keys=True,
                separators=(",", ":"),
            )
            capture = Capture(
                id=uuid.uuid5(_NAMESPACE, identity),
                tenant_id=user.tenant_id,
                created_by_user_id=user.id,
                type=metadata.type,
                title=metadata.title,
                url=str(metadata.url),
                notes=None,
                status=CaptureStatus.STORING,
                credits_charged=prices(settings)[metadata.type],
                evidence_id=None,
                manifest_sha256=None,
                error_code=None,
                attempts=0,
                requested_at=moment,
                started_at=None,
                finished_at=None,
            )
            store = HttpEvidenceStore(state.http, settings.storage_url, settings.internal_token)
            existing = await store.find(capture)
            if existing is not None:
                return existing
            await state.credits.debit(
                tenant_id=user.tenant_id,
                actor_user_id=user.id,
                amount=capture.credits_charged,
                reference_id=str(capture.id),
                notify_email=user.email,
            )
            result = CaptureResult(
                files=[CapturedFile(metadata.type.value, content_type, path)],
                user_agent=request.headers.get("user-agent", "Desconhecido")[:512]
                or "Desconhecido",
                egress_ip=None,
                started_at=metadata.started_at,
                finished_at=metadata.finished_at,
                interactive=True,
            )
            try:
                return await store.store(capture, result)
            except DependencyUnavailableError:
                # A gravação pode ter sido concluída mesmo se a resposta se perdeu. Um estorno
                # aqui poderia liberar uma prova sem cobrança. O mesmo envio pode ser retomado.
                try:
                    existing = await store.find(capture)
                except DependencyUnavailableError:
                    existing = None
                if existing is not None:
                    return existing
                raise HTTPException(
                    503,
                    detail={
                        "code": "interactive_storage_unconfirmed",
                        "message": (
                            "O armazenamento não foi confirmado. Tente salvar esta mesma "
                            "mídia novamente para reaproveitar o débito."
                        ),
                    },
                ) from None
