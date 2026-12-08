"""Modelos ORM do serviço `auth`: usuários, sessões, OAB e tenants (§5 de docs/banco-de-dados.md)"""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from veriditi_common.db import make_metadata
from veriditi_common.db_types import (
    BigIntPK,
    HashHex,
    UTCDateTime,
    UtcNow,
    UUIDStr,
    VarBinary,
    ascii_string,
    str_enum,
    utcnow,
)


class Base(DeclarativeBase):
    """Base exclusiva do `auth-service` -> MetaData isolado para o Alembic"""

    metadata = make_metadata()


class UserStatus(enum.StrEnum):
    PENDING_VERIFICATION = "pending_verification"
    ACTIVE = "active"
    BLOCKED = "blocked"


class UserType(enum.StrEnum):
    """Escolhido no cadastro e imutável (RF22)"""

    COMMON = "common"
    LAWYER = "lawyer"


class OabUf(enum.StrEnum):
    """As 27 seccionais da OAB"""

    AC = "AC"
    AL = "AL"
    AP = "AP"
    AM = "AM"
    BA = "BA"
    CE = "CE"
    DF = "DF"
    ES = "ES"
    GO = "GO"
    MA = "MA"
    MT = "MT"
    MS = "MS"
    MG = "MG"
    PA = "PA"
    PB = "PB"
    PR = "PR"
    PE = "PE"
    PI = "PI"
    RJ = "RJ"
    RN = "RN"
    RS = "RS"
    RO = "RO"
    RR = "RR"
    SC = "SC"
    SP = "SP"
    SE = "SE"
    TO = "TO"


class OabKind(enum.StrEnum):
    PRINCIPAL = "principal"
    SUPLEMENTAR = "suplementar"
    TRANSITORIA = "transitoria"


class OabRegistrationKind(enum.StrEnum):
    """Categoria da inscrição; `OabKind` (em `users`) fica sem `estagiario` até o contract"""

    PRINCIPAL = "principal"
    SUPLEMENTAR = "suplementar"
    TRANSITORIA = "transitoria"
    ESTAGIARIO = "estagiario"


class OabSituation(enum.StrEnum):
    """Cache do período aberto de `oab_situation_periods`"""

    ACTIVE = "active"
    INACTIVE = "inactive"


class OabVerificationStatus(enum.StrEnum):
    """Nossa checagem no CNA, independente da situação na OAB"""

    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


class OabPeriodSituation(enum.StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    LICENSED = "licensed"
    CANCELLED = "cancelled"
    # Só no fim (0009): mudança de domicílio para outra UF encerra a inscrição de origem
    TRANSFERRED = "transferred"


class OabPeriodSource(enum.StrEnum):
    CNA = "cna"
    MANUAL = "manual"


class VerificationPurpose(enum.StrEnum):
    EMAIL_VERIFICATION = "email_verification"
    MFA = "mfa"


class RevokeReason(enum.StrEnum):
    ROTATED = "rotated"
    LOGOUT = "logout"
    REUSE_DETECTED = "reuse_detected"
    # Só no fim: acrescentar ao ENUM do MySQL é ALTER instantâneo
    PASSWORD_RESET = "password_reset"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "status <> 'active' OR email_verified_at IS NOT NULL",
            name="active_requires_verified",
        ),
        # OAB completa se e somente se advogado (#60); a regra também vive em domain/oab.py
        CheckConstraint(
            "(user_type = 'lawyer' AND oab_number IS NOT NULL AND oab_uf IS NOT NULL"
            " AND oab_kind IS NOT NULL) OR (user_type = 'common' AND oab_number IS NULL"
            " AND oab_uf IS NULL AND oab_kind IS NULL)",
            name="oab_matches_type",
        ),
        # Sem UNIQUE de OAB desde a 0009 (#64): número de outra conta vira reivindicação pendente
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[UserStatus] = mapped_column(
        str_enum(UserStatus, "status"),
        default=UserStatus.PENDING_VERIFICATION,
        server_default=UserStatus.PENDING_VERIFICATION.value,
        nullable=False,
    )
    user_type: Mapped[UserType] = mapped_column(str_enum(UserType, "user_type"), nullable=False)
    # AES-256-GCM: versão + nonce + cifra + tag; só o auth decifra (ADR-024)
    cpf_enc: Mapped[bytes] = mapped_column(VarBinary(64), nullable=False)
    # HMAC-SHA256 do CPF: o UNIQUE pega a duplicidade sem guardar o CPF em claro
    cpf_hmac: Mapped[str] = mapped_column(HashHex(), unique=True, nullable=False)
    oab_number: Mapped[str | None] = mapped_column(ascii_string(6), nullable=True)
    oab_uf: Mapped[OabUf | None] = mapped_column(str_enum(OabUf, "oab_uf"), nullable=True)
    oab_kind: Mapped[OabKind | None] = mapped_column(str_enum(OabKind, "oab_kind"), nullable=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=UtcNow(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        onupdate=utcnow,
        server_default=UtcNow(),
        nullable=False,
    )


class EmailVerificationCode(Base):
    __tablename__ = "email_verification_codes"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        Index(None, "user_id", "consumed_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger(),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    purpose: Mapped[VerificationPurpose] = mapped_column(
        str_enum(VerificationPurpose, "purpose"),
        default=VerificationPurpose.EMAIL_VERIFICATION,
        server_default=VerificationPurpose.EMAIL_VERIFICATION.value,
        nullable=False,
    )
    code_hash: Mapped[str] = mapped_column(HashHex(), nullable=False)
    attempts: Mapped[int] = mapped_column(
        SmallInteger().with_variant(mysql.TINYINT(), "mysql"),
        default=0,
        server_default="0",
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=UtcNow(),
        nullable=False,
    )


# Faixas disjuntas de `tenants.id` (#103 r2): o tenant pessoal tem `id = users.id` por invariante
# (CHECK), abaixo do piso; organizações usam o AUTO_INCREMENT a partir do piso. 10^15 fica abaixo
# de 2^53, então o id continua exato em JSON/JS
ORG_TENANT_ID_FLOOR = 1_000_000_000_000_000


class TenantKind(enum.StrEnum):
    """Subtipo do tenant (§5.14): pessoa física (conta pessoal) ou organização (PJ)"""

    PERSON = "person"
    LEGAL_ENTITY = "legal_entity"


class MembershipRole(enum.StrEnum):
    """Papel numa organização (ADR-026, D-U1); vira `veriditi_common.tenancy.Role` na #102"""

    ADMIN = "admin"
    MEMBER = "member"


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        CheckConstraint(
            "(revoked_at IS NULL) = (revoke_reason IS NULL)",
            name="revocation_consistent",
        ),
        Index(None, "user_id", "revoked_at"),
        # Atende a FK e "remover membro revoga as sessões dele no tenant" (#104/#105)
        Index(None, "tenant_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger(),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # Tenant da sessão (#103): NULL só até o contract da #105
    tenant_id: Mapped[int | None] = mapped_column(
        BigInteger(), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=True
    )
    token_hash: Mapped[str] = mapped_column(HashHex(), unique=True, nullable=False)
    family_id: Mapped[uuid.UUID] = mapped_column(UUIDStr(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_reason: Mapped[RevokeReason | None] = mapped_column(
        str_enum(RevokeReason, "revoke_reason"),
        nullable=True,
    )
    created_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=UtcNow(),
        nullable=False,
    )


class PasswordResetToken(Base):
    """Link de redefinição de senha: só o SHA-256 do token, de uso único (§5.6)"""

    __tablename__ = "password_reset_tokens"
    __table_args__ = (Index(None, "user_id", "consumed_at"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger(),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(HashHex(), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    # Uso bem-sucedido ou substituição por um pedido novo
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    requested_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        server_default=UtcNow(),
        nullable=False,
    )


class UserMfa(Base):
    """Segundo fator TOTP (#18): segredo cifrado e último passo aceito (anti-replay)"""

    __tablename__ = "user_mfa"

    user_id: Mapped[int] = mapped_column(
        BigInteger(), ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    # Fernet (MFA_ENCRYPTION_KEY); preenchido no setup, ativo só depois do confirm
    totp_secret_enc: Mapped[bytes] = mapped_column(VarBinary(255), nullable=False)
    # Passo de 30 s do último código aceito: o mesmo código não entra duas vezes
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger(), nullable=True)
    enabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow(), nullable=False
    )


class MfaRecoveryCode(Base):
    """Códigos de recuperação de uso único, só como HMAC-SHA256 (exibidos uma vez)"""

    __tablename__ = "mfa_recovery_codes"
    __table_args__ = (UniqueConstraint("user_id", "code_hash"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger(), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    code_hash: Mapped[str] = mapped_column(HashHex(), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )


class MfaChallengePurpose(enum.StrEnum):
    # Primeiro acesso: configurar o TOTP antes de liberar a sessão
    SETUP = "setup"
    # Login de quem já tem MFA: provar o segundo fator
    VERIFY = "verify"


class MfaChallenge(Base):
    """Estado do `mfa_token` (o JWT só carrega o id): falhas, uso único e expiração"""

    __tablename__ = "mfa_challenges"
    __table_args__ = (
        CheckConstraint("failed_attempts >= 0", name="failed_attempts_non_negative"),
        Index(None, "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUIDStr(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger(), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    purpose: Mapped[MfaChallengePurpose] = mapped_column(
        str_enum(MfaChallengePurpose, "purpose"), nullable=False
    )
    failed_attempts: Mapped[int] = mapped_column(
        SmallInteger().with_variant(mysql.TINYINT(), "mysql"),
        default=0,
        server_default="0",
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    # Sessão emitida (sucesso) ou desafio travado pelas falhas: o token não serve mais
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )


class OabRegistration(Base):
    """Inscrição de um advogado numa seccional; a pessoa pode ter várias (§3, #64)"""

    __tablename__ = "oab_registrations"
    __table_args__ = (
        # A OAB numera cada categoria em série própria dentro da seccional. Desde a 0009 a chave
        # vale só para a inscrição verificada; pendente de outra conta é reivindicação (D-U6)
        UniqueConstraint("oab_uf", "verified_number", "oab_kind"),
        # A mesma pessoa não reivindica duas vezes a mesma inscrição (rejeitada libera)
        UniqueConstraint("claim_user_id", "oab_uf", "oab_number", "oab_kind"),
        # Uma inscrição ativa por seccional e uma principal ativa por advogado: NULL não colide
        UniqueConstraint("active_of_user_id", "oab_uf"),
        UniqueConstraint("principal_of_user_id"),
        CheckConstraint(
            "(situation = 'active') = (ended_at IS NULL)", name="ended_matches_situation"
        ),
        CheckConstraint(
            "status <> 'verified' OR (verified_at IS NOT NULL AND inscribed_at IS NOT NULL)",
            name="verified_requires_dates",
        ),
        Index(None, "user_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger(), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    oab_uf: Mapped[OabUf] = mapped_column(str_enum(OabUf, "oab_uf"), nullable=False)
    oab_number: Mapped[str] = mapped_column(ascii_string(6), nullable=False)
    # Imutável: mudar de categoria é encerrar a inscrição e criar outra
    oab_kind: Mapped[OabRegistrationKind] = mapped_column(
        str_enum(OabRegistrationKind, "oab_kind"), nullable=False
    )
    # Data da inscrição na OAB (CNA), não a da nossa linha
    inscribed_at: Mapped[date | None] = mapped_column(Date(), nullable=True)
    situation: Mapped[OabSituation] = mapped_column(
        str_enum(OabSituation, "situation"),
        default=OabSituation.ACTIVE,
        server_default=OabSituation.ACTIVE.value,
        nullable=False,
    )
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[OabVerificationStatus] = mapped_column(
        str_enum(OabVerificationStatus, "status"),
        default=OabVerificationStatus.PENDING,
        server_default=OabVerificationStatus.PENDING.value,
        nullable=False,
    )
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    active_of_user_id: Mapped[int | None] = mapped_column(
        BigInteger(),
        Computed(
            "CASE WHEN situation = 'active' AND status <> 'rejected' THEN user_id END",
            persisted=True,
        ),
    )
    principal_of_user_id: Mapped[int | None] = mapped_column(
        BigInteger(),
        Computed(
            "CASE WHEN oab_kind = 'principal' AND situation = 'active' "
            "AND status <> 'rejected' THEN user_id END",
            persisted=True,
        ),
    )
    verified_number: Mapped[str | None] = mapped_column(
        ascii_string(6),
        Computed("CASE WHEN status = 'verified' THEN oab_number END", persisted=True),
    )
    claim_user_id: Mapped[int | None] = mapped_column(
        BigInteger(),
        Computed("CASE WHEN status <> 'rejected' THEN user_id END", persisted=True),
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow(), nullable=False
    )


class OabSituationPeriod(Base):
    """Histórico da situação de uma inscrição: fecha o período aberto e abre outro, sem DELETE"""

    __tablename__ = "oab_situation_periods"
    __table_args__ = (
        # No máximo um período aberto por inscrição
        UniqueConstraint("open_of_registration_id"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="valid_range"),
        Index(None, "oab_registration_id", "valid_from"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    oab_registration_id: Mapped[int] = mapped_column(
        BigInteger(), ForeignKey("oab_registrations.id", ondelete="RESTRICT"), nullable=False
    )
    situation: Mapped[OabPeriodSituation] = mapped_column(
        str_enum(OabPeriodSituation, "situation"), nullable=False
    )
    valid_from: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    # NULL no período aberto
    valid_to: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # Quando conferimos no CNA (ou registramos à mão)
    recorded_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )
    source: Mapped[OabPeriodSource] = mapped_column(
        str_enum(OabPeriodSource, "source"), nullable=False
    )
    open_of_registration_id: Mapped[int | None] = mapped_column(
        BigInteger(),
        Computed("CASE WHEN valid_to IS NULL THEN oab_registration_id END", persisted=True),
    )


class Tenant(Base):
    """Supertipo do dono dos dados (§5.14): todo tenant tem exatamente um subtipo"""

    __tablename__ = "tenants"
    # Alvo das FKs compostas (id, kind) dos subtipos: o subtipo não aponta para o outro kind
    __table_args__ = (UniqueConstraint("id", "kind"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    kind: Mapped[TenantKind] = mapped_column(str_enum(TenantKind, "kind"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow(), nullable=False
    )


class PersonTenant(Base):
    """Conta pessoal: o dono é `admin` implícito, sem linha em `organization_memberships`"""

    __tablename__ = "person_tenants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "kind"], ["tenants.id", "tenants.kind"], ondelete="RESTRICT"
        ),
        CheckConstraint("kind = 'person'", name="kind_is_person"),
        # Só no MySQL, como na migration: o SQLite dos testes usa o sentinela do conftest
        CheckConstraint("tenant_id = user_id", name="tenant_id_is_user_id").ddl_if(dialect="mysql"),
        CheckConstraint(f"tenant_id < {ORG_TENANT_ID_FLOOR}", name="personal_range").ddl_if(
            dialect="mysql"
        ),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=False)
    kind: Mapped[TenantKind] = mapped_column(
        str_enum(TenantKind, "kind"),
        default=TenantKind.PERSON,
        server_default=TenantKind.PERSON.value,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger(), ForeignKey("users.id", ondelete="RESTRICT"), unique=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )


class Organization(Base):
    """Organização (PJ) com CNPJ; os vínculos ficam em `organization_memberships` (#104)"""

    __tablename__ = "organizations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "kind"], ["tenants.id", "tenants.kind"], ondelete="RESTRICT"
        ),
        CheckConstraint("kind = 'legal_entity'", name="kind_is_legal_entity"),
        # CNPJ alfanumérico (IN RFB 2.229/2024); o SQLite não tem REGEXP_LIKE. O dígito
        # verificador é do domínio
        CheckConstraint(
            "REGEXP_LIKE(cnpj, '^[0-9A-Z]{12}[0-9]{2}$', 'c')", name="cnpj_format"
        ).ddl_if(dialect="mysql"),
        CheckConstraint(f"tenant_id >= {ORG_TENANT_ID_FLOOR}", name="org_range").ddl_if(
            dialect="mysql"
        ),
    )

    tenant_id: Mapped[int] = mapped_column(BigInteger(), primary_key=True, autoincrement=False)
    kind: Mapped[TenantKind] = mapped_column(
        str_enum(TenantKind, "kind"),
        default=TenantKind.LEGAL_ENTITY,
        server_default=TenantKind.LEGAL_ENTITY.value,
        nullable=False,
    )
    cnpj: Mapped[str] = mapped_column(ascii_string(14, fixed=True), unique=True, nullable=False)
    legal_name: Mapped[str] = mapped_column(String(150), nullable=False)
    trade_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_by_user_id: Mapped[int] = mapped_column(
        BigInteger(), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow(), nullable=False
    )


class OrganizationMembership(Base):
    """Vínculo pessoa × organização; um por par (PK). Remover o membro é DELETE (§7)"""

    __tablename__ = "organization_memberships"
    __table_args__ = (Index(None, "user_id"),)

    organization_id: Mapped[int] = mapped_column(
        BigInteger(),
        ForeignKey("organizations.tenant_id", ondelete="RESTRICT"),
        primary_key=True,
        autoincrement=False,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger(),
        ForeignKey("users.id", ondelete="RESTRICT"),
        primary_key=True,
        autoincrement=False,
    )
    role: Mapped[MembershipRole] = mapped_column(str_enum(MembershipRole, "role"), nullable=False)
    added_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger(), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, server_default=UtcNow(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, server_default=UtcNow(), nullable=False
    )
