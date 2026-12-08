"""Caso de uso [S1-07]: Cadastro de conta com senha forte (RF01, ADR-002, ADR-007, ADR-012)

Na #60 (RF22) a conta ganha tipo, CPF cifrado (ADR-024) e, para advogado, a inscrição na OAB.
Na #64 a inscrição também vai para `oab_registrations` (`pending`, ADR-030), na mesma transação:
escrita dupla até o contract das colunas `oab_*` de `users` (D-U7).
Na #103 o cadastro também cria o tenant pessoal (`tenants` + `person_tenants`), na mesma transação.
"""

import uuid
from dataclasses import dataclass

from auth_service.domain.cpf import Cpf
from auth_service.domain.entities import RequestContext, UserEntity
from auth_service.domain.oab import Oab, check_oab_matches_type
from auth_service.domain.password_policy import PasswordPolicy
from auth_service.domain.verification_code import VerificationCodeService
from auth_service.models import OabRegistrationKind, UserType, VerificationPurpose
from auth_service.ports import (
    Clock,
    CpfProtector,
    OabRegistrationRepository,
    OrganizationRepository,
    PasswordHasher,
    UserRepository,
    VerificationCodeRepository,
)
from veriditi_common.audit import AuditEvent, AuditLogger, AuditOutcome
from veriditi_common.notifications import NotificationRequest, Notifier


def _parse_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class RegisterCommand:
    """Comando de entrada do caso de uso de cadastro"""

    name: str
    email: str
    password: str
    user_type: UserType
    cpf: Cpf
    oab: Oab | None = None


class RegisterUser:
    """Coordena o cadastro de usuário, geração do código de verificação, notificação e auditoria

    Só orquestra o fluxo: validação de senha (`PasswordPolicy`), hash Argon2id
    (`PasswordHasher`) e geração de código (`VerificationCodeService`) vivem em classes
    dedicadas, e as dependências são `Protocol`s injetados no construtor.
    """

    def __init__(
        self,
        users: UserRepository,
        codes: VerificationCodeRepository,
        hasher: PasswordHasher,
        code_service: VerificationCodeService,
        password_policy: PasswordPolicy,
        notifier: Notifier,
        audit: AuditLogger,
        clock: Clock,
        cpf_protector: CpfProtector,
        oab_registrations: OabRegistrationRepository,
        orgs: OrganizationRepository,
    ) -> None:
        self._users = users
        self._orgs = orgs
        self._oab_registrations = oab_registrations
        self._codes = codes
        self._hasher = hasher
        self._code_service = code_service
        self._password_policy = password_policy
        self._notifier = notifier
        self._audit = audit
        self._clock = clock
        self._cpf_protector = cpf_protector

    async def execute(self, cmd: RegisterCommand, ctx: RequestContext) -> UserEntity:
        normalized_email = cmd.email.strip().lower()
        normalized_name = cmd.name.strip()

        check_oab_matches_type(cmd.user_type, cmd.oab)
        self._password_policy.validate(cmd.password, field="password")

        now = self._clock.now()
        password_hash = self._hasher.hash(cmd.password)

        # Usuário, tenant pessoal, inscrição na OAB e código de verificação na mesma transação: o
        # COMMIT é o do código (create_and_invalidate_previous)
        user = await self._users.create(
            email=normalized_email,
            name=normalized_name,
            password_hash=password_hash,
            user_type=cmd.user_type,
            cpf_enc=self._cpf_protector.encrypt(cmd.cpf),
            cpf_hmac=self._cpf_protector.blind_index(cmd.cpf),
            oab=cmd.oab,
            now=now,
            commit=False,
        )
        # Todo tenant nasce com o subtipo (§5.14); o banco não garante, o caso de uso sim
        await self._orgs.create_personal_tenant(user_id=user.id, now=now, commit=False)
        if cmd.oab is not None:
            # Número de outra conta não barra o cadastro: vira reivindicação pendente (D-U6)
            await self._oab_registrations.create(
                user_id=user.id,
                uf=cmd.oab.uf,
                number=cmd.oab.number,
                kind=OabRegistrationKind(cmd.oab.kind.value),
                now=now,
                commit=False,
            )

        raw_code = self._code_service.generate_code()
        code_hash = self._code_service.hash_code(raw_code)
        expires_at = self._code_service.compute_expiry(now)

        code_record = await self._codes.create_and_invalidate_previous(
            user_id=user.id,
            code_hash=code_hash,
            expires_at=expires_at,
            now=now,
            purpose=VerificationPurpose.EMAIL_VERIFICATION,
        )

        await self._notifier.send(
            NotificationRequest(
                template="email_verification",
                to=user.email,
                data={
                    "name": user.name,
                    "code": raw_code,
                    "expires_in_minutes": self._code_service.ttl_minutes,
                },
                idempotency_key=f"email_verification:{code_record.id}",
            )
        )

        await self._audit.record(
            AuditEvent(
                occurred_at=now,
                service="auth",
                action="auth.user.registered",
                outcome=AuditOutcome.SUCCESS,
                actor_id=user.id,
                actor_ip=ctx.actor_ip_address,
                request_id=ctx.request_uuid,
                resource_type="user",
                resource_id=str(user.id),
                # Só o tipo: CPF e OAB são dados pessoais e não entram na auditoria
                metadata={"user_type": user.user_type.value},
            )
        )

        return user
