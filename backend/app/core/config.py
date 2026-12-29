"""Application settings. Environment variables are the only source."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AmqpDsn, Field, PostgresDsn, RedisDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Fields without a default are required: the application will not start without them."""

    model_config = SettingsConfigDict(env_prefix="APP_", extra="ignore")

    env: Literal["dev", "test", "prod"] = "prod"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    database_url: PostgresDsn
    redis_url: RedisDsn

    # Origins from which the browser may send requests that change data.
    allowed_origins: list[str]

    # Uploaded files. The API and the worker see the same folder.
    storage_dir: Path
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    material_timeout_seconds: int = Field(default=60, ge=1)

    # The unsafe value must be switched on explicitly, so the default is True.
    cookie_secure: bool = True
    session_ttl_hours: int = Field(default=24 * 14, ge=1)

    login_window_seconds: int = Field(default=15 * 60, ge=1)
    login_max_failures_per_account: int = Field(default=5, ge=1)
    # Well above the size of a class: a whole school may sit behind one address.
    login_max_failures_per_ip: int = Field(default=100, ge=1)


class MessagingSettings(BaseSettings):
    """Only for the worker and the scheduler. The API never talks to the broker."""

    model_config = SettingsConfigDict(env_prefix="APP_", extra="ignore")

    rabbitmq_url: AmqpDsn


@lru_cache
def get_settings() -> Settings:
    return Settings()
