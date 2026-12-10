"""Exceções de domínio do serviço de Autenticação"""


class DomainError(Exception):
    """Classe base para erros de regra de negócio do domínio de autenticação"""

    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


class AlreadyRegisteredError(DomainError):
    """Dado único já cadastrado (`409` com `code` por campo); a #61 troca por resposta uniforme"""


class EmailAlreadyRegisteredError(AlreadyRegisteredError):
    """E-mail já cadastrado na base (`409 Conflict`)"""

    def __init__(self, email: str) -> None:
        super().__init__(
            code="email_already_registered",
            message="Este e-mail já está cadastrado.",
            field="email",
        )
        self.email = email


class CpfAlreadyRegisteredError(AlreadyRegisteredError):
    """CPF já cadastrado (`409 Conflict`); nunca carrega o CPF"""

    def __init__(self) -> None:
        super().__init__(
            code="cpf_already_registered",
            message="Este CPF já está cadastrado.",
            field="cpf",
        )


class InvalidFieldError(DomainError):
    """Campo recusado por regra de domínio (`422`, no formato de validação)"""

    def __init__(self, code: str, message: str, *, field: str) -> None:
        super().__init__(code=code, message=message, field=field)


class InvalidCpfError(InvalidFieldError):
    """CPF com formato ou dígitos verificadores inválidos; nunca carrega o valor"""

    def __init__(self) -> None:
        super().__init__(code="invalid_cpf", message="CPF inválido.", field="cpf")


class InvalidOabError(InvalidFieldError):
    """Inscrição na OAB inválida ou incoerente com o tipo de conta"""

    def __init__(self, message: str, *, field: str = "oab") -> None:
        super().__init__(code="invalid_oab", message=message, field=field)


class CpfDecryptionError(Exception):
    """Cifra adulterada, de outra chave, de versão desconhecida ou de outra linha; vira 500"""

    def __init__(self) -> None:
        super().__init__("Não foi possível decifrar o CPF")


class WeakPasswordError(DomainError):
    """Senha viola a política de segurança (`422 Unprocessable Entity`)"""

    def __init__(self, message: str, *, field: str = "password") -> None:
        super().__init__(code="weak_password", message=message, field=field)


class VerificationCodeExpiredError(DomainError):
    """Código de verificação expirado, inexistente ou já utilizado (`400 Bad Request`)"""

    def __init__(self) -> None:
        super().__init__(
            code="code_expired",
            message="Código expirado, solicite outro.",
            field="code",
        )


class VerificationCodeTooManyAttemptsError(DomainError):
    """Código bloqueado após atingir o limite de 5 tentativas (`400 Bad Request`)"""

    def __init__(self) -> None:
        super().__init__(
            code="too_many_attempts",
            message="Muitas tentativas com este código. Solicite um novo código.",
            field="code",
        )


class InvalidVerificationCodeError(DomainError):
    """Código informado não confere (`400 Bad Request`)"""

    def __init__(self, attempts_remaining: int) -> None:
        super().__init__(
            code="invalid_code",
            message="Código incorreto.",
            field="code",
        )
        self.attempts_remaining = attempts_remaining


class InvalidCredentialsError(DomainError):
    """E-mail ou senha inválidos no login (`401 Unauthorized`)"""

    def __init__(self) -> None:
        super().__init__(
            code="invalid_credentials",
            message="E-mail ou senha incorretos.",
        )


class EmailNotVerifiedError(DomainError):
    """Tentativa de login em conta ainda pendente de verificação (`403 Forbidden`)"""

    def __init__(self) -> None:
        super().__init__(
            code="email_not_verified",
            message="Confirme seu e-mail antes de entrar.",
        )


class AccountBlockedError(DomainError):
    """Tentativa de uso de conta bloqueada (`403 Forbidden`)"""

    def __init__(self) -> None:
        super().__init__(
            code="account_blocked",
            message="Esta conta está bloqueada.",
        )


class InvalidRefreshTokenError(DomainError):
    """Refresh token inexistente ou expirado (`401 Unauthorized`)"""

    def __init__(self) -> None:
        super().__init__(
            code="invalid_refresh",
            message="Sessão inválida ou expirada.",
        )


class RefreshTokenReuseDetectedError(DomainError):
    """Reuso de refresh token já revogado detectado (`401 Unauthorized`)"""

    def __init__(self) -> None:
        super().__init__(
            code="refresh_reuse_detected",
            message="Sessão revogada por segurança.",
        )


class UserNotFoundError(DomainError):
    """Usuário não encontrado (`404 Not Found`)"""

    def __init__(self) -> None:
        super().__init__(
            code="user_not_found",
            message="Usuário não encontrado.",
        )


class InvalidCurrentPasswordError(DomainError):
    """Senha atual incorreta na troca de senha (`400 Bad Request`)"""

    def __init__(self) -> None:
        super().__init__(
            code="invalid_current_password",
            message="A senha atual está incorreta.",
            field="current_password",
        )


class InvalidResetTokenError(DomainError):
    """Link de redefinição malformado, inexistente, expirado, usado ou substituído (`400`)"""

    def __init__(self) -> None:
        super().__init__(
            code="invalid_reset_token",
            message="Link inválido ou expirado. Solicite um novo.",
            field="token",
        )


class InvalidMfaTokenError(DomainError):
    """`mfa_token` inválido, expirado, já usado ou de outra etapa (`401`): volta ao login"""

    def __init__(self) -> None:
        super().__init__(
            code="invalid_mfa_token",
            message="A verificação expirou. Entre novamente.",
        )


class MfaLockedError(DomainError):
    """5 códigos errados no mesmo `mfa_token`: ele deixa de valer (`401`)"""

    def __init__(self) -> None:
        super().__init__(
            code="mfa_locked",
            message="Muitas tentativas com código incorreto. Entre novamente.",
        )


class InvalidMfaCodeError(DomainError):
    """Código do 2º fator não confere (`400`); `None` quando não há limite (setup com sessão)"""

    def __init__(self, attempts_remaining: int | None) -> None:
        super().__init__(code="invalid_mfa_code", message="Código incorreto.", field="code")
        self.attempts_remaining = attempts_remaining


class MfaSetupNotStartedError(DomainError):
    """Confirmação sem `POST /auth/mfa/totp/setup` antes (`400`)"""

    def __init__(self) -> None:
        super().__init__(
            code="mfa_setup_not_started",
            message="Gere o QR Code antes de confirmar o código.",
        )


class MfaAlreadyEnabledError(DomainError):
    """Setup de quem já tem o TOTP ativo (`409`)"""

    def __init__(self) -> None:
        super().__init__(
            code="mfa_already_enabled",
            message="A verificação em duas etapas já está ativa nesta conta.",
        )


class OabRegistrationConflictError(DomainError):
    """Inscrição na OAB que colide com outra da mesma pessoa ou com uma verificada (`409`)

    Nunca diz qual conta tem a outra inscrição (D-U6): o número de outra conta vira
    reivindicação pendente, não erro.
    """


class OabAlreadyClaimedError(OabRegistrationConflictError):
    def __init__(self) -> None:
        super().__init__(code="oab_already_claimed", message="Você já informou esta inscrição.")


class OabActiveInUfError(OabRegistrationConflictError):
    def __init__(self) -> None:
        super().__init__(
            code="oab_registration_conflict",
            message="Você já tem uma inscrição ativa nesta seccional.",
        )


class OabPrincipalExistsError(OabRegistrationConflictError):
    def __init__(self) -> None:
        super().__init__(
            code="principal_exists",
            message="Para mudar de seccional, peça a transferência.",
        )


class OabVerifiedElsewhereError(OabRegistrationConflictError):
    """Só na revisão do operador: a mesma inscrição já está verificada em outra conta"""

    def __init__(self) -> None:
        super().__init__(
            code="oab_already_verified",
            message="Esta inscrição já está verificada em outra conta.",
        )


class OabRegistrationNotFoundError(DomainError):
    """Inscrição inexistente (só a CLI do operador procura por id)"""

    def __init__(self) -> None:
        super().__init__(code="oab_registration_not_found", message="Inscrição não encontrada.")


class InvalidOabReviewError(DomainError):
    """Revisão incoerente pedida pelo operador (ex.: verificar sem a data da inscrição)"""

    def __init__(self, message: str) -> None:
        super().__init__(code="invalid_oab_review", message=message)


class AlreadyMemberError(DomainError):
    """A pessoa já tem vínculo com a organização (PK de `organization_memberships`, #103)

    Vira o `409 already_member` da API de membros (#104).
    """

    def __init__(self) -> None:
        super().__init__(code="already_member", message="Esta pessoa já é membro da organização.")


class InvalidCnpjError(InvalidFieldError):
    """CNPJ com formato ou dígitos verificadores inválidos; nunca carrega o valor"""

    def __init__(self) -> None:
        super().__init__(code="invalid_cnpj", message="CNPJ inválido.", field="cnpj")


class OrganizationNotFoundError(DomainError):
    """Organização inexistente ou de que a pessoa não é membro (`404`, a mesma resposta)"""

    def __init__(self) -> None:
        super().__init__(code="organization_not_found", message="Organização não encontrada.")


class MemberNotFoundError(DomainError):
    """A pessoa informada não é membro da organização (`404`)"""

    def __init__(self) -> None:
        super().__init__(code="member_not_found", message="Membro não encontrado.")


class LastAdminError(DomainError):
    """Remover, rebaixar ou sair deixaria a organização sem admin (`409`)"""

    def __init__(self) -> None:
        super().__init__(
            code="last_admin",
            message="A organização precisa de ao menos um administrador.",
        )


class PersonalOrganizationError(DomainError):
    """A conta pessoal não tem membros (`409`)"""

    def __init__(self) -> None:
        super().__init__(
            code="personal_organization",
            message="A conta pessoal não aceita membros.",
        )


class CnpjAlreadyRegisteredError(DomainError):
    """CNPJ já usado por outra organização (`409`); nunca carrega o CNPJ"""

    def __init__(self) -> None:
        super().__init__(code="cnpj_already_registered", message="Este CNPJ já está cadastrado.")


class ForbiddenError(DomainError):
    """Membro sem a permissão que a operação exige (`403`)"""

    def __init__(self) -> None:
        super().__init__(
            code="forbidden",
            message="Você não tem permissão para gerenciar os membros desta organização.",
        )


class NotAMemberError(DomainError):
    """Troca de contexto para tenant alheio ou inexistente (`403`, a mesma resposta)"""

    def __init__(self) -> None:
        super().__init__(code="not_a_member", message="Você não é membro desta organização.")


class TransientConflictError(DomainError):
    """Conflito passageiro no banco (deadlock): a unidade inteira pode ser repetida (`503`)"""

    def __init__(self, db_errno: int | None = None) -> None:
        super().__init__(
            code="try_again",
            message="Não foi possível concluir agora. Tente novamente em instantes.",
        )
        self.db_errno = db_errno
