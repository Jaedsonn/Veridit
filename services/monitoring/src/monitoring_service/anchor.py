"""Job diário da âncora (#34): confere a cadeia e publica o hash do último evento

Fora do banco, a âncora prova o estado da trilha naquele dia: quem reescrever a trilha
inteira (recalculando os hashes) ainda diverge das âncoras já enviadas por e-mail.

Uso: `make audit-anchor` (no container do monitoring), agendado no cron. Sai com 1 quando
a cadeia está quebrada, para o cron também acusar.
"""

import asyncio
import sys
from collections.abc import Sequence

import httpx

from monitoring_service.adapters.sqlalchemy_repo import SqlAlchemyAuditEventRepository
from monitoring_service.config import get_settings
from monitoring_service.domain import ChainVerification
from monitoring_service.ports import AuditEventRepository, Clock, system_clock
from monitoring_service.use_cases.verify_chain import VerifyChain
from veriditi_common.db import Database
from veriditi_common.logging import configure_logging, get_logger
from veriditi_common.notifications import (
    HttpNotifier,
    NotificationRequest,
    NotificationTemplate,
    Notifier,
)

log = get_logger(__name__)


async def publish_anchor(
    events: AuditEventRepository,
    notifier: Notifier,
    admins: Sequence[str],
    clock: Clock = system_clock,
) -> ChainVerification:
    result = await VerifyChain(events).execute()
    now = clock()
    fields = {
        "valid": result.valid,
        "checked": result.checked,
        "last_id": result.last_id,
        "last_hash": result.last_hash,
        "broken_id": result.broken_id,
        "reason": result.reason,
    }
    if result.valid:
        log.info("audit_chain_anchor", **fields)
    else:
        log.error("audit_chain_broken", **fields)

    if not admins:
        log.warning("audit_anchor_without_admins")
    state = "ok" if result.valid else "broken"
    for index, admin in enumerate(admins):
        await notifier.send(
            NotificationRequest(
                # Um e-mail por dia, estado e destinatário: rodar de novo não repete
                idempotency_key=(
                    f"audit_anchor:{now:%Y%m%d}:{result.last_id or 0}:{state}:{index}"
                ),
                template=NotificationTemplate.AUDIT_ANCHOR.value,
                to=admin,
                data={"checked_at": now.isoformat(), **fields},
            )
        )
    return result


async def main() -> int:
    settings = get_settings()
    configure_logging(f"{settings.service_name}-anchor", level=settings.log_level)
    db = Database(settings.database_url)
    try:
        async with httpx.AsyncClient() as http:
            notifier = HttpNotifier(http, settings.notification_url, settings.internal_token)
            async for session in db.session():
                result = await publish_anchor(
                    SqlAlchemyAuditEventRepository(session), notifier, settings.admin_emails
                )
    finally:
        await db.dispose()
    return 0 if result.valid else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
