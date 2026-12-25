from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT = Path(__file__).resolve().parents[min(4, len(Path(__file__).resolve().parents) - 1)]  # repo kökü; imajda ortam değişkenleri verilir
DEV_SECRET = "dev-only-secret-change-me-0123456789abcdef"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "development"  # development | production
    demo_mode: bool = False  # örnek sunucu/müşteri/sipariş tool'ları; production'da açılamaz
    log_level: str = "info"
    default_language: Literal["en", "tr"] = "en"  # dil belirtmeyen istekler ve dil ayarı olmayan kurumlar

    database_url: str = "postgresql://ailon_app:ailon_app_dev@localhost:5432/ailon"
    admin_database_url: str = "postgresql://ailon:ailon_dev_password@localhost:5432/ailon"
    db_pool_size: int = 15
    redis_url: str = ""
    nats_url: str = ""

    storage_backend: str = "local"  # local | s3
    storage_path: str = "/var/lib/ailon/files"
    s3_endpoint: str = ""
    s3_bucket: str = "ailon-files"
    s3_access_key: str = ""
    s3_secret_key: str = ""

    jwt_secret: str = DEV_SECRET
    master_key: str = DEV_SECRET  # yerel secret kasasının şifreleme anahtarı
    token_ttl_minutes: int = 480
    public_url: str = "http://localhost:3000"
    allowed_origins: str = ""

    # OIDC (Keycloak). SAML ve MFA Keycloak tarafında sonlanır.
    oidc_issuer: str = ""
    oidc_internal_issuer: str = ""  # api konteynerinin IdP'ye eriştiği adres farklıysa
    oidc_client_id: str = "ailon-console"
    oidc_client_secret: str = ""
    oidc_auto_provision_org: str = ""  # slug; boşsa yalnızca davetli kullanıcı girer

    vault_addr: str = ""
    vault_token: str = ""

    # Tool ve webhook çıkışı. Buradaki host'lar kurum içi kabul edilir (virgülle).
    internal_tool_hosts: str = ""
    telegram_api_base: str = "https://api.telegram.org"

    agent_runtime: str = "native"  # native | langgraph
    llm_timeout_seconds: float = 45
    job_lease_seconds: int = 30
    worker_concurrency: int = 16
    default_cost_per_1k: float = 0.0005  # fiyat tanımlı değilse dahili katsayı

    api_rate_limit_per_minute: int = 600
    login_rate_limit_per_minute: int = 20
    public_rate_limit_per_minute: int = 60
    approval_ttl_hours: int = 24

    otel_exporter_otlp_endpoint: str = ""  # OTLP/HTTP, ör. http://otel-collector:4318
    prometheus_url: str = ""
    metrics_port: int = 9100
    schemas_dir: str = str(_ROOT / "packages" / "schemas")
    migrations_dir: str = str(_ROOT / "database" / "migrations")

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    def check(self) -> None:
        if self.is_production:
            if self.demo_mode:
                raise RuntimeError("DEMO_MODE cannot be enabled in production")
            for name in ("jwt_secret", "master_key"):
                value = getattr(self, name)
                if value == DEV_SECRET or len(value) < 32:
                    raise RuntimeError(f"{name.upper()} must be a unique value of at least 32 characters in production")


@lru_cache
def settings() -> Settings:
    s = Settings()
    s.database_url = s.database_url.replace("postgresql+asyncpg://", "postgresql://")
    s.admin_database_url = s.admin_database_url.replace("postgresql+asyncpg://", "postgresql://")
    return s
