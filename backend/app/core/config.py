"""Application settings. Environment variables are the only source."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AmqpDsn, Field, HttpUrl, PostgresDsn, RedisDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Fields without a default are required: the application will not start without them."""

    # Compose passes a variable that is not set as an empty string.
    model_config = SettingsConfigDict(env_prefix="APP_", extra="ignore", env_ignore_empty=True)

    env: Literal["dev", "test", "prod"] = "prod"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Where Prometheus reads the metrics. Without a port they are not served.
    metrics_port: int | None = None

    database_url: PostgresDsn
    redis_url: RedisDsn

    # Origins from which the browser may send requests that change data.
    allowed_origins: list[str]

    # Uploaded files. The API and the worker see the same folder.
    storage_dir: Path
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    material_timeout_seconds: int = Field(default=60, ge=1)

    # Models. Without a key only the local model can be chosen.
    anthropic_api_key: SecretStr | None = None
    ollama_url: HttpUrl = HttpUrl("http://localhost:11434")
    ollama_models: list[str] = Field(default=["gemma4:12b-it-qat"], min_length=1)
    embedding_model: str = "bge-m3"
    llm_timeout_seconds: int = Field(default=180, ge=1)
    # Protects the school's money from a mistake in the code and from an eager student.
    daily_cost_limit_usd: float = Field(default=5, ge=0)
    questions_per_hour: int = Field(default=30, ge=1)
    # Below this similarity a question is not about the course, and no model is asked. Low on
    # purpose: whether a close topic has an answer is for the model to decide. Decision D46.
    min_similarity: float = Field(default=0.45, ge=0, le=1)

    # The unsafe value must be switched on explicitly, so the default is True.
    cookie_secure: bool = True
    session_ttl_hours: int = Field(default=24 * 14, ge=1)

    login_window_seconds: int = Field(default=15 * 60, ge=1)
    login_max_failures_per_account: int = Field(default=5, ge=1)
    # Well above the size of a class: a whole school may sit behind one address.
    login_max_failures_per_ip: int = Field(default=100, ge=1)

    # A whole class may apply from one address on an open day.
    applications_per_hour: int = Field(default=30, ge=1)
    # Only the facts. The secrets behind them are in IntegrationSettings.
    crm_connected: bool = False
    telegram_bot_name: str | None = Field(default=None, pattern=r"^[A-Za-z]\w{4,31}$")

    @property
    def site_url(self) -> str:
        """Where links in messages lead. The first allowed origin is the site itself."""
        return self.allowed_origins[0].rstrip("/")

    @field_validator("anthropic_api_key", mode="before")
    @classmethod
    def empty_is_missing(cls, value: object) -> object:
        # Compose passes a variable that is not set as an empty string.
        return value or None


class MessagingSettings(BaseSettings):
    """Only for the worker and the scheduler. The API never talks to the broker."""

    model_config = SettingsConfigDict(env_prefix="APP_", extra="ignore")

    rabbitmq_url: AmqpDsn


class IntegrationSettings(BaseSettings):
    """Only for the worker and the bot. The webhook opens the school's whole CRM, so the API,
    the one process that faces the internet, never gets it. Decision D50."""

    # hide_input: an error in a secret must not print the secret.
    model_config = SettingsConfigDict(
        env_prefix="APP_", extra="ignore", env_ignore_empty=True, hide_input_in_errors=True
    )

    bitrix_webhook_url: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_api_url: HttpUrl = HttpUrl("https://api.telegram.org")

    @field_validator("bitrix_webhook_url")
    @classmethod
    def looks_like_a_webhook(cls, value: SecretStr | None) -> SecretStr | None:
        # Plain http is only for the imitation: the name of a container has no dots.
        address = r"(https://[\w.-]+|http://[\w-]+)(:\d+)?/rest/\d+/\w+/?"
        if value and not re.fullmatch(address, value.get_secret_value()):
            raise ValueError("expected https://<portal>/rest/<user id>/<code>/")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
