"""Repositório SQLAlchemy das capturas"""

import base64
import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import and_, func, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from capture_service.domain import Capture, CaptureError, CaptureStatus
from capture_service.models import IDEMPOTENCY_UNIQUE, CaptureRecord
from capture_service.ports import CapturePage, DuplicateCaptureError
from veriditi_common.db_types import UTCDateTime

MYSQL_DUPLICATE_ENTRY: Final = 1062


class InvalidCursorError(CaptureError):
    code = "invalid_cursor"
    message = "Cursor inválido."


def _is_duplicate_key(exc: IntegrityError) -> bool:
    args: tuple[object, ...] = getattr(exc.orig, "args", ())
    if len(args) >= 2 and args[0] == MYSQL_DUPLICATE_ENTRY:
        return IDEMPOTENCY_UNIQUE in str(args[1])
    return "captures.tenant_id, captures.idempotency_key" in str(exc.orig)


def _to_domain(r: CaptureRecord) -> Capture:
    return Capture(
        id=r.id,
        tenant_id=r.tenant_id,
        created_by_user_id=r.created_by_user_id,
        type=r.type,
        title=r.title,
        url=r.url,
        notes=r.notes,
        status=r.status,
        credits_charged=r.credits_charged,
        evidence_id=r.evidence_id,
        manifest_sha256=r.manifest_sha256,
        error_code=r.error_code,
        attempts=r.attempts,
        requested_at=r.requested_at,
        started_at=r.started_at,
        finished_at=r.finished_at,
        device=r.device,
        duration_seconds=r.duration_seconds,
    )


class SqlAlchemyCaptureRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, capture: Capture, *, idempotency_key: str) -> None:
        self._session.add(
            CaptureRecord(
                id=capture.id,
                tenant_id=capture.tenant_id,
                created_by_user_id=capture.created_by_user_id,
                type=capture.type,
                device=capture.device,
                duration_seconds=capture.duration_seconds,
                title=capture.title,
                url=capture.url,
                notes=capture.notes,
                status=capture.status,
                credits_charged=capture.credits_charged,
                attempts=0,
                idempotency_key=idempotency_key,
                requested_at=capture.requested_at,
            )
        )
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            if _is_duplicate_key(exc):
                raise DuplicateCaptureError() from exc
            raise

    async def get(self, tenant_id: int, capture_id: uuid.UUID) -> Capture | None:
        record = await self._session.get(
            CaptureRecord, (tenant_id, capture_id), populate_existing=True
        )
        return _to_domain(record) if record is not None else None

    async def get_any(self, capture_id: uuid.UUID) -> Capture | None:
        # ix_captures_id: uma sonda por partição (o worker não sabe o tenant de jobs antigos)
        stmt = (
            select(CaptureRecord)
            .where(CaptureRecord.id == capture_id)
            .execution_options(populate_existing=True)
        )
        record = await self._session.scalar(stmt)
        return _to_domain(record) if record is not None else None

    async def get_by_idempotency_key(self, tenant_id: int, key: str) -> Capture | None:
        stmt = select(CaptureRecord).where(
            CaptureRecord.tenant_id == tenant_id, CaptureRecord.idempotency_key == key
        )
        record = await self._session.scalar(stmt)
        return _to_domain(record) if record is not None else None

    async def list_for_tenant(
        self, tenant_id: int, *, cursor: str | None, limit: int
    ) -> CapturePage:
        stmt = (
            select(CaptureRecord)
            .where(CaptureRecord.tenant_id == tenant_id)
            .order_by(CaptureRecord.requested_at.desc(), CaptureRecord.id.desc())
            .limit(limit + 1)
        )
        if cursor is not None:
            at, last_id = _decode(cursor)
            stmt = stmt.where(
                or_(
                    CaptureRecord.requested_at < at,
                    and_(CaptureRecord.requested_at == at, CaptureRecord.id < last_id),
                )
            )
        records = list(await self._session.scalars(stmt))
        page = records[:limit]
        next_cursor = _encode(page[-1]) if len(records) > limit else None
        return CapturePage(items=[_to_domain(r) for r in page], next_cursor=next_cursor)

    async def transition(
        self,
        tenant_id: int,
        capture_id: uuid.UUID,
        *,
        from_statuses: tuple[CaptureStatus, ...],
        to: CaptureStatus,
        now: datetime,
        evidence_id: uuid.UUID | None = None,
        manifest_sha256: str | None = None,
        error_code: str | None = None,
        count_attempt: bool = False,
    ) -> bool:
        values: dict[str, Any] = {"status": to, "updated_at": now}
        if count_attempt:
            values["attempts"] = CaptureRecord.attempts + 1
        if to is CaptureStatus.PROCESSING:
            # A 1ª tentativa marca o início; as seguintes mantêm
            values["started_at"] = func.coalesce(
                CaptureRecord.started_at, literal(now, UTCDateTime())
            )
        if to.final:
            values["finished_at"] = now
        if evidence_id is not None:
            values["evidence_id"] = evidence_id
            values["manifest_sha256"] = manifest_sha256
        if error_code is not None:
            values["error_code"] = error_code
        stmt = (
            update(CaptureRecord)
            .where(
                CaptureRecord.tenant_id == tenant_id,
                CaptureRecord.id == capture_id,
                CaptureRecord.status.in_(from_statuses),
            )
            .values(**values)
        )
        result = await self._session.execute(stmt)
        await self._session.commit()
        return int(getattr(result, "rowcount", 0) or 0) == 1


def _encode(record: CaptureRecord) -> str:
    raw = f"{record.requested_at.isoformat()}|{record.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        at, last_id = raw.split("|")
        moment = datetime.fromisoformat(at)
        if moment.tzinfo is None:
            raise ValueError
        return moment, uuid.UUID(last_id)
    except (ValueError, UnicodeDecodeError):
        raise InvalidCursorError() from None
