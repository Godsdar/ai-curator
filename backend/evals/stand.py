"""A temporary school with the demo course: own database and cache, the real processing of files."""

import os
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from alembic import command
from alembic.config import Config
from pydantic import PostgresDsn, RedisDsn
from redis.asyncio import Redis
from sqlalchemy import select
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from app.chat.answering import Sessions
from app.cli import seed_demo
from app.core.config import Settings
from app.core.db import create_engine, create_session_factory
from app.courses.models import Course
from app.demo.course import seed_course
from app.llm.models import Models
from app.materials.models import Chunk, Material, Status
from app.materials.processing import process_material
from app.materials.storage import FileStorage
from app.users.models import User

# The same as in tests/conftest.py: without it testcontainers does not start on Colima.
os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")

BACKEND = Path(__file__).parent.parent


@dataclass(frozen=True)
class Stand:
    sessions: Sessions
    redis: Redis
    models: Models
    settings: Settings
    course_id: uuid.UUID
    student_id: uuid.UUID
    # "1-indexes.md#3": a name that stays the same in every run, unlike an id in the database.
    names: dict[uuid.UUID, str]
    texts: dict[str, str]


@contextmanager
def containers() -> Iterator[Settings]:
    with (
        PostgresContainer("pgvector/pgvector:1.0.0-pg18", driver="asyncpg") as postgres,
        RedisContainer("redis:8.12.2") as redis,
        TemporaryDirectory() as folder,
    ):
        url = postgres.get_connection_url()
        config = Config(BACKEND / "alembic.ini")
        config.set_main_option("sqlalchemy.url", url)
        command.upgrade(config, "head")
        host, port = redis.get_container_host_ip(), redis.get_exposed_port(6379)
        # The key and the address of Ollama come from the environment, as in the application.
        yield Settings(
            env="test",
            database_url=PostgresDsn(url),
            redis_url=RedisDsn(f"redis://{host}:{port}/0"),
            allowed_origins=[],
            storage_dir=Path(folder),
        )


@asynccontextmanager
async def open_stand(settings: Settings) -> AsyncIterator[Stand]:
    engine = create_engine(str(settings.database_url))
    sessions = create_session_factory(engine)
    models = Models(settings, sessions)
    redis = Redis.from_url(str(settings.redis_url))
    try:
        yield await fill(sessions, redis, models, settings)
    finally:
        await models.close()
        await redis.aclose()
        await engine.dispose()


async def fill(sessions: Sessions, redis: Redis, models: Models, settings: Settings) -> Stand:
    storage, started = FileStorage(settings.storage_dir), time.perf_counter()
    async with sessions() as db:
        await seed_demo(db, uuid.uuid4().hex)
        await seed_course(db, storage, limit=settings.max_upload_bytes)
        materials = list(await db.scalars(select(Material.id)))
    for material_id in materials:
        seconds = settings.material_timeout_seconds
        await process_material(sessions, storage, models.embedder, material_id, seconds=seconds)
    async with sessions() as db:
        if await db.scalar(select(Material.id).where(Material.status != Status.READY)):
            raise RuntimeError("A material of the demo course was not processed")
        course_id = (await db.scalars(select(Course.id).where(Course.is_demo))).one()
        student = User.email == "student@demo.example"
        student_id = (await db.scalars(select(User.id).where(student))).one()
        rows = await db.execute(
            select(Chunk.id, Material.original_name, Chunk.ordinal, Chunk.text)
            .join(Material, Material.id == Chunk.material_id)
            .order_by(Material.original_name, Chunk.ordinal)
        )
        names, texts = {}, {}
        for chunk_id, file, ordinal, text in rows:
            names[chunk_id] = name = f"{file}#{ordinal}"
            texts[name] = text
    say(f"{len(texts)} fragments are ready in {time.perf_counter() - started:.0f} s")
    return Stand(sessions, redis, models, settings, course_id, student_id, names, texts)


def say(text: str) -> None:
    print(text, flush=True)  # noqa: T201
