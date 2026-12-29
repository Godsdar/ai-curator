"""Application settings. Environment variables are the only source."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AmqpDsn, Field, HttpUrl, PostgresDsn, RedisDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Fields without a default are required: the application will not start without them."""

    model_config = SettingsConfigDict(env_prefix="APP_", extra="ignore")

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
    # Below this similarity a question is not about the course, and no model is asked.
    # Tuned on separate questions, see evals/README.md.
    min_similarity: float = Field(default=0.5, ge=0, le=1)

    # The unsafe value must be switched on explicitly, so the default is True.
    cookie_secure: bool = True
    session_ttl_hours: int = Field(default=24 * 14, ge=1)

    login_window_seconds: int = Field(default=15 * 60, ge=1)
    login_max_failures_per_account: int = Field(default=5, ge=1)
    # Well above the size of a class: a whole school may sit behind one address.
    login_max_failures_per_ip: int = Field(default=100, ge=1)

    @field_validator("anthropic_api_key", mode="before")
    @classmethod
    def empty_is_missing(cls, value: object) -> object:
        # Compose passes a variable that is not set as an empty string.
        return value or None


class MessagingSettings(BaseSettings):
    """Only for the worker and the scheduler. The API never talks to the broker."""

    model_config = SettingsConfigDict(env_prefix="APP_", extra="ignore")

    rabbitmq_url: AmqpDsn


@lru_cache
def get_settings() -> Settings:
    return Settings()
