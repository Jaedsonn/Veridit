"""Repositório SQLAlchemy das provas"""

import uuid
from typing import Final

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from storage_service.domain import Evidence
from storage_service.models import EVIDENCE_CAPTURE_UNIQUE, EvidenceFileRecord, EvidenceRecord
from storage_service.ports import DuplicateEvidenceError

MYSQL_DUPLICATE_ENTRY: Final = 1062


def _is_duplicate_capture(exc: IntegrityError) -> bool:
    """Só a UNIQUE de capture_id é repetição; outra violação é bug e sobe"""
    args: tuple[object, ...] = getattr(exc.orig, "args", ())
    if len(args) >= 2 and args[0] == MYSQL_DUPLICATE_ENTRY:
        return EVIDENCE_CAPTURE_UNIQUE in str(args[1])
    return "evidences.capture_id" in str(exc.orig)


class SqlAlchemyEvidenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def exists_for_capture(self, capture_id: uuid.UUID) -> bool:
        stmt = select(exists().where(EvidenceRecord.capture_id == capture_id))
        return bool(await self._session.scalar(stmt))

    async def save(self, evidence: Evidence) -> None:
        self._session.add(
            EvidenceRecord(
                id=evidence.id,
                capture_id=evidence.capture_id,
                user_id=evidence.user_id,
                manifest_sha256=evidence.manifest_sha256,
                retention_until=evidence.retention_until,
                created_at=evidence.created_at,
            )
        )
        # O pai primeiro: sem relationship, o flush não sabe a ordem da FK
        try:
            await self._session.flush()
            self._session.add_all(
                EvidenceFileRecord(
                    evidence_id=evidence.id,
                    kind=f.kind,
                    object_key=f.object_key,
                    version_id=f.version_id,
                    sha256=f.sha256,
                    size_bytes=f.size_bytes,
                    content_type=f.content_type,
                    created_at=evidence.created_at,
                )
                for f in evidence.files
            )
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            if _is_duplicate_capture(exc):
                raise DuplicateEvidenceError() from exc
            raise
