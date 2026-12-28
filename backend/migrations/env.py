"""Runs migrations. The database address comes from the same settings as the application's."""

import asyncio

from alembic import context
from sqlalchemy import Connection

import app.auth.models
import app.courses.models
import app.materials.models
import app.messaging.models
import app.users.models  # noqa: F401  models must be loaded into Base.metadata
from app.core.config import get_settings
from app.core.db import Base, create_engine


def run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    url = context.config.get_main_option("sqlalchemy.url") or str(get_settings().database_url)
    # A migration of a large table may take long, so it has no time limit.
    engine = create_engine(url, command_timeout=None)
    async with engine.connect() as connection:
        await connection.run_sync(run)
        await connection.commit()
    await engine.dispose()


asyncio.run(main())
