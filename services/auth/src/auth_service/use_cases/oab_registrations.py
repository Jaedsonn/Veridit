"""Casos de uso das inscrições na OAB (#64, ADR-030)

- O advogado informa inscrições novas (`POST /me/oab-registrations`): ficam `pending`.
- O operador da plataforma confere cada uma na consulta pública do CNA e registra o resultado
  pela CLI (`auth_service.cli`), que também faz a transferência de seccional. Não há rota HTTP
  para a revisão: o token interno não diz quem revisou.
"""

import enum
import re
from dataclasses import dataclass, field
from datetime import date

from auth_service.domain.entities import RequestContext
from auth_service.domain.errors import (
    InvalidOabError,
    InvalidOabReviewError,
    OabRegistrationNotFoundError,
    UserNotFoundError,
)
from auth_service.domain.oab import (
    OAB_NOT_ALLOWED_MESSAGE,
    Oab,
    OabRegistrationEntity,
    check_new_registration,
)
from auth_service.models import (
    OabKind,
    OabPeriodSituation,
    OabPeriodSource,
    OabRegistrationKind,
    OabUf,
    OabVerificationStatus,
    UserType,
)
from auth_service.ports import Clock, OabRegistrationRepository, UserRepository
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome

# Encerram a inscrição na OAB; suspensa e licenciada continuam existindo
_ENDED = frozenset({OabPeriodSituation.CANCELLED, OabPeriodSituation.TRANSFERRED})


class EvidenceKind(enum.StrEnum):
    """Como o operador conferiu (ADR-030); decide a `source` do período"""

    CNA_PUBLIC_LOOKUP = "cna_public_lookup"
    DOCUMENT = "document"

    @property
    def source(self) -> OabPeriodSource:
        if self is EvidenceKind.CNA_PUBLIC_LOOKUP:
            return OabPeriodSource.CNA
        return OabPeriodSource.MANUAL


class ReviewDecision(enum.StrEnum):
    VERIFIED = "verified"
    REJECTED = "rejected"


MAX_EVIDENCE_REF = 80
# Referência curta: protocolo, data/hora da consulta, nome de arquivo. Sem `@`, acentos ou
# vírgulas, o que já barra e-mail e nome de pessoa escrito por extenso com acento
_EVIDENCE_REF = re.compile(r"[A-Za-z0-9 ._:/#-]+")
# CPF (com ou sem máscara) ou qualquer sequência longa de dígitos (telefone, documento)
_PERSONAL_NUMBER = re.compile(r"\d{3}\.?\d{3}\.?\d{3}-?\d{2}|\d{9,}")
EVIDENCE_REF_RULE = (
    f"a evidência é uma referência de até {MAX_EVIDENCE_REF} caracteres "
    "(letras sem acento, dígitos, espaço e . _ : / # -), sem CPF nem números longos"
)


def parse_evidence_ref(raw: str) -> str:
    """Valida a referência da evidência (N1 do QA da #64): ela vai para a auditoria, então não
    pode carregar dado pessoal nem trecho do CNA. Levanta `ValueError` com a regra"""
    cleaned = raw.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_EVIDENCE_REF
        or _EVIDENCE_REF.fullmatch(cleaned) is None
        or _PERSONAL_NUMBER.search(cleaned)
    ):
        raise ValueError(EVIDENCE_REF_RULE)
    return cleaned


@dataclass(frozen=True, slots=True)
class OperatorEvidence:
    """Quem conferiu e a referência da evidência; nunca uma cópia do CNA (Provimento 95/2000)"""

    operator: str
    kind: EvidenceKind
    reference: str

    def __post_init__(self) -> None:
        # Também fora da CLI: nenhum caminho grava referência fora da regra
        parse_evidence_ref(self.reference)

    def metadata(self) -> dict[str, str]:
        return {
            "operator": self.operator,
            "evidence_kind": self.kind.value,
            "evidence_ref": self.reference,
        }


class ListOabRegistrations:
    def __init__(self, registrations: OabRegistrationRepository) -> None:
        self._registrations = registrations

    async def execute(self, user_id: int) -> list[OabRegistrationEntity]:
        return await self._registrations.list_for_user(user_id)


@dataclass(frozen=True, slots=True)
class AddOabRegistrationCommand:
    user_id: int
    uf: OabUf
    number: str
    kind: OabRegistrationKind


class AddOabRegistration:
    """Inscrição nova do próprio advogado, sempre `pending` até o operador conferir (D-U8b)

    Número informado por outra conta entra como reivindicação (D-U6); a resposta é a mesma,
    para não revelar que a outra conta existe.
    """

    def __init__(
        self,
        users: UserRepository,
        registrations: OabRegistrationRepository,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        self._users = users
        self._registrations = registrations
        self._audit = audit
        self._clock = clock

    async def execute(
        self, cmd: AddOabRegistrationCommand, ctx: RequestContext
    ) -> OabRegistrationEntity:
        user = await self._users.get_by_id(cmd.user_id)
        if user is None:
            raise UserNotFoundError()
        if user.user_type is not UserType.LAWYER:
            raise InvalidOabError(OAB_NOT_ALLOWED_MESSAGE, field="number")

        existing = await self._registrations.list_for_user(user.id)
        check_new_registration(existing, uf=cmd.uf, number=cmd.number, kind=cmd.kind)

        now = self._clock.now()
        is_principal = cmd.kind is OabRegistrationKind.PRINCIPAL
        registration = await self._registrations.create(
            user_id=user.id,
            uf=cmd.uf,
            number=cmd.number,
            kind=cmd.kind,
            now=now,
            commit=not is_principal,
        )
        if is_principal:
            # Escrita dupla até o contract (D-U7): as colunas oab_* de users guardam a principal
            oab = Oab(number=cmd.number, uf=cmd.uf, kind=OabKind.PRINCIPAL)
            await self._users.update_oab(user.id, oab=oab, now=now)

        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.oab.registration_added",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="oab_registration",
                resource_id=str(registration.id),
                # Sem o número: só UF e categoria
                metadata={"uf": cmd.uf.value, "kind": cmd.kind.value},
            )
        )
        return registration


@dataclass(frozen=True, slots=True)
class ReviewOabRegistrationCommand:
    registration_id: int
    decision: ReviewDecision
    evidence: OperatorEvidence
    inscribed_at: date | None = None
    situation: OabPeriodSituation | None = None


@dataclass(frozen=True, slots=True)
class OabReviewResult:
    registration: OabRegistrationEntity
    warnings: tuple[str, ...] = field(default=())


async def _supplementary_warnings(
    registrations: OabRegistrationRepository,
    principal: OabRegistrationEntity,
) -> tuple[str, ...]:
    """Vício na principal suspende a suplementar (art. 10 §4º): avisa, não muda sozinho"""
    if principal.kind is not OabRegistrationKind.PRINCIPAL or principal.is_active:
        return ()
    others = await registrations.list_for_user(principal.user_id)
    return tuple(
        f"A suplementar {r.id} ({r.uf}) continua ativa: confira no CNA e revise."
        for r in others
        if r.kind is OabRegistrationKind.SUPLEMENTAR and r.is_active and r.is_claimed
    )


class ReviewOabRegistration:
    """Resultado da conferência manual no CNA (ADR-030), com o histórico da situação"""

    def __init__(
        self, registrations: OabRegistrationRepository, audit: AuditLogger, clock: Clock
    ) -> None:
        self._registrations = registrations
        self._audit = audit
        self._clock = clock

    async def execute(self, cmd: ReviewOabRegistrationCommand) -> OabReviewResult:
        # FOR UPDATE: duas revisões da mesma inscrição não abrem dois períodos
        current = await self._registrations.get(cmd.registration_id, for_update=True)
        if current is None:
            raise OabRegistrationNotFoundError()
        verified = cmd.decision is ReviewDecision.VERIFIED
        if verified and cmd.inscribed_at is None and current.inscribed_at is None:
            raise InvalidOabReviewError(
                "Para verificar, informe a data da inscrição na OAB (--inscribed-at)."
            )

        now = self._clock.now()
        updated = await self._registrations.set_review(
            current.id,
            status=OabVerificationStatus.VERIFIED if verified else OabVerificationStatus.REJECTED,
            inscribed_at=cmd.inscribed_at,
            now=now,
            commit=cmd.situation is None,
        )
        if cmd.situation is not None:
            updated = await self._registrations.change_situation(
                current.id, situation=cmd.situation, source=cmd.evidence.kind.source, now=now
            )

        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.oab.verified" if verified else "auth.oab.rejected",
                outcome=AuditOutcome.SUCCESS,
                resource_type="oab_registration",
                resource_id=str(updated.id),
                # Do CNA, só o resultado: status e situação, nunca dados do cadastro
                metadata={**cmd.evidence.metadata(), "situation": updated.situation.value},
            )
        )
        return OabReviewResult(
            registration=updated,
            warnings=await _supplementary_warnings(self._registrations, updated),
        )


@dataclass(frozen=True, slots=True)
class TransferOabRegistrationCommand:
    registration_id: int
    to_uf: OabUf
    number: str
    # Data da primeira inscrição, que a seccional de destino mantém (Provimento 178/2017)
    inscribed_at: date
    evidence: OperatorEvidence


class TransferOabRegistration:
    """Transferência da principal para outra seccional (Lei 8.906/94, art. 10 §3º)

    Encerra a origem com `transferred` e cria a principal de destino já verificada, na mesma
    transação. Só o operador faz: o advogado recebe `409 principal_exists` no POST.
    """

    def __init__(
        self,
        users: UserRepository,
        registrations: OabRegistrationRepository,
        audit: AuditLogger,
        clock: Clock,
    ) -> None:
        self._users = users
        self._registrations = registrations
        self._audit = audit
        self._clock = clock

    async def execute(self, cmd: TransferOabRegistrationCommand) -> OabReviewResult:
        origin = await self._registrations.get(cmd.registration_id, for_update=True)
        if origin is None:
            raise OabRegistrationNotFoundError()
        if origin.kind is not OabRegistrationKind.PRINCIPAL or not origin.is_claimed:
            raise InvalidOabReviewError("Só a inscrição principal não rejeitada é transferida.")
        if origin.situation in _ENDED:
            raise InvalidOabReviewError("Esta inscrição já foi encerrada.")
        if cmd.to_uf is origin.uf:
            raise InvalidOabReviewError("A transferência é para outra seccional.")

        now = self._clock.now()
        source = cmd.evidence.kind.source
        await self._registrations.change_situation(
            origin.id,
            situation=OabPeriodSituation.TRANSFERRED,
            source=source,
            now=now,
            commit=False,
        )
        target = await self._registrations.create(
            user_id=origin.user_id,
            uf=cmd.to_uf,
            number=cmd.number,
            kind=OabRegistrationKind.PRINCIPAL,
            now=now,
            status=OabVerificationStatus.VERIFIED,
            inscribed_at=cmd.inscribed_at,
            source=source,
            commit=False,
        )
        oab = Oab(number=cmd.number, uf=cmd.to_uf, kind=OabKind.PRINCIPAL)
        await self._users.update_oab(origin.user_id, oab=oab, now=now)

        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.oab.transferred",
                outcome=AuditOutcome.SUCCESS,
                resource_type="oab_registration",
                resource_id=str(target.id),
                metadata={
                    **cmd.evidence.metadata(),
                    "from_registration_id": origin.id,
                    "from_uf": origin.uf.value,
                    "to_uf": cmd.to_uf.value,
                },
            )
        )
        return OabReviewResult(registration=target)
