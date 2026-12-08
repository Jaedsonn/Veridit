"""Inscrição na OAB: formato (#60) e regras das várias inscrições de um advogado (#64)

A conferência no CNA é manual, por operador (ADR-030); aqui só há o que a pessoa informou e o
resultado da revisão (`status`, situação e datas).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Self

from auth_service.domain.errors import (
    InvalidOabError,
    OabActiveInUfError,
    OabAlreadyClaimedError,
    OabPrincipalExistsError,
)
from auth_service.models import (
    OabKind,
    OabPeriodSituation,
    OabRegistrationKind,
    OabUf,
    OabVerificationStatus,
    UserType,
)

OAB_NUMBER_MESSAGE = "Informe o número da OAB com até 6 dígitos."
OAB_UF_MESSAGE = "Escolha a UF da seccional."
OAB_KIND_MESSAGE = "Escolha o tipo de inscrição."
OAB_REQUIRED_MESSAGE = "Informe a inscrição na OAB."
OAB_NOT_ALLOWED_MESSAGE = "Só advogados informam OAB."
# Estagiário (Lei 8.906/94, art. 9º) não é advogado e "transitória" não tem base nas fontes
# conferidas (plano da #64, §2A): continuam no ENUM e são recusadas na entrada (D-U8a)
OAB_KIND_NOT_ACCEPTED_MESSAGE = "Categoria de inscrição não aceita."
OAB_SIGNUP_PRINCIPAL_MESSAGE = "No cadastro, informe a inscrição principal."
OAB_PRINCIPAL_REQUIRED_MESSAGE = "Informe antes a inscrição principal."
OAB_SUPPLEMENTARY_OTHER_UF_MESSAGE = "A suplementar é em outra seccional."
ACCEPTED_KINDS = frozenset({OabRegistrationKind.PRINCIPAL, OabRegistrationKind.SUPLEMENTAR})
# Inscrição que ainda existe na OAB, mesmo sem poder advogar hoje
_IN_FORCE = frozenset(
    {OabPeriodSituation.ACTIVE, OabPeriodSituation.SUSPENDED, OabPeriodSituation.LICENSED}
)

# Sem re.ASCII o \d aceitaria dígitos Unicode, como '١٢٣'
_NUMBER = re.compile(r"\d{1,6}", re.ASCII)


def parse_oab_number(raw: object) -> str:
    """1 a 6 dígitos, sem zeros à esquerda, para `001234/BA` e `1234/BA` serem a mesma inscrição"""
    if not isinstance(raw, str) or not _NUMBER.fullmatch(cleaned := raw.strip()):
        raise InvalidOabError(OAB_NUMBER_MESSAGE, field="oab.number")
    if int(cleaned) == 0:
        raise InvalidOabError(OAB_NUMBER_MESSAGE, field="oab.number")
    return str(int(cleaned))


def parse_oab_uf(raw: object) -> OabUf:
    cleaned = raw.strip().upper() if isinstance(raw, str) else ""
    if cleaned not in OabUf.__members__:
        raise InvalidOabError(OAB_UF_MESSAGE, field="oab.uf")
    return OabUf(cleaned)


def parse_oab_kind(raw: object) -> OabKind:
    cleaned = raw.strip().lower() if isinstance(raw, str) else ""
    if cleaned not in {kind.value for kind in OabKind}:
        raise InvalidOabError(OAB_KIND_MESSAGE, field="oab.kind")
    return OabKind(cleaned)


def parse_registration_kind(raw: object, *, field: str = "kind") -> OabRegistrationKind:
    """Categoria de uma inscrição nova: só `principal` e `suplementar` (D-U8a)"""
    cleaned = raw.strip().lower() if isinstance(raw, str) else ""
    if cleaned not in {kind.value for kind in OabRegistrationKind}:
        raise InvalidOabError(OAB_KIND_MESSAGE, field=field)
    kind = OabRegistrationKind(cleaned)
    if kind not in ACCEPTED_KINDS:
        raise InvalidOabError(OAB_KIND_NOT_ACCEPTED_MESSAGE, field=field)
    return kind


def parse_signup_kind(raw: object) -> OabKind:
    """No cadastro a categoria é sempre `principal`: a suplementar pressupõe uma (art. 10 §2º)"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return OabKind.PRINCIPAL
    kind = parse_registration_kind(raw, field="oab.kind")
    if kind is not OabRegistrationKind.PRINCIPAL:
        raise InvalidOabError(OAB_SIGNUP_PRINCIPAL_MESSAGE, field="oab.kind")
    return OabKind.PRINCIPAL


@dataclass(frozen=True, slots=True)
class Oab:
    """Inscrição normalizada; cada parte também valida sozinha, para o 422 apontar o campo"""

    number: str
    uf: OabUf
    kind: OabKind

    @classmethod
    def parse(cls, *, number: object, uf: object, kind: object) -> Self:
        return cls(number=parse_oab_number(number), uf=parse_oab_uf(uf), kind=parse_oab_kind(kind))

    def __str__(self) -> str:
        return f"{self.number}/{self.uf}"


def check_oab_matches_type(user_type: UserType, oab: Oab | None) -> None:
    """Advogado precisa de OAB e conta comum não pode ter; o CHECK do banco repete a regra"""
    if user_type is UserType.LAWYER and oab is None:
        raise InvalidOabError(OAB_REQUIRED_MESSAGE)
    if user_type is UserType.COMMON and oab is not None:
        raise InvalidOabError(OAB_NOT_ALLOWED_MESSAGE)


@dataclass(frozen=True, slots=True)
class OabRegistrationEntity:
    """Uma inscrição da pessoa (`oab_registrations`), com a situação do período aberto"""

    id: int
    user_id: int
    uf: OabUf
    number: str
    kind: OabRegistrationKind
    # Situação na OAB (período aberto de `oab_situation_periods`), não a nossa checagem
    situation: OabPeriodSituation
    # Nossa checagem no CNA (ADR-030)
    status: OabVerificationStatus
    inscribed_at: date | None
    verified_at: datetime | None
    ended_at: datetime | None
    created_at: datetime

    @property
    def is_active(self) -> bool:
        return self.situation is OabPeriodSituation.ACTIVE

    @property
    def is_claimed(self) -> bool:
        """Conta como da pessoa enquanto o operador não rejeitar"""
        return self.status is not OabVerificationStatus.REJECTED


def principal_of(registrations: Iterable[OabRegistrationEntity]) -> OabRegistrationEntity | None:
    """A principal que o perfil mostra: a ativa e não rejeitada primeiro, depois a mais nova"""
    principals = [r for r in registrations if r.kind is OabRegistrationKind.PRINCIPAL]
    if not principals:
        return None
    return max(principals, key=lambda r: (r.is_active and r.is_claimed, r.is_claimed, r.id))


def check_new_registration(
    existing: Iterable[OabRegistrationEntity],
    *,
    uf: OabUf,
    number: str,
    kind: OabRegistrationKind,
) -> None:
    """Regras de uma inscrição nova da mesma pessoa; o banco repete as que consegue (UNIQUE)

    Número já informado por **outra** conta não é erro: vira reivindicação pendente (D-U6).
    """
    claimed = [r for r in existing if r.is_claimed]
    if any((r.uf, r.number, r.kind) == (uf, number, kind) for r in claimed):
        raise OabAlreadyClaimedError()
    principals = [r for r in claimed if r.kind is OabRegistrationKind.PRINCIPAL]
    principal = next((r for r in principals if r.is_active), None)
    if kind is OabRegistrationKind.PRINCIPAL:
        # Mudar de seccional é transferência (art. 10 §3º), feita pelo operador; a principal
        # suspensa ou licenciada continua sendo a principal
        if any(r.situation in _IN_FORCE for r in principals):
            raise OabPrincipalExistsError()
    elif principal is None:
        raise InvalidOabError(OAB_PRINCIPAL_REQUIRED_MESSAGE, field="kind")
    elif principal.uf is uf:
        raise InvalidOabError(OAB_SUPPLEMENTARY_OTHER_UF_MESSAGE, field="uf")
    if any(r.uf is uf and r.situation in _IN_FORCE for r in claimed):
        raise OabActiveInUfError()
