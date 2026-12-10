"""Consumo do stream de auditoria (ADR-031): o mesmo caso de uso do `POST /internal/events`"""

from typing import Final

from pydantic import ValidationError

from monitoring_service.adapters.sqlalchemy_repo import SqlAlchemyAuditEventRepository
from monitoring_service.ports import Clock
from monitoring_service.schemas import AuditEventIn
from monitoring_service.use_cases.ingest_event import IngestAuditEvent
from veriditi_common.db import Database
from veriditi_common.outbox import AUDIT_STREAM
from veriditi_common.streams import Handler, PoisonMessageError, StreamConsumer

GROUP: Final = "monitoring"


def audit_handler(db: Database, clock: Clock) -> Handler:
    """Evento já visto (mesmo `event_id`) volta sem erro: o `XACK` vem do mesmo jeito"""

    async def handle(payload: str) -> None:
        try:
            event = AuditEventIn.model_validate_json(payload)
        except ValidationError as exc:
            # Sem os valores: o metadata pode trazer dado pessoal
            raise PoisonMessageError(f"evento inválido ({exc.error_count()} erros)") from None
        async with db.session_factory() as session:
            await IngestAuditEvent(SqlAlchemyAuditEventRepository(session), clock).execute(event)

    return handle


def build_audit_consumer(
    redis: object, db: Database, clock: Clock, *, consumer: str, **options: int
) -> StreamConsumer:
    return StreamConsumer(
        redis,
        stream=AUDIT_STREAM,
        group=GROUP,
        consumer=consumer,
        handler=audit_handler(db, clock),
        **options,
    )
