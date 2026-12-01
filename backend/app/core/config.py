"""Environment-based application settings."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings loaded from process variables or a local .env file."""

    app_name: str = "PlanCatch API"
    app_env: str = "development"
    cors_origins: list[str] = []
    db_host: str | None = None
    db_port: int = 5432
    db_name: str = "plancatch"
    db_user: str | None = None
    db_password: SecretStr | None = None
    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 1440
    recovery_gmail_client_id: str | None = None
    recovery_gmail_client_secret: SecretStr | None = None
    recovery_gmail_refresh_token: SecretStr | None = None
    recovery_smtp_host: str | None = None
    recovery_smtp_port: int = 587
    recovery_smtp_implicit_tls: bool = False
    recovery_smtp_username: str | None = None
    recovery_smtp_password: SecretStr | None = None
    recovery_from_email: str | None = None
    aws_region: str = "ap-northeast-2"
    s3_bucket_name: str | None = None
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    kakao_rest_api_key: str | None = None
    kakao_client_secret: SecretStr | None = None
    kakao_redirect_uri: str | None = None
    kakao_calendar_token_key: SecretStr | None = None
    google_login_client_id: str | None = None
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_calendar_redirect_uri: str | None = None
    google_calendar_token_key: SecretStr | None = None
    opendart_api_key: SecretStr | None = None
    company_directory_path: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return one cached settings instance for the running process."""
    return Settings()
