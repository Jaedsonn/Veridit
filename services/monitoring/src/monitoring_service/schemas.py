from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
)

from veriditi_common.audit import AuditEvent, AuditOutcome


class AuditEventIn(AuditEvent):
    """Sem os defaults do produtor, que quebrariam a idempotência e a correlação"""

    event_id: UUID
    occurred_at: AwareDatetime
    request_id: UUID | None
    # Nulo explícito: sem isto herdaria o tenant da requisição do próprio POST /internal/events
    tenant_id: int | None = Field(default=None, ge=1, le=2**63 - 1)


class AcceptedResponse(BaseModel):
    status: Literal["accepted"] = "accepted"


class AuditEventOut(BaseModel):
    """Sem as validações da entrada: uma regra mais estrita não esconde linhas antigas"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: UUID
    occurred_at: datetime
    received_at: datetime
    service: str
    action: str
    outcome: AuditOutcome
    tenant_id: int | None
    actor_id: int | None
    actor_ip: str | None
    request_id: UUID | None
    resource_type: str | None
    resource_id: str | None
    metadata: dict[str, JsonValue]
    prev_hash: str
    hash: str


class AuditEventsPage(BaseModel):
    items: list[AuditEventOut]
    next_cursor: int | None


class ChainVerificationOut(BaseModel):
    """`last_hash` é a âncora: publicada fora do banco, prova o estado da trilha naquele dia"""

    valid: bool
    checked: int
    last_id: int | None
    last_hash: str | None
    broken_id: int | None
    reason: Literal["prev_hash", "hash", "head"] | None


class ActivityOut(BaseModel):
    """Evento do próprio usuário sem o metadata (pode trazer detalhe interno de outro serviço)"""

    id: int
    occurred_at: datetime
    action: str
    label: str
    outcome: AuditOutcome
    ip: str | None
    resource_type: str | None
    resource_id: str | None


class TenantActivityOut(ActivityOut):
    """Trilha da organização: quem agiu vem só como id (sem e-mail nem nome), o resto é igual"""

    actor_id: int | None


class ActivityPageOut(BaseModel):
    items: list[ActivityOut]
    next_cursor: int | None


class TenantActivityPageOut(BaseModel):
    items: list[TenantActivityOut]
    next_cursor: int | None
