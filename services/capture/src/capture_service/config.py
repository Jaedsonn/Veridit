"""Configurações do serviço de Captura (API e worker usam as mesmas)"""

from functools import lru_cache

from pydantic import Field

from veriditi_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "capture"
    db_user: str = "capture_svc"

    # Portas do `make dev`; no compose são http://<serviço>:8000
    monitoring_url: str = "http://localhost:8003"
    notification_url: str = "http://localhost:8002"
    payment_url: str = "http://localhost:8004"
    storage_url: str = "http://localhost:8005"
    redis_url: str = "redis://localhost:6379/0"

    # Créditos por captura; o valor cobrado fica gravado em captures.credits_charged
    capture_price_screenshot: int = Field(default=1, ge=1, le=100)
    capture_price_video: int = Field(default=3, ge=1, le=100)

    # Fila capture:jobs (#40): 2 tentativas e o tempo de cada tipo
    capture_max_tries: int = Field(default=2, ge=1, le=5)
    screenshot_timeout_seconds: int = Field(default=60, ge=5, le=600)
    video_timeout_seconds: int = Field(default=180, ge=10, le=900)
    capture_retry_delay_seconds: int = Field(default=5, ge=0, le=300)
    # Capturas simultâneas por worker: cada uma abre uma aba do Chromium (memória)
    capture_concurrency: int = Field(default=2, ge=1, le=16)
    # IP público de saída para o manifest; vazio usa o da interface (atrás de NAT, configure)
    capture_egress_ip: str | None = None
    # Vídeo acima disso (#31) não é guardado: a captura falha e os créditos voltam
    max_video_mb: int = Field(default=100, ge=1, le=2048)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
