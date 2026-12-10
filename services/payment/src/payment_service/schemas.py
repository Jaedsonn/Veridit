"""Contratos HTTP do payment; mensagens em PT-BR por campo (a web as mostra no formulário)"""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from payment_service.domain import (
    UFS,
    Billing,
    CreditPackage,
    LedgerEntry,
    LedgerReason,
    Order,
    OrderStatus,
    PaymentMethod,
    cep_digits,
    cpf_digits,
    phone_digits,
)
from veriditi_common.tenancy import (
    MAX_TENANT_ID,
    ORG_TENANT_ID_FLOOR,
    InvalidTenantContext,
    Role,
    build_tenant_context,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True)]
_EMAIL = TypeAdapter(EmailStr)


def _invalid(message: str) -> PydanticCustomError:
    """Sem o prefixo "Value error, " do ValueError: a web mostra a mensagem como está"""
    return PydanticCustomError("invalid", message)


def _required(value: str, message: str, max_length: int) -> str:
    if not value:
        raise _invalid(message)
    if len(value) > max_length:
        raise _invalid(f"Use no máximo {max_length} caracteres.")
    return value


class BillingIn(BaseModel):
    """Dados da compra do Apêndice A"""

    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)

    name: Text
    email: Text
    phone: Text
    cpf: Text = Field(repr=False)
    cep: Text
    street: Text
    number: Text
    complement: Text | None = None
    district: Text
    city: Text
    state: Text

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _required(value, "Informe o nome completo.", 120)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        cleaned = value.lower()
        try:
            _EMAIL.validate_python(cleaned)
        except ValidationError:
            raise _invalid("Informe um e-mail válido.") from None
        if len(cleaned) > 255:
            raise _invalid("Use no máximo 255 caracteres.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str) -> str:
        digits = phone_digits(value)
        if digits is None:
            raise _invalid("Informe o telefone com DDD.")
        return digits

    @field_validator("cpf")
    @classmethod
    def _cpf(cls, value: str) -> str:
        digits = cpf_digits(value)
        if digits is None:
            raise _invalid("CPF inválido.")
        return digits

    @field_validator("cep")
    @classmethod
    def _cep(cls, value: str) -> str:
        digits = cep_digits(value)
        if digits is None:
            raise _invalid("Informe o CEP com 8 dígitos.")
        return digits

    @field_validator("street")
    @classmethod
    def _street(cls, value: str) -> str:
        return _required(value, "Informe o endereço.", 120)

    @field_validator("number")
    @classmethod
    def _number(cls, value: str) -> str:
        return _required(value, "Informe o número (ou S/N).", 10)

    @field_validator("complement")
    @classmethod
    def _complement(cls, value: str | None) -> str | None:
        if not value:
            return None
        return _required(value, "", 60)

    @field_validator("district")
    @classmethod
    def _district(cls, value: str) -> str:
        return _required(value, "Informe o bairro.", 60)

    @field_validator("city")
    @classmethod
    def _city(cls, value: str) -> str:
        return _required(value, "Informe a cidade.", 60)

    @field_validator("state")
    @classmethod
    def _state(cls, value: str) -> str:
        uf = value.upper()
        if uf not in UFS:
            raise _invalid("Escolha o estado.")
        return uf

    def to_domain(self) -> Billing:
        return Billing(
            name=self.name,
            email=self.email,
            phone=self.phone,
            cpf=self.cpf,
            cep=self.cep,
            street=self.street,
            number=self.number,
            complement=self.complement,
            district=self.district,
            city=self.city,
            state=self.state,
        )


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)

    package_code: Annotated[str, StringConstraints(min_length=1, max_length=20)]
    billing: BillingIn
    # PIX na plataforma (padrão, ADR-013) ou Checkout Pro do Mercado Pago (ADR-029)
    payment_method: PaymentMethod = PaymentMethod.PIX


class PackageOut(BaseModel):
    code: str
    name: str
    credits: int
    unit_price_cents: int
    price_cents: int
    currency: str
    benefits: str
    highlight: bool

    @classmethod
    def of(cls, package: CreditPackage) -> "PackageOut":
        return cls(
            code=package.code,
            name=package.name,
            credits=package.credits,
            unit_price_cents=package.unit_price_cents,
            price_cents=package.price_cents,
            currency=package.currency,
            benefits=package.benefits,
            highlight=package.highlight,
        )


class BillingOut(BaseModel):
    name: str
    email: str
    phone: str
    cpf_masked: str
    cep: str
    street: str
    number: str
    complement: str | None
    district: str
    city: str
    state: str


class OrderPackageOut(BaseModel):
    code: str
    name: str


class OrderOut(BaseModel):
    id: uuid.UUID
    status: OrderStatus
    package: OrderPackageOut
    credits: int
    amount_cents: int
    currency: str = "BRL"
    provider: str
    pix_copy_paste: str | None
    payment_method: PaymentMethod
    # Só no Checkout Pro: a web redireciona para cá (apenas hosts conhecidos, contra open redirect)
    checkout_url: str | None
    # SVG do QR Code; só enquanto o pedido espera pagamento
    pix_qr_svg: str | None
    billing: BillingOut
    expires_at: datetime
    paid_at: datetime | None
    created_at: datetime

    @classmethod
    def of(cls, order: Order, qr_svg: str | None) -> "OrderOut":
        b = order.billing
        return cls(
            id=order.id,
            status=order.status,
            package=OrderPackageOut(code=order.package_code, name=order.package_name),
            credits=order.credits,
            amount_cents=order.amount_cents,
            provider=order.provider,
            pix_copy_paste=order.pix_copy_paste,
            payment_method=order.payment_method,
            checkout_url=order.checkout_url if order.status is OrderStatus.PENDING else None,
            pix_qr_svg=qr_svg,
            billing=BillingOut(
                name=b.name,
                email=b.email,
                phone=b.phone,
                cpf_masked=b.cpf_masked,
                cep=b.cep,
                street=b.street,
                number=b.number,
                complement=b.complement,
                district=b.district,
                city=b.city,
                state=b.state,
            ),
            expires_at=order.expires_at,
            paid_at=order.paid_at,
            created_at=order.created_at,
        )


class ConfirmationOut(BaseModel):
    order: OrderOut
    balance: int


class BalanceOut(BaseModel):
    balance: int


class LedgerEntryOut(BaseModel):
    id: int
    # Quem agiu: a organização vê quem gastou (e quem comprou)
    actor_user_id: int
    delta: int
    reason: LedgerReason
    reference_id: str
    balance_after: int
    created_at: datetime

    @classmethod
    def of(cls, entry: LedgerEntry) -> "LedgerEntryOut":
        return cls(
            id=entry.id,
            actor_user_id=entry.actor_user_id,
            delta=entry.delta,
            reason=entry.reason,
            reference_id=entry.reference_id,
            balance_after=entry.balance_after,
            created_at=entry.created_at,
        )


class StatementOut(BaseModel):
    balance: int
    entries: list[LedgerEntryOut]
    # id a passar em ?cursor= para a próxima página; null quando não há mais movimentos
    next_cursor: int | None = None


# Referência de débito e estorno: o id da captura (UUID) ou outro id opaco do chamador
Reference = Annotated[
    str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
]


def _check_tenant_of_actor(tenant_id: int, actor_user_id: int) -> None:
    """A regra única da lib: o tenant pessoal é o do próprio usuário. Organização não tem banco
    aqui para conferir o vínculo: quem confia é o token interno, como nas rotas do gateway"""
    try:
        build_tenant_context(actor_user_id, tenant_id, Role.ADMIN.value)
    except InvalidTenantContext as exc:
        raise _invalid(f"tenant_id incoerente com actor_user_id: {exc}") from None


TenantId = Annotated[int, Field(ge=1, le=MAX_TENANT_ID)]


class DebitIn(BaseModel):
    """Débito pedido pela captura (#29) pela rede interna, na carteira do tenant do contexto"""

    model_config = ConfigDict(extra="forbid")

    tenant_id: TenantId
    # Quem agiu (o `X-User-Id` que a captura recebe do gateway): vai para o ledger
    actor_user_id: int = Field(gt=0, lt=ORG_TENANT_ID_FLOOR)
    amount: int = Field(gt=0, le=10_000)
    reference_id: Reference
    # E-mail da pessoa (o gateway repassa em X-User-Email): sem ele não há aviso de saldo baixo
    notify_email: EmailStr | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def _coherent_tenant(self) -> "DebitIn":
        _check_tenant_of_actor(self.tenant_id, self.actor_user_id)
        return self


class RefundIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: TenantId
    reference_id: Reference


class CreditMovementOut(BaseModel):
    entry: LedgerEntryOut
    balance: int
    replayed: bool
