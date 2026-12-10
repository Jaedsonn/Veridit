"""Configurações do serviço de Pagamento"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator

from veriditi_common.settings import ServiceSettings

MERCADOPAGO_MIN_TTL_MINUTES = 30


class Settings(ServiceSettings):
    service_name: str = "payment"
    db_user: str = "payment_svc"

    # Porta do `make dev`; no compose é http://monitoring:8000
    monitoring_url: str = "http://localhost:8003"
    # Porta do `make dev`; no compose é http://notification:8000
    notification_url: str = "http://localhost:8002"

    # Saldo a partir do qual um débito avisa por e-mail que os créditos estão acabando (#24)
    credits_low_threshold: int = Field(default=1, ge=0)

    payment_provider: Literal["sandbox", "mercadopago"] = "sandbox"
    # Validade da cobrança PIX (#22); o Mercado Pago aceita de 30 minutos a 30 dias
    order_ttl_minutes: int = Field(default=30, ge=1, le=1440)

    # Mercado Pago (#23): credencial só por variável de ambiente ou Secret, nunca versionada
    mercadopago_access_token: SecretStr | None = None
    mercadopago_webhook_secret: SecretStr | None = None
    mercadopago_api_url: str = "https://api.mercadopago.com"
    # Checkout Pro com credenciais de teste abre o `sandbox_init_point` em vez do `init_point`
    mercadopago_use_sandbox_checkout: bool = False
    # Origem pública do gateway (ex.: https://app.veriditi.com.br): monta a URL do webhook
    public_base_url: str | None = None

    # Dados do recebedor no BR Code do sandbox
    pix_key: str = Field(default="pagamentos@veriditi.app", min_length=1, max_length=77)
    pix_merchant_name: str = Field(default="VERIDITI SANDBOX", min_length=1, max_length=25)
    pix_merchant_city: str = Field(default="SALVADOR", min_length=1, max_length=15)

    @field_validator("mercadopago_access_token", "mercadopago_webhook_secret", mode="before")
    @classmethod
    def _empty_secret_is_missing(cls, value: object) -> object:
        return None if value == "" else value

    @model_validator(mode="after")
    def _mercadopago_needs_credentials(self) -> "Settings":
        if self.payment_provider != "mercadopago":
            return self
        if self.mercadopago_access_token is None or self.mercadopago_webhook_secret is None:
            raise ValueError(
                "PAYMENT_PROVIDER=mercadopago exige MERCADOPAGO_ACCESS_TOKEN e "
                "MERCADOPAGO_WEBHOOK_SECRET"
            )
        if self.order_ttl_minutes < MERCADOPAGO_MIN_TTL_MINUTES:
            raise ValueError(
                f"ORDER_TTL_MINUTES precisa ser >= {MERCADOPAGO_MIN_TTL_MINUTES} com o "
                "Mercado Pago (validade mínima do PIX)"
            )
        if not self.public_base_url:
            raise ValueError("PAYMENT_PROVIDER=mercadopago exige PUBLIC_BASE_URL (URL do webhook)")
        return self

    @property
    def webhook_url(self) -> str | None:
        if not self.public_base_url:
            return None
        return f"{self.public_base_url.rstrip('/')}/api/webhooks/payments/{self.payment_provider}"

    @property
    def sandbox(self) -> bool:
        return self.payment_provider == "sandbox"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
