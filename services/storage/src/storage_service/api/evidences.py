"""POST /internal/evidences (#27): só a captura chama; não existe rota no gateway"""

import uuid

from fastapi import Request, status
from pydantic import BaseModel

from storage_service.adapters.sqlalchemy_repo import SqlAlchemyEvidenceRepository
from storage_service.api.multipart import store_from_multipart
from storage_service.dependencies import SessionDep, StoreEvidenceDep
from storage_service.domain import EvidenceNotFoundError
from storage_service.schemas import EvidenceOut
from veriditi_common.security import internal_router

router = internal_router(tags=["evidences"])


@router.post(
    "/evidences",
    status_code=status.HTTP_201_CREATED,
    response_model=EvidenceOut,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"multipart/form-data": {"schema": {"type": "object"}}},
        }
    },
)
async def store_evidence(request: Request, use_case: StoreEvidenceDep) -> EvidenceOut:
    """multipart/form-data: `metadata` (JSON) e depois `screenshot`, `video` e/ou `html`

    422 hash_mismatch quando o `X-Content-SHA256` de uma parte não confere (nada é gravado),
    409 evidence_exists para captura que já tem prova e 413 file_too_large.
    """
    evidence = await store_from_multipart(
        request.stream(), request.headers.get("content-type"), use_case.start
    )
    return EvidenceOut.of(evidence)


class CaptureReceipt(BaseModel):
    evidence_id: uuid.UUID
    manifest_sha256: str


@router.get("/evidences/by-capture/{tenant_id}/{capture_id}")
async def get_capture_receipt(
    tenant_id: int, capture_id: uuid.UUID, session: SessionDep
) -> CaptureReceipt:
    receipt = await SqlAlchemyEvidenceRepository(session).get_receipt(tenant_id, capture_id)
    if receipt is None:
        raise EvidenceNotFoundError()
    return CaptureReceipt(evidence_id=receipt[0], manifest_sha256=receipt[1])
