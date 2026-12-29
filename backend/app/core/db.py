"""PostgreSQL connection."""

from collections.abc import AsyncIterator
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Enum, MetaData
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    # Predictable constraint names: without them Alembic cannot drop constraints in downgrade.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def create_engine(url: str, *, command_timeout: float | None = 10) -> AsyncEngine:
    # hide_parameters: otherwise a database error would put emails and password hashes in the log.
    # Timeouts: a database that hangs must not hang the whole site with it.
    return create_async_engine(
        url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=5,
        pool_timeout=5,
        hide_parameters=True,
        connect_args={"timeout": 3, "command_timeout": command_timeout},
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request. The handler commits explicitly, otherwise changes roll back."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session


Db = Annotated[AsyncSession, Depends(get_db)]


def text_enum(enum: type[StrEnum], name: str) -> Enum:
    """Text with CHECK, for the same reasons as the user's role. Decision D22."""
    return Enum(
        enum,
        native_enum=False,
        create_constraint=True,
        name=name,
        length=20,
        values_callable=lambda members: [m.value for m in members],
    )
