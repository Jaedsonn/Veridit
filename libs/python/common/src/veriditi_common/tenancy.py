"""Contexto de tenant, papéis e a matriz papel → permissão (ADR-026: um lugar só)

Os serviços checam permissão (`has_permission`), nunca o nome do papel: papel novo muda só a matriz
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

# Faixas disjuntas de `tenants.id` (#103 r2): pessoal tem id = user_id, abaixo do piso; organizações
# usam o AUTO_INCREMENT a partir do piso. 10^15 fica abaixo de 2^53, exato em JSON/JS
ORG_TENANT_ID_FLOOR: Final = 1_000_000_000_000_000
MAX_TENANT_ID: Final = 2**63 - 1  # BIGINT


class Role(StrEnum):
    """Papel no tenant (ADR-026, D-U1): só admin e member"""

    ADMIN = "admin"
    MEMBER = "member"


class Permission(StrEnum):
    MEMBERS_MANAGE = "members:manage"
    CREDITS_PURCHASE = "credits:purchase"
    CREDITS_VIEW = "credits:view"
    EVIDENCE_CREATE = "evidence:create"
    EVIDENCE_VIEW = "evidence:view"


ROLE_PERMISSIONS: Final[Mapping[Role, frozenset[Permission]]] = MappingProxyType(
    {
        Role.ADMIN: frozenset(Permission),
        Role.MEMBER: frozenset(
            {Permission.CREDITS_VIEW, Permission.EVIDENCE_CREATE, Permission.EVIDENCE_VIEW}
        ),
    }
)


def permissions_of(role: Role) -> frozenset[Permission]:
    return ROLE_PERMISSIONS[role]


def has_permission(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


class TenantScope(StrEnum):
    """Derivado do id; não confundir com o `TenantKind` do auth (subtipo PF/PJ)"""

    PERSONAL = "personal"
    ORGANIZATION = "organization"


@dataclass(frozen=True, slots=True)
class TenantContext:
    tenant_id: int
    role: Role

    @property
    def is_personal(self) -> bool:
        return self.tenant_id < ORG_TENANT_ID_FLOOR

    @property
    def scope(self) -> TenantScope:
        return TenantScope.PERSONAL if self.is_personal else TenantScope.ORGANIZATION

    def can(self, permission: Permission) -> bool:
        return has_permission(self.role, permission)


class InvalidTenantContext(ValueError):
    """`str(exc)` é só o motivo, sem valores: pode ir para o log"""


def personal_context(user_id: int) -> TenantContext:
    return TenantContext(tenant_id=user_id, role=Role.ADMIN)


def build_tenant_context(user_id: int, tenant_id: int, role: str) -> TenantContext:
    """Regra única de consistência (serviços com os headers, gateway com as claims tid/trole)"""
    if not 1 <= user_id < ORG_TENANT_ID_FLOOR:
        raise InvalidTenantContext("user_id_out_of_range")
    try:
        parsed = Role(role)
    except ValueError:
        raise InvalidTenantContext("unknown_role") from None
    if not 1 <= tenant_id <= MAX_TENANT_ID:
        raise InvalidTenantContext("tenant_id_out_of_range")
    if tenant_id < ORG_TENANT_ID_FLOOR:
        if tenant_id != user_id:
            raise InvalidTenantContext("personal_tenant_of_other_user")
        if parsed is not Role.ADMIN:
            raise InvalidTenantContext("personal_tenant_requires_admin")
    # Organização: o vínculo é conferido pelo auth ao emitir o token (#105); aqui não há banco
    return TenantContext(tenant_id=tenant_id, role=parsed)
