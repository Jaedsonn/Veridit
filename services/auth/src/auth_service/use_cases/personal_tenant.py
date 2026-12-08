"""Tenant pessoal da sessão (#103): lido no login e no refresh, reparado se faltar

Módulo próprio porque o `SessionIssuer` (`use_cases/mfa.py`) e o `RefreshSession`
(`use_cases/authenticate_user.py`) usam a mesma regra, e `authenticate_user` já importa `mfa`.
"""

from datetime import datetime

from auth_service.domain.entities import RequestContext
from auth_service.ports import OrganizationRepository
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.logging import get_logger

log = get_logger(__name__)


async def personal_tenant(
    orgs: OrganizationRepository,
    audit: AuditLogger,
    user_id: int,
    now: datetime,
    ctx: RequestContext,
) -> int:
    """Tenant pessoal do usuário, reparado se faltar (r2): cadastro feito pelo código antigo na
    janela do deploy da 0010. O id é determinístico (`user_id`), então o reparo não esconde dado"""
    tenant_id, repaired = await orgs.ensure_personal_tenant(user_id=user_id, now=now)
    if repaired:
        log.warning("personal_tenant_repaired", user_id=user_id, tenant_id=tenant_id)
        await audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.tenant.personal_repaired",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user_id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="tenant",
                resource_id=str(tenant_id),
            )
        )
    return tenant_id
