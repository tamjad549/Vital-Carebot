"""Shared application settings loaded from environment variables and repo .env."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_SECRET = "development-only-change-this-secret"
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(_ENV_FILE), extra="ignore")
    app_env: str = "development"
    secret_key: str = _DEFAULT_SECRET
    database_url: str = "sqlite:///./vital_carebot.db"
    auto_create_tables: bool = True
    frontend_origins: str = "http://localhost:5173"
    trusted_proxy_ips: str = ""
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    allow_unverified_login: bool = False
    rate_limit_enabled: bool = True
    rate_limit_auth_per_minute: int = 10
    rate_limit_reset_per_minute: int = 5
    rate_limit_chat_per_minute: int = 30
    rate_limit_webhook_per_minute: int = 120
    rate_limit_max_keys: int = 10000
    redis_url: str = ""
    clinic_timezone: str = "UTC"
    llm_api_key: str = ""
    llm_model: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    embedding_base_url: str = ""
    llm_base_url: str = ""
    rag_data_dir: str = "./data"
    rag_max_upload_mb: int = 10
    rag_max_zip_uncompressed_mb: int = 50
    rag_min_relevance: float = 0.42
    rag_distance_metric: str = "cosine"
    rag_provider_timeout_seconds: int = 25
    whatsapp_verify_token: str = ""
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_graph_version: str = "v27.0"
    whatsapp_max_retries: int = 3
    email_smtp_host: str = ""
    email_smtp_port: int = 587
    email_smtp_username: str = ""
    email_smtp_password: str = ""
    email_from: str = ""
    frontend_url: str = "http://localhost:5173"

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.frontend_origins.split(",") if origin.strip()]

    @property
    def trusted_proxies(self) -> list[str]:
        return [item.strip() for item in self.trusted_proxy_ips.split(",") if item.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


def validate_production_settings(cfg: Settings) -> None:
    if not cfg.is_production:
        return
    if cfg.secret_key == _DEFAULT_SECRET or len(cfg.secret_key) < 32:
        raise RuntimeError("Set a unique SECRET_KEY of at least 32 characters before starting in production")
    origins = cfg.allowed_origins
    if not origins or any(origin == "*" for origin in origins):
        raise RuntimeError("Configure explicit FRONTEND_ORIGINS (no wildcard '*') before starting in production")
    if cfg.auto_create_tables:
        raise RuntimeError("Set AUTO_CREATE_TABLES=false in production and run 'alembic upgrade head' before startup")
    smtp_ready = bool(cfg.email_smtp_host and cfg.email_from)
    if not smtp_ready and not cfg.allow_unverified_login:
        raise RuntimeError(
            "Configure EMAIL_SMTP_HOST and EMAIL_FROM in production, or explicitly set ALLOW_UNVERIFIED_LOGIN=true"
        )


settings = Settings()
validate_production_settings(settings)
