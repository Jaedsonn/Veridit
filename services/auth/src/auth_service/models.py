"""Modelos ORM do serviço `auth` (`users`, códigos, refresh e tokens de redefinição de senha)"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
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
        # NULLs não colidem no UNIQUE: contas comuns não disputam a inscrição
        UniqueConstraint("oab_uf", "oab_number"),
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


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        CheckConstraint(
            "(revoked_at IS NULL) = (revoke_reason IS NULL)",
            name="revocation_consistent",
        ),
        Index(None, "user_id", "revoked_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger(),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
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
