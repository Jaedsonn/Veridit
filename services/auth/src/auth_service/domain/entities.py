"""Entidades e objetos de valor do domínio de Autenticação"""

import ipaddress
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from ipaddress import IPv4Address, IPv6Address

from auth_service.domain.oab import Oab
from auth_service.models import (
    MfaChallengePurpose,
    RevokeReason,
    UserStatus,
    UserType,
    VerificationPurpose,
)


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Metadados de transporte extraídos da requisição HTTP para auditoria e sessão"""

    request_id: str | None = None
    actor_ip: str | None = None
    user_agent: str | None = None

    @property
    def request_uuid(self) -> uuid.UUID | None:
        if not self.request_id:
            return None
        try:
            return uuid.UUID(self.request_id)
        except ValueError:
            return None

    @property
    def actor_ip_address(self) -> IPv4Address | IPv6Address | None:
        if not self.actor_ip:
            return None
        try:
            return ipaddress.ip_address(self.actor_ip)
        except ValueError:
            return None


@dataclass(slots=True)
class UserEntity:
    """Representação de domínio de um usuário da plataforma (`docs/banco-de-dados.md` §5.1)"""

    id: int
    email: str
    name: str
    password_hash: str
    status: UserStatus
    email_verified_at: datetime | None
    created_at: datetime
    updated_at: datetime
    user_type: UserType
    # Cifrado (ADR-024); só o perfil decifra, e para mascarar
    cpf_enc: bytes = field(repr=False)
    cpf_hmac: str = field(repr=False)
    oab: Oab | None


@dataclass(slots=True)
class VerificationCodeEntity:
    """Representação de domínio de um código de verificação de 6 dígitos (§5.2)"""

    id: int
    user_id: int
    purpose: VerificationPurpose
    code_hash: str
    attempts: int
    expires_at: datetime
    consumed_at: datetime | None
    created_at: datetime


@dataclass(slots=True)
class RefreshTokenEntity:
    """Representação de domínio de um refresh token persistido por hash (§5.3)"""

    id: int
    user_id: int
    # Tenant ativo da sessão (#103, #105)
    tenant_id: int
    token_hash: str
    family_id: uuid.UUID
    expires_at: datetime
    revoked_at: datetime | None
    revoke_reason: RevokeReason | None
    created_ip: str | None
    user_agent: str | None
    created_at: datetime


@dataclass(slots=True)
class PasswordResetTokenEntity:
    """Representação de domínio de um link de redefinição de senha persistido por hash (§5.6)"""

    id: int
    user_id: int
    token_hash: str
    expires_at: datetime
    consumed_at: datetime | None
    requested_ip: str | None
    created_at: datetime


@dataclass(slots=True)
class UserMfaEntity:
    """Segundo fator do usuário (§5.7); `enabled_at` nulo é setup iniciado e não confirmado"""

    user_id: int
    totp_secret_enc: bytes = field(repr=False)
    totp_last_step: int | None
    enabled_at: datetime | None

    @property
    def enabled(self) -> bool:
        return self.enabled_at is not None


@dataclass(slots=True)
class MfaChallengeEntity:
    """Estado de um `mfa_token` (§5.7)"""

    id: uuid.UUID
    user_id: int
    purpose: MfaChallengePurpose
    failed_attempts: int
    expires_at: datetime
    consumed_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class TokenPairResult:
    """Par de tokens (Access JWT RS256 + Refresh opaco) emitido em sessões autenticadas"""

    access_token: str
    refresh_token: str
    expires_in: int


@dataclass(frozen=True, slots=True)
class AccessTokenResult:
    """Access token novo sem rotacionar o refresh (troca de contexto, #105)"""

    access_token: str
    expires_in: int


@dataclass(frozen=True, slots=True)
class AuthenticatedResult:
    """Resultado de login concluído com emissão imediata de sessão"""

    tokens: TokenPairResult
    user: UserEntity


@dataclass(frozen=True, slots=True)
class MfaRequiredResult:
    """Senha certa de quem tem MFA: falta o segundo fator (#18 / ADR-009)"""

    mfa_token: str
    methods: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MfaSetupRequiredResult:
    """Senha certa de quem ainda não configurou o MFA: o 1º acesso exige configurar (#18)"""

    mfa_token: str


@dataclass(frozen=True, slots=True)
class TotpSetupResult:
    """Segredo em base32 (chave manual) e a URI otpauth que a web transforma em QR Code"""

    secret: str = field(repr=False)
    otpauth_uri: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class MfaEnabledResult:
    """TOTP ativado: a sessão do 1º acesso e os códigos de recuperação, exibidos uma única vez"""

    tokens: TokenPairResult
    recovery_codes: tuple[str, ...] = field(repr=False)


type LoginResult = AuthenticatedResult | MfaRequiredResult | MfaSetupRequiredResult
