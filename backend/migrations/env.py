"""Запуск миграций. Адрес базы берётся из тех же настроек, что и у приложения."""

import asyncio

from alembic import context
from sqlalchemy import Connection

import app.auth.models
import app.users.models  # noqa: F401  модели должны быть загружены в Base.metadata
from app.core.config import get_settings
from app.core.db import Base, create_engine


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    url = context.config.get_main_option("sqlalchemy.url") or str(get_settings().database_url)
    engine = create_engine(url)
    async with engine.connect() as connection:
        await connection.run_sync(run)
        await connection.commit()
    await engine.dispose()


asyncio.run(main())
