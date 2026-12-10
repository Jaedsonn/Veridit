"""Repositório SQLAlchemy das provas"""

import base64
import uuid
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from storage_service.domain import (
    Evidence,
    EvidenceKind,
    EvidencePage,
    HashMatch,
    InvalidEvidenceError,
    StoredFile,
)
from storage_service.models import EVIDENCE_CAPTURE_UNIQUE, EvidenceFileRecord, EvidenceRecord
from storage_service.ports import DuplicateEvidenceError

MYSQL_DUPLICATE_ENTRY: Final = 1062


def _is_duplicate_capture(exc: IntegrityError) -> bool:
    """Só a UNIQUE de (tenant_id, capture_id) é repetição; outra violação é bug e sobe"""
    args: tuple[object, ...] = getattr(exc.orig, "args", ())
    if len(args) >= 2 and args[0] == MYSQL_DUPLICATE_ENTRY:
        return EVIDENCE_CAPTURE_UNIQUE in str(args[1])
    return "evidences.tenant_id, evidences.capture_id" in str(exc.orig)


class SqlAlchemyEvidenceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def exists_for_capture(self, tenant_id: int, capture_id: uuid.UUID) -> bool:
        stmt = select(
            exists().where(
                EvidenceRecord.tenant_id == tenant_id, EvidenceRecord.capture_id == capture_id
            )
        )
        return bool(await self._session.scalar(stmt))

    async def get_receipt(
        self, tenant_id: int, capture_id: uuid.UUID
    ) -> tuple[uuid.UUID, str] | None:
        stmt = select(EvidenceRecord.id, EvidenceRecord.manifest_sha256).where(
            EvidenceRecord.tenant_id == tenant_id, EvidenceRecord.capture_id == capture_id
        )
        row = (await self._session.execute(stmt)).one_or_none()
        return (row.id, row.manifest_sha256) if row is not None else None

    async def save(self, evidence: Evidence) -> None:
        self._session.add(
            EvidenceRecord(
                id=evidence.id,
                capture_id=evidence.capture_id,
                tenant_id=evidence.tenant_id,
                created_by_user_id=evidence.created_by_user_id,
                manifest_sha256=evidence.manifest_sha256,
                retention_until=evidence.retention_until,
                created_at=evidence.created_at,
                title=evidence.title,
                capture_source=evidence.capture_source,
                url=evidence.url,
                started_at=evidence.started_at,
                finished_at=evidence.finished_at,
            )
        )
        # O pai primeiro: sem FK nem relationship, a ordem vem do flush explícito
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

    async def get(self, tenant_id: int, evidence_id: uuid.UUID) -> Evidence | None:
        record = await self._session.get(EvidenceRecord, (tenant_id, evidence_id))
        if record is None:
            return None
        return (await self._with_files([record]))[0]

    async def list_for_tenant(
        self, tenant_id: int, *, cursor: str | None, kind: EvidenceKind | None, limit: int
    ) -> EvidencePage:
        stmt = (
            select(EvidenceRecord)
            .where(EvidenceRecord.tenant_id == tenant_id)
            .order_by(EvidenceRecord.created_at.desc(), EvidenceRecord.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            created_at, last_id = _decode_cursor(cursor)
            stmt = stmt.where(
                or_(
                    EvidenceRecord.created_at < created_at,
                    and_(EvidenceRecord.created_at == created_at, EvidenceRecord.id < last_id),
                )
            )
        if kind is not None:
            stmt = stmt.where(
                exists().where(
                    EvidenceFileRecord.evidence_id == EvidenceRecord.id,
                    EvidenceFileRecord.kind == kind,
                )
            )
        records = list(await self._session.scalars(stmt))
        page = records[:limit]
        next_cursor = _encode_cursor(page[-1]) if len(records) > limit else None
        return EvidencePage(items=await self._with_files(page), next_cursor=next_cursor)

    async def find_by_sha256(self, sha256: str) -> HashMatch | None:
        stmt = (
            select(EvidenceFileRecord.kind, EvidenceFileRecord.created_at)
            .where(EvidenceFileRecord.sha256 == sha256)
            .order_by(EvidenceFileRecord.created_at, EvidenceFileRecord.id)
            .limit(1)
        )
        row = (await self._session.execute(stmt)).first()
        return HashMatch(registered_at=row.created_at, kind=row.kind) if row else None

    async def _with_files(self, records: list[EvidenceRecord]) -> list[Evidence]:
        if not records:
            return []
        files: dict[uuid.UUID, list[StoredFile]] = {r.id: [] for r in records}
        stmt = (
            select(EvidenceFileRecord)
            .where(EvidenceFileRecord.evidence_id.in_(list(files)))
            .order_by(EvidenceFileRecord.id)
        )
        for f in await self._session.scalars(stmt):
            files[f.evidence_id].append(
                StoredFile(
                    kind=f.kind,
                    object_key=f.object_key,
                    version_id=f.version_id,
                    sha256=f.sha256,
                    size_bytes=f.size_bytes,
                    content_type=f.content_type,
                )
            )
        return [
            Evidence(
                id=r.id,
                capture_id=r.capture_id,
                tenant_id=r.tenant_id,
                created_by_user_id=r.created_by_user_id,
                manifest_sha256=r.manifest_sha256,
                retention_until=r.retention_until,
                files=tuple(files[r.id]),
                created_at=r.created_at,
                url=r.url,
                started_at=r.started_at,
                finished_at=r.finished_at,
                title=r.title,
                capture_source=r.capture_source,
            )
            for r in records
        ]


def _encode_cursor(record: EvidenceRecord) -> str:
    raw = f"{record.created_at.astimezone(UTC).isoformat()}|{record.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        created_at, last_id = raw.split("|")
        moment = datetime.fromisoformat(created_at)
        if moment.tzinfo is None:
            raise ValueError
        return moment, uuid.UUID(last_id)
    except (ValueError, UnicodeDecodeError):
        raise InvalidEvidenceError("Cursor inválido.") from None
