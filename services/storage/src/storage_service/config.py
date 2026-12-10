"""Configurações do serviço de Armazenamento"""

from functools import lru_cache
from importlib.metadata import version
from typing import Final

from pydantic import Field, SecretStr

from veriditi_common.settings import ServiceSettings

MIB: Final = 1024 * 1024


class Settings(ServiceSettings):
    service_name: str = "storage"
    db_user: str = "storage_svc"

    # Porta do `make dev`; no compose é http://monitoring:8000
    auth_url: str = "http://localhost:8001"
    monitoring_url: str = "http://localhost:8003"
    # Vai no README do pacote da prova, para conferir em /verificar
    web_url: str = "http://localhost:3000"

    # MinIO (#26). As chaves têm o mesmo nome do .env que o minio-init usa para criar o usuário
    storage_s3_endpoint: str = "http://localhost:9000"
    storage_s3_region: str = "us-east-1"
    storage_s3_access_key: str = "storage-svc"
    storage_s3_secret_key: SecretStr | None = None
    evidence_bucket: str = "evidences"

    # O S3 recusa parte menor que 5 MiB (menos a última); a memória por envio fica nisso
    upload_part_bytes: int = Field(default=8 * MIB, ge=5 * MIB, le=512 * MIB)
    # Teto por arquivo: um vídeo de captura longo cabe com folga
    max_evidence_file_bytes: int = Field(default=2048 * MIB, ge=1)
    # Arquivo enviado à verificação pública (RF17); a web manda só o hash
    max_verify_file_bytes: int = Field(default=200 * MIB, ge=1)
    # Vai no manifest de cada prova
    system_version: str = Field(default_factory=lambda: version("storage-service"))

    @property
    def s3_secret_key(self) -> str:
        if self.storage_s3_secret_key is None:
            raise RuntimeError("STORAGE_S3_SECRET_KEY não definido")
        return self.storage_s3_secret_key.get_secret_value()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
