"""Encadeamento de hash da trilha de auditoria (#34, ADR-001)

hash = SHA-256(prev_hash || json_canônico(evento)). Alterar ou apagar um evento muda o hash
dele (ou some com ele), e o prev_hash do seguinte deixa de bater: a verificação aponta o
primeiro id quebrado. O 1º evento encadeia no GENESIS.

O JSON canônico usa os valores como voltam do banco: datas em UTC com microssegundos e os
números com ponto flutuante em 15 dígitos significativos, porque o JSON do MySQL devolve o
double com 16 e uma cadeia sã não pode quebrar por arredondamento.

`tenant_id` (#110) entra no JSON SOMENTE quando não é nulo: a chave é omitida quando nulo. Assim
os eventos gravados antes da coluna (e os sem tenant) mantêm o mesmo JSON, e portanto o mesmo
hash, e continuam verificando; já colocar, tirar ou trocar o tenant de um evento muda o JSON e
quebra o hash dele. (Gravar `"tenant_id": null` mudaria o hash de toda a trilha antiga.)
"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

GENESIS: Final = "0" * 64


def _instant(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _stable(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, int | str):
        return value
    if isinstance(value, float):
        return float(format(value, ".15g"))
    if isinstance(value, dict):
        return {str(k): _stable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_stable(v) for v in value]
    raise TypeError(f"tipo fora do JSON da auditoria: {type(value).__name__}")


def canonical_event(
    *,
    event_id: UUID,
    occurred_at: datetime,
    received_at: datetime,
    service: str,
    action: str,
    outcome: str,
    actor_id: int | None,
    actor_ip: str | None,
    request_id: UUID | None,
    resource_type: str | None,
    resource_id: str | None,
    metadata: dict[str, Any] | None,
    tenant_id: int | None = None,
) -> bytes:
    """Sem o id: ele só existe depois do INSERT, e a ordem já fica presa pelo prev_hash"""
    document: dict[str, Any] = {
        "event_id": str(event_id),
        "occurred_at": _instant(occurred_at),
        "received_at": _instant(received_at),
        "service": service,
        "action": action,
        "outcome": outcome,
        "actor_id": actor_id,
        "actor_ip": actor_ip,
        "request_id": str(request_id) if request_id is not None else None,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "metadata": _stable(metadata or {}),
    }
    if tenant_id is not None:
        document["tenant_id"] = tenant_id
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def chain_hash(prev_hash: str, canonical: bytes) -> str:
    return hashlib.sha256(prev_hash.encode() + canonical).hexdigest()
