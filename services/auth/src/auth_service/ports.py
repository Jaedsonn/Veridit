"""Portas (Protocols) do serviço de Autenticação

Interfaces enxutas para que os casos de uso dependam só de abstrações,
desacoplando regras de negócio de SQLAlchemy, Argon2, PyJWT e relógio do sistema.
"""

import uuid
from datetime import date, datetime
from typing import Protocol, runtime_checkable

from auth_service.domain.cpf import Cpf
from auth_service.domain.entities import (
    MfaChallengeEntity,
    PasswordResetTokenEntity,
    RefreshTokenEntity,
    UserEntity,
    UserMfaEntity,
    VerificationCodeEntity,
)
from auth_service.domain.oab import Oab, OabRegistrationEntity
from auth_service.domain.organization import MembershipEntity, MemberView, OrganizationEntity
from auth_service.models import (
    MfaChallengePurpose,
    OabPeriodSituation,
    OabPeriodSource,
    OabRegistrationKind,
    OabUf,
    OabVerificationStatus,
    RevokeReason,
    UserType,
    VerificationPurpose,
)
from veriditi_common.tenancy import Role, TenantContext


@runtime_checkable
class Clock(Protocol):
    """Abstração de relógio para permitir testes determinísticos de expiração"""

    def now(self) -> datetime:
        """Retorna o instante atual em UTC (timezone-aware)"""


@runtime_checkable
class PasswordHasher(Protocol):
    """Porta para hash e verificação de senhas"""

    def hash(self, plain_password: str) -> str:
        """Gera o hash seguro (Argon2id) da senha"""

    def verify(self, plain_password: str, password_hash: str) -> bool:
        """Verifica se a senha corresponde ao hash armazenado"""

    def verify_dummy(self, plain_password: str) -> None:
        """Executa uma verificação de custo equivalente para mitigar ataques de tempo"""


@runtime_checkable
class TokenIssuer(Protocol):
    """Porta para emissão de tokens de sessão"""

    @property
    def access_ttl_seconds(self) -> int:
        """Tempo de vida do access token em segundos"""

    @property
    def refresh_ttl_days(self) -> int:
        """Tempo de vida do refresh token em dias"""

    def issue_access_token(
        self,
        *,
        user_id: int,
        email: str,
        now: datetime,
        tenant: TenantContext,
        session_id: uuid.UUID | None = None,
    ) -> str:
        """Emite um JWT RS256 assinado com as claims exigidas pelo API Gateway (#9)"""

    def generate_refresh_token(self) -> tuple[str, str]:
        """Gera um refresh token aleatório de 32 bytes e retorna `(raw_token, sha256_hex)`"""

    def hash_refresh_token(self, raw_token: str) -> str:
        """Calcula o SHA-256 hex de um refresh token opaco"""

    def issue_mfa_token(self, *, user_id: int, challenge_id: uuid.UUID, now: datetime) -> str:
        """JWT curto com `aud` próprio do MFA: o gateway o recusa nas rotas normais (#18)"""

    def decode_mfa_token(self, token: str, *, now: datetime) -> tuple[int, uuid.UUID]:
        """`(user_id, challenge_id)`; levanta `InvalidMfaTokenError` se inválido ou expirado"""


@runtime_checkable
class CpfProtector(Protocol):
    """Porta da cifra do CPF e do índice que garante a unicidade sem guardar o CPF em claro"""

    def encrypt(self, cpf: Cpf) -> bytes:
        """Cifra com nonce aleatório: o mesmo CPF gera bytes diferentes a cada chamada"""

    def decrypt(self, blob: bytes) -> Cpf:
        """Decifra o que `encrypt` gerou; levanta erro se a cifra foi adulterada"""

    def blind_index(self, cpf: Cpf) -> str:
        """HMAC-SHA256 hex, determinístico, para o UNIQUE de `users.cpf_hmac`"""


@runtime_checkable
class UserRepository(Protocol):
    """Porta de persistência de usuários"""

    async def create(
        self,
        *,
        email: str,
        name: str,
        password_hash: str,
        user_type: UserType,
        cpf_enc: bytes,
        cpf_hmac: str,
        oab: Oab | None,
        now: datetime,
        commit: bool = True,
    ) -> UserEntity:
        """Cria usuário `pending_verification`; duplicidade vira `AlreadyRegisteredError`"""

    async def get_by_id(self, user_id: int, *, for_update: bool = False) -> UserEntity | None:
        """Busca usuário pelo ID primário (opcionalmente com `SELECT ... FOR UPDATE`)"""

    async def get_by_email(
        self,
        email: str,
        *,
        for_update: bool = False,
    ) -> UserEntity | None:
        """Busca usuário pelo e-mail normalizado (opcionalmente com `SELECT ... FOR UPDATE`)"""

    async def mark_email_verified(
        self,
        user_id: int,
        *,
        verified_at: datetime,
        commit: bool = True,
    ) -> UserEntity:
        """Ativa conta `pending_verification` (`status = active`) e preenche `email_verified_at`"""

    async def update_name(self, user_id: int, *, name: str, now: datetime) -> UserEntity:
        """Atualiza o nome do usuário"""

    async def update_password_hash(
        self,
        user_id: int,
        *,
        password_hash: str,
        now: datetime,
        commit: bool = True,
    ) -> UserEntity:
        """Atualiza o hash de senha do usuário"""

    async def update_oab(
        self, user_id: int, *, oab: Oab, now: datetime, commit: bool = True
    ) -> UserEntity:
        """Escrita dupla da principal em `users.oab_*` até o contract (#64, D-U7)"""


@runtime_checkable
class VerificationCodeRepository(Protocol):
    """Porta de persistência de códigos de verificação"""

    async def create_and_invalidate_previous(
        self,
        *,
        user_id: int,
        code_hash: str,
        expires_at: datetime,
        now: datetime,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> VerificationCodeEntity:
        """Invalida códigos ativos anteriores do usuário e cria um novo código"""

    async def get_latest_active(
        self,
        user_id: int,
        *,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> VerificationCodeEntity | None:
        """Retorna o código ativo mais recente (`consumed_at IS NULL`) do usuário"""

    async def get_latest_for_user(
        self,
        user_id: int,
        *,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> VerificationCodeEntity | None:
        """Retorna o último código emitido para o usuário (consumido ou não)"""

    async def count_created_since(
        self,
        user_id: int,
        *,
        since: datetime,
        purpose: VerificationPurpose = VerificationPurpose.EMAIL_VERIFICATION,
    ) -> int:
        """Conta quantos códigos foram gerados para o usuário desde `since`"""

    async def increment_attempts(
        self,
        code_id: int,
        *,
        max_attempts: int,
        now: datetime,
    ) -> VerificationCodeEntity:
        """Incrementa `attempts` atomicamente; ao atingir `max_attempts`, marca `consumed_at`"""

    async def mark_consumed(
        self,
        code_id: int,
        *,
        consumed_at: datetime,
        max_attempts: int | None = None,
        commit: bool = True,
    ) -> bool:
        """Marca o código como consumido condicionalmente; retorna `True` se consumiu"""


@runtime_checkable
class RefreshTokenRepository(Protocol):
    """Porta de persistência de refresh tokens"""

    async def create(
        self,
        *,
        user_id: int,
        tenant_id: int,
        token_hash: str,
        family_id: uuid.UUID,
        expires_at: datetime,
        created_ip: str | None,
        user_agent: str | None,
        now: datetime,
    ) -> RefreshTokenEntity:
        """Persiste um novo refresh token, já no tenant da sessão (#103)"""

    async def get_by_hash(self, token_hash: str) -> RefreshTokenEntity | None:
        """Busca um refresh token pelo seu hash SHA-256"""

    async def rotate_token(
        self,
        *,
        current_token_id: int,
        user_id: int,
        tenant_id: int,
        new_token_hash: str,
        family_id: uuid.UUID,
        expires_at: datetime,
        created_ip: str | None,
        user_agent: str | None,
        now: datetime,
    ) -> RefreshTokenEntity | None:
        """Revoga condicionalmente o token atual (`rotated`) e cria o sucessor na transação

        `tenant_id` é o do sucessor e também a condição: se a sessão mudou de tenant depois da
        leitura, nada é escrito. `None` = nada escrito, com a transação desfeita.
        """

    async def switch_tenant(
        self, *, token_id: int, user_id: int, family_id: uuid.UUID, tenant_id: int, now: datetime
    ) -> bool:
        """Grava o tenant no refresh token apresentado, se ainda vivo; **sem COMMIT** (#105)

        `False` se esse token já foi rotacionado, revogado ou venceu.
        """

    async def revoke(
        self,
        token_id: int,
        *,
        reason: RevokeReason,
        revoked_at: datetime,
    ) -> None:
        """Revoga um refresh token específico"""

    async def revoke_in_tenant(
        self, token_id: int, *, tenant_id: int, reason: RevokeReason, revoked_at: datetime
    ) -> bool:
        """Revoga o token só se está vivo e ainda no `tenant_id` lido (COMMIT); `False` = não
        revogou nada (#105)"""

    async def revoke_all_for_user(
        self,
        user_id: int,
        *,
        reason: RevokeReason,
        revoked_at: datetime,
        exclude_token_hash: str | None = None,
        exclude_family_id: uuid.UUID | None = None,
    ) -> int:
        """Revoga os refresh tokens ativos do usuário (preservando opcionalmente a sessão atual)"""

    async def revoke_for_tenant_member(
        self,
        *,
        user_id: int,
        tenant_id: int,
        reason: RevokeReason,
        revoked_at: datetime,
    ) -> int:
        """Revoga as sessões ativas da pessoa num tenant; **sem COMMIT** (#104)"""


@runtime_checkable
class PasswordResetTokenRepository(Protocol):
    """Porta de persistência dos tokens de redefinição de senha"""

    async def create_and_invalidate_previous(
        self,
        *,
        user_id: int,
        token_hash: str,
        expires_at: datetime,
        requested_ip: str | None,
        now: datetime,
    ) -> PasswordResetTokenEntity:
        """Consome os tokens ativos do usuário e cria o novo na mesma transação"""

    async def consume(
        self,
        token_hash: str,
        *,
        now: datetime,
        commit: bool = True,
    ) -> PasswordResetTokenEntity | None:
        """Marca `consumed_at` só se o token está ativo e no prazo; `None` se não consumiu"""

    async def get_by_hash(
        self,
        token_hash: str,
        *,
        for_update: bool = False,
    ) -> PasswordResetTokenEntity | None:
        """Busca o token pelo SHA-256, consumido ou não (opcionalmente com `FOR UPDATE`)"""


@runtime_checkable
class SecretCipher(Protocol):
    """Cifra simétrica autenticada do segredo TOTP em repouso (#18)"""

    def encrypt(self, plaintext: bytes) -> bytes: ...

    def decrypt(self, ciphertext: bytes) -> bytes:
        """Levanta erro se a cifra foi adulterada ou é de outra chave"""


@runtime_checkable
class TotpGenerator(Protocol):
    """TOTP de 6 dígitos em passos de 30 s (RFC 6238)"""

    def new_secret(self) -> str:
        """Segredo aleatório em base32"""

    def provisioning_uri(self, secret: str, *, account: str, issuer: str) -> str:
        """URI `otpauth://` que os apps autenticadores leem do QR Code"""

    def matching_step(self, secret: str, code: str, *, now: datetime) -> int | None:
        """Passo (janela ±1) em que o código confere, ou `None`"""


@runtime_checkable
class MfaRepository(Protocol):
    """Porta de persistência do TOTP e dos códigos de recuperação"""

    async def get(self, user_id: int) -> UserMfaEntity | None: ...

    async def save_pending_secret(self, user_id: int, *, secret_enc: bytes, now: datetime) -> bool:
        """Grava ou troca o segredo enquanto o TOTP não foi ativado; `False` se já está ativo"""

    async def enable(
        self,
        user_id: int,
        *,
        last_step: int,
        recovery_code_hashes: list[str],
        now: datetime,
    ) -> bool:
        """Ativa o TOTP e grava os códigos de recuperação; `False` se já estava ativo"""

    async def advance_step(self, user_id: int, *, step: int, now: datetime) -> bool:
        """Aceita o passo só se for maior que o último usado (anti-replay atômico)"""

    async def consume_recovery_code(self, user_id: int, *, code_hash: str, now: datetime) -> bool:
        """Marca `used_at` se o código existe e não foi usado; `True` se consumiu"""


@runtime_checkable
class MfaChallengeRepository(Protocol):
    """Porta de persistência dos desafios de MFA (estado do `mfa_token`)"""

    async def create(
        self,
        *,
        challenge_id: uuid.UUID,
        user_id: int,
        purpose: MfaChallengePurpose,
        expires_at: datetime,
        created_ip: str | None,
        now: datetime,
    ) -> MfaChallengeEntity: ...

    async def get(self, challenge_id: uuid.UUID) -> MfaChallengeEntity | None: ...

    async def register_failure(
        self, challenge_id: uuid.UUID, *, max_attempts: int, now: datetime
    ) -> MfaChallengeEntity:
        """Soma uma falha atomicamente; ao chegar em `max_attempts`, trava (`consumed_at`)"""

    async def consume(self, challenge_id: uuid.UUID, *, now: datetime) -> bool:
        """Uso único: marca `consumed_at` se ainda aberto; `True` se consumiu"""


@runtime_checkable
class OabRegistrationRepository(Protocol):
    """Porta das inscrições na OAB (`oab_registrations` + `oab_situation_periods`, #64)

    Nunca apaga: a inscrição encerrada vira histórico e o período só ganha `valid_to`.
    Duplicidade vira `OabRegistrationConflictError`, sem revelar a outra conta.
    """

    async def create(
        self,
        *,
        user_id: int,
        uf: OabUf,
        number: str,
        kind: OabRegistrationKind,
        now: datetime,
        status: OabVerificationStatus = OabVerificationStatus.PENDING,
        inscribed_at: date | None = None,
        source: OabPeriodSource = OabPeriodSource.MANUAL,
        commit: bool = True,
    ) -> OabRegistrationEntity:
        """Insere a inscrição e o período `active` aberto, na mesma transação"""

    async def list_for_user(self, user_id: int) -> list[OabRegistrationEntity]:
        """Inscrições da pessoa, da mais antiga para a mais nova"""

    async def get(
        self, registration_id: int, *, for_update: bool = False
    ) -> OabRegistrationEntity | None:
        """Busca por id (com `SELECT ... FOR UPDATE` quando a revisão vai mudar a inscrição)"""

    async def set_review(
        self,
        registration_id: int,
        *,
        status: OabVerificationStatus,
        inscribed_at: date | None,
        now: datetime,
        commit: bool = True,
    ) -> OabRegistrationEntity:
        """Grava o resultado da conferência do operador (`verified_at` = quando conferiu)"""

    async def change_situation(
        self,
        registration_id: int,
        *,
        situation: OabPeriodSituation,
        source: OabPeriodSource,
        now: datetime,
        commit: bool = True,
    ) -> OabRegistrationEntity:
        """Fecha o período aberto e abre outro; sem mudança se a situação for a mesma"""


@runtime_checkable
class OrganizationRepository(Protocol):
    """Porta dos tenants e vínculos (`tenants`, `person_tenants`, `organizations`,
    `organization_memberships`, #103; ADR-026/027)

    Os métodos da #104 (organização e membros) não fazem COMMIT: o caso de uso fecha a unidade
    com `commit()` ou `rollback()`. Todos os repositórios da requisição dividem a mesma sessão,
    então o `commit()` daqui leva junto a revogação feita no `RefreshTokenRepository`. Um deadlock
    vira `TransientConflictError`, já com a transação desfeita.
    """

    async def create_personal_tenant(
        self, *, user_id: int, now: datetime, commit: bool = False
    ) -> int:
        """Cria o tenant `person` e o `person_tenants` com `id = user_id` (invariante com CHECK,
        r2); devolve o `tenant_id`"""

    async def ensure_personal_tenant(self, *, user_id: int, now: datetime) -> tuple[int, bool]:
        """Tenant pessoal do usuário, criando-o se faltar (cadastro na janela do deploy, r2)

        Devolve `(tenant_id, criado)`. Sem COMMIT: chamar antes de qualquer outra escrita da
        transação, porque um 1062 (outra requisição criou antes) desfaz a transação e relê.
        """

    async def personal_tenant_of(self, user_id: int) -> int | None:
        """`tenant_id` da conta pessoal do usuário, ou `None` se o invariante foi violado"""

    async def add_member(
        self,
        *,
        organization_id: int,
        user_id: int,
        role: Role,
        added_by_user_id: int | None,
        now: datetime,
        commit: bool = True,
    ) -> None:
        """Cria o vínculo; o segundo do mesmo par vira `AlreadyMemberError` (PK)"""

    async def create_organization(
        self,
        *,
        cnpj: str,
        legal_name: str,
        trade_name: str | None,
        created_by_user_id: int,
        now: datetime,
    ) -> OrganizationEntity:
        """Cria o tenant `legal_entity`, a organização e o vínculo `admin` do criador

        CNPJ repetido vira `CnpjAlreadyRegisteredError`, com a transação desfeita.
        """

    async def list_for_user(self, user_id: int) -> list[tuple[OrganizationEntity, Role]]:
        """Organizações de que a pessoa é membro, com o papel dela, por razão social"""

    async def lock_organization(self, organization_id: int) -> list[MembershipEntity] | None:
        """Trava a organização e os vínculos até o fim da transação (`FOR UPDATE`)

        Devolve os vínculos atuais, ou `None` se a organização não existe. Toda decisão sobre
        papéis sai desta lista, nunca de uma leitura anterior.
        """

    async def lock_membership_shared(self, organization_id: int, user_id: int) -> Role | None:
        """Trava a organização e o vínculo em modo compartilhado (`FOR SHARE`) até o fim da
        transação e devolve o papel; `None` se a pessoa não é membro (#105)

        Refreshes não se bloqueiam entre si; as mutações de membros (`lock_organization`) esperam.
        """

    async def members_with_users(self, organization_id: int) -> list[MemberView]:
        """Membros com nome e e-mail, admins primeiro; leitura sem lock"""

    async def update_role(
        self, organization_id: int, user_id: int, *, role: Role, now: datetime
    ) -> None: ...

    async def remove_member(self, organization_id: int, user_id: int) -> None:
        """Apaga o vínculo (o §7 permite DELETE só nesta tabela)"""

    async def commit(self) -> None: ...

    async def rollback(self) -> None:
        """Desfaz a transação e solta os locks"""
