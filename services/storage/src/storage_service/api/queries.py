"""Consulta das provas pelo dono (#28, RF16) e verificação pública por hash (RF17)

Pelo gateway: /api/evidences/* exige sessão e a permissão `evidence:view` no tenant ativo
(X-Tenant-Id, #109) e /api/verify é público. Toda entrega de arquivo passa antes pela
conferência do SHA-256.
"""

import uuid
from collections.abc import Iterator
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response, StreamingResponse
from pydantic import ValidationError
from starlette.background import BackgroundTask

from storage_service.dependencies import EvidenceQueriesDep, SettingsDep, VerifyHashDep
from storage_service.domain import (
    EvidenceKind,
    FileTooLargeError,
    InvalidEvidenceError,
    UnsupportedMediaTypeError,
)
from storage_service.ports import Hasher
from storage_service.schemas import (
    EvidenceDetailOut,
    EvidencePageOut,
    EvidenceSummaryOut,
    TimelineEventOut,
    VerifyIn,
    VerifyOut,
)
from storage_service.use_cases.query import Actor, VerifiedFile
from veriditi_common.middleware import client_ip
from veriditi_common.security import CurrentUser, InternalTokenDep, require_permission
from veriditi_common.tenancy import Permission

CHUNK: Final = 1024 * 1024

router = APIRouter(prefix="/evidences", tags=["evidences"])
verify_router = APIRouter(tags=["verify"])


# Permissão, nunca papel (ADR-026): 401 sem sessão ou tenant, 403 sem a permissão
ViewerDep = Annotated[CurrentUser, Depends(require_permission(Permission.EVIDENCE_VIEW))]


def _actor(request: Request, user: CurrentUser) -> Actor:
    return Actor(user_id=user.id, tenant_id=user.tenant_id, ip=client_ip(request), email=user.email)


def _stream(verified: VerifiedFile, content_type: str) -> StreamingResponse:
    def chunks() -> Iterator[bytes]:
        while chunk := verified.content.read(CHUNK):
            yield chunk

    headers = {"Content-Disposition": f'attachment; filename="{verified.filename}"'}
    if verified.file is not None:
        headers["X-Content-SHA256"] = verified.file.sha256
        headers["Content-Length"] = str(verified.file.size_bytes)
    headers["Cache-Control"] = "private, no-store"
    return StreamingResponse(
        chunks(),
        media_type=content_type,
        headers=headers,
        background=BackgroundTask(verified.close),
    )


@router.get("", response_model=EvidencePageOut)
async def list_evidences(
    request: Request,
    user: ViewerDep,
    queries: EvidenceQueriesDep,
    cursor: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    kind: Annotated[EvidenceKind | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EvidencePageOut:
    """As provas do tenant ativo, de qualquer membro, mais recentes primeiro (REQ12, RF26)"""
    page = await queries.list_for_tenant(
        _actor(request, user), cursor=cursor, kind=kind, limit=limit
    )
    return EvidencePageOut(
        items=[EvidenceSummaryOut.of(e) for e in page.items], next_cursor=page.next_cursor
    )


@router.get("/{evidence_id}", response_model=EvidenceDetailOut)
async def get_evidence(
    evidence_id: uuid.UUID, request: Request, user: ViewerDep, queries: EvidenceQueriesDep
) -> EvidenceDetailOut:
    """404 evidence_not_found também para a prova de outro tenant (anti-IDOR)"""
    evidence = await queries.get(_actor(request, user), evidence_id)
    mine = evidence.created_by_user_id == user.id
    return EvidenceDetailOut.detail(evidence, owner_email=user.email if mine else None)


@router.get("/{evidence_id}/download")
async def download_file(
    evidence_id: uuid.UUID,
    request: Request,
    user: ViewerDep,
    queries: EvidenceQueriesDep,
    file: Annotated[EvidenceKind, Query()],
) -> StreamingResponse:
    """409 integrity_violation quando o hash lido não confere: nada é entregue"""
    verified = await queries.download(_actor(request, user), evidence_id, file)
    assert verified.file is not None
    return _stream(verified, verified.file.content_type)


@router.get("/{evidence_id}/package")
async def download_package(
    evidence_id: uuid.UUID, request: Request, user: ViewerDep, queries: EvidenceQueriesDep
) -> StreamingResponse:
    """.zip com os arquivos conferidos, manifest.json, README.txt e linha-do-tempo.json"""
    verified = await queries.package(_actor(request, user), evidence_id)
    return _stream(verified, "application/zip")


@router.get("/{evidence_id}/report")
async def download_report(
    evidence_id: uuid.UUID, request: Request, user: ViewerDep, queries: EvidenceQueriesDep
) -> Response:
    report = await queries.report(_actor(request, user), evidence_id)
    return Response(
        report.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="veriditi-{evidence_id}-relatorio.pdf"',
            "X-Content-SHA256": report.sha256,
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{evidence_id}/audit", response_model=list[TimelineEventOut])
async def evidence_timeline(
    evidence_id: uuid.UUID, request: Request, user: ViewerDep, queries: EvidenceQueriesDep
) -> list[TimelineEventOut]:
    """Linha do tempo da prova (#34): pedido, armazenamento, visualizações e downloads"""
    events = await queries.timeline(_actor(request, user), evidence_id)
    return [
        TimelineEventOut(
            occurred_at=e.occurred_at, service=e.service, action=e.action, outcome=e.outcome
        )
        for e in events
    ]


async def _hash_body(request: Request, hasher: Hasher, max_bytes: int) -> str:
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > max_bytes:
            raise FileTooLargeError("Arquivo acima de 200 MB.")
        hasher.update(chunk)
    if size == 0:
        raise InvalidEvidenceError("Envie o arquivo ou o hash.")
    return hasher.hexdigest()


@verify_router.post("/verify", response_model=VerifyOut, response_model_exclude_none=True)
async def verify(
    request: Request, _token: InternalTokenDep, use_case: VerifyHashDep, settings: SettingsDep
) -> VerifyOut:
    """Público pelo gateway. JSON `{"sha256": ...}` ou o próprio arquivo em
    application/octet-stream (até 200 MB), cujo hash é calculado aqui em streaming
    """
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media == "application/json":
        try:
            sha256 = VerifyIn.model_validate_json(await request.body()).sha256
        except ValidationError as exc:
            raise RequestValidationError(
                [{**e, "loc": ("body", *e["loc"])} for e in exc.errors(include_input=False)]
            ) from None
        method = "hash"
    elif media == "application/octet-stream":
        sha256 = await _hash_body(request, use_case.hasher(), settings.max_verify_file_bytes)
        method = "file"
    else:
        raise UnsupportedMediaTypeError("Envie JSON com o sha256 ou o arquivo (octet-stream).")
    result = await use_case.execute(sha256, method=method, ip=client_ip(request))
    if not result.found or result.match is None:
        return VerifyOut(found=False)
    return VerifyOut(found=True, registered_at=result.match.registered_at, kind=result.match.kind)
