from functools import lru_cache

from veriditi_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "monitoring"
    db_name: str = "veriditi_logs"

    # Âncora diária da trilha (#34): para quem vai o e-mail, separado por vírgula
    audit_admin_emails: str = ""
    # Porta do `make dev`; no compose é http://notification:8000
    notification_url: str = "http://localhost:8002"

    @property
    def admin_emails(self) -> list[str]:
        return [e.strip() for e in self.audit_admin_emails.split(",") if e.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
