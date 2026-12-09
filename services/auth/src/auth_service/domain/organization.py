"""Agregado Organização (#104): entidades e a invariante "sempre há um admin"

A regra é pura: quem garante que os vínculos recebidos são os atuais (e que ninguém os muda até o
COMMIT) é o lock do repositório (`OrganizationRepository.lock_organization`).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from auth_service.domain.errors import LastAdminError
from veriditi_common.tenancy import Role


@dataclass(frozen=True, slots=True)
class OrganizationEntity:
    id: int
    cnpj: str
    legal_name: str
    trade_name: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MembershipEntity:
    user_id: int
    role: Role


@dataclass(frozen=True, slots=True)
class MemberView:
    """Membro com os dados da pessoa; o e-mail só sai na resposta para admin (D-U10)"""

    user_id: int
    name: str
    email: str
    role: Role
    added_at: datetime


def ensure_admin_remains(
    memberships: Iterable[MembershipEntity],
    *,
    removing: int | None = None,
    demoting: int | None = None,
) -> None:
    """Levanta `LastAdminError` se a remoção ou o rebaixamento deixar a organização sem admin

    Admin com a conta bloqueada conta como admin (decisão de produto da #104).
    """
    leaving = {removing, demoting}
    if not any(m.role is Role.ADMIN and m.user_id not in leaving for m in memberships):
        raise LastAdminError()
