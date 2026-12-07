"""Schemas de data de cada e-mail; um template novo entra aqui e em templates/<nome>/"""

import unicodedata
import uuid
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    StrictInt,
    StringConstraints,
)

from notification_service.registry import TemplateRegistry, TemplateSpec
from veriditi_common.notifications import NotificationTemplate

# Controle (CR, LF, TAB, NUL, DEL) e separadores de linha e parágrafo (U+2028, U+2029)
_BREAKING_CATEGORIES = frozenset({"Cc", "Zl", "Zp"})


def _normalize_name(value: object) -> object:
    """Normaliza em vez de recusar: o auth só apara, e um 422 aqui prenderia a conta em pending"""
    if not isinstance(value, str):
        return value
    spaced = "".join(
        " " if unicodedata.category(char) in _BREAKING_CATEGORIES else char for char in value
    )
    return " ".join(spaced.split())


# 120 é o tamanho de users.name (docs/banco-de-dados.md §5.1); o BeforeValidator roda antes
# Vazio depois de normalizar passa: o template cai no "Olá!" em vez de prender a conta em pending
DisplayName = Annotated[
    str,
    StringConstraints(max_length=120),
    BeforeValidator(_normalize_name),
]


class TemplateData(BaseModel):
    """Base dos schemas: campo extra é erro e o 422 não repete o valor recebido"""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class EmailVerificationData(TemplateData):
    name: DisplayName
    # Texto com 6 dígitos: int perderia o zero à esquerda (§5.2)
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]
    expires_in_minutes: Annotated[StrictInt, Field(ge=1, le=1440)]


class WelcomeData(TemplateData):
    name: DisplayName


class PasswordResetData(TemplateData):
    name: DisplayName
    # secrets.token_urlsafe(32): 43 caracteres base64url, que entram no link sem escape
    token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")] = Field(repr=False)
    expires_in_minutes: Annotated[StrictInt, Field(ge=1, le=1440)]


class PasswordChangedData(TemplateData):
    name: DisplayName


class CreditsLowData(TemplateData):
    """Saldo depois do débito de uma captura (#24); o pagamento não conhece o nome da pessoa"""

    balance: Annotated[StrictInt, Field(ge=0)]


SixDigits = Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]
Credits = Annotated[StrictInt, Field(ge=0, le=100_000)]
# Título do registro (REQ08) e URL capturada: só texto no e-mail, nunca link clicável
RecordTitle = Annotated[
    str, StringConstraints(min_length=1, max_length=120), BeforeValidator(_normalize_name)
]
CapturedUrl = Annotated[HttpUrl, Field(max_length=2048)]


class MfaCodeData(TemplateData):
    """Código do segundo fator por e-mail (#18)"""

    name: DisplayName
    code: SixDigits
    expires_in_minutes: Annotated[StrictInt, Field(ge=1, le=60)]


class PaymentReceiptData(TemplateData):
    """Comprovante da compra de créditos (REQ07), enviado só na confirmação do pagamento"""

    name: DisplayName
    package: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    credits: Credits
    amount_cents: Annotated[StrictInt, Field(gt=0)]
    paid_at: AwareDatetime
    order_id: uuid.UUID


class CaptureReceiptData(TemplateData):
    """Captura concluída (REQ10 gravação, REQ11b captura de tela): assunto e texto por tipo.

    O link da prova é montado aqui com o WEB_URL e o evidence_id: o produtor não manda URL,
    então nenhum e-mail do Veriditi aponta para um endereço escolhido por outro serviço.
    """

    name: DisplayName = ""
    title: RecordTitle
    url: CapturedUrl
    type: Literal["screenshot", "video"]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    evidence_id: uuid.UUID
    captured_at: AwareDatetime


class CaptureFailedData(TemplateData):
    """Captura que falhou depois das tentativas; os créditos voltaram para a carteira (#29)"""

    name: DisplayName = ""
    title: RecordTitle
    url: CapturedUrl
    type: Literal["screenshot", "video"]
    reason: Annotated[
        str, StringConstraints(min_length=1, max_length=200), BeforeValidator(_normalize_name)
    ]
    refunded_credits: Credits


HashHex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class AuditAnchorData(TemplateData):
    """Resultado da verificação diária da trilha (#34), para os admins (AUDIT_ADMIN_EMAILS)"""

    checked_at: AwareDatetime
    valid: bool
    checked: Annotated[StrictInt, Field(ge=0)]
    last_id: Annotated[StrictInt, Field(ge=1)] | None = None
    last_hash: HashHex | None = None
    broken_id: Annotated[StrictInt, Field(ge=1)] | None = None
    reason: Literal["hash", "prev_hash", "head"] | None = None


def build_registry() -> TemplateRegistry:
    return TemplateRegistry(
        [
            TemplateSpec(NotificationTemplate.EMAIL_VERIFICATION.value, EmailVerificationData),
            TemplateSpec(NotificationTemplate.WELCOME.value, WelcomeData),
            TemplateSpec(NotificationTemplate.PASSWORD_RESET.value, PasswordResetData),
            TemplateSpec(NotificationTemplate.PASSWORD_CHANGED.value, PasswordChangedData),
            TemplateSpec(NotificationTemplate.CREDITS_LOW.value, CreditsLowData),
            TemplateSpec(NotificationTemplate.MFA_CODE.value, MfaCodeData),
            TemplateSpec(NotificationTemplate.PAYMENT_RECEIPT.value, PaymentReceiptData),
            TemplateSpec(NotificationTemplate.CAPTURE_RECEIPT.value, CaptureReceiptData),
            TemplateSpec(NotificationTemplate.CAPTURE_FAILED.value, CaptureFailedData),
            TemplateSpec(NotificationTemplate.AUDIT_ANCHOR.value, AuditAnchorData),
        ]
    )
