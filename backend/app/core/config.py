"""Настройки приложения. Источник один: переменные окружения."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Поля без значения по умолчанию обязательны: без них приложение не запустится."""

    model_config = SettingsConfigDict(env_prefix="APP_", extra="ignore")

    env: Literal["dev", "test", "prod"] = "prod"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    database_url: PostgresDsn
    redis_url: RedisDsn

    # Адреса, с которых браузеру разрешены изменяющие запросы.
    allowed_origins: list[str]

    # Небезопасное значение нужно включать явно, поэтому по умолчанию True.
    cookie_secure: bool = True
    session_ttl_hours: int = Field(default=24 * 14, ge=1)

    login_window_seconds: int = Field(default=15 * 60, ge=1)
    login_max_failures_per_account: int = Field(default=5, ge=1)
    login_max_failures_per_ip: int = Field(default=30, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
