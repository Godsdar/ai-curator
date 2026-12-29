"""Tests run on real PostgreSQL, Redis and RabbitMQ in containers.

The schema comes from the migrations.
"""

import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import Protocol

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from prometheus_client import REGISTRY
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import LogMessageWaitStrategy

from app.core.config import Settings
from app.core.db import Base
from app.llm.models import Models
from app.main import create_app
from app.users.models import Role, User
from app.users.schemas import UserCreate
from app.users.service import create_user
from mocks.ollama import FakeOllama

# Socket path inside the Docker virtual machine. Without it testcontainers on Colima tries
# to mount a path from the Mac that is not there. On Linux and Docker Desktop it is the same.
os.environ.setdefault("TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE", "/var/run/docker.sock")

BACKEND = Path(__file__).parent.parent
ORIGIN = "https://school.example"
PASSWORD = "правильный-пароль-123"

MakeUser = Callable[..., Awaitable[User]]
MakeClient = Callable[..., httpx.AsyncClient]


class Login(Protocol):
    async def __call__(self, email: str, password: str = ...) -> httpx.AsyncClient: ...


def metric(name: str, **labels: str) -> float:
    """The counters live as long as the process, so tests compare the values before and after."""
    return REGISTRY.get_sample_value(f"curator_{name}", labels) or 0


def alembic_config(url: str) -> Config:
    config = Config(BACKEND / "alembic.ini")
    config.set_main_option("sqlalchemy.url", url)
    return config


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("pgvector/pgvector:1.0.0-pg18", driver="asyncpg") as container:
        yield container


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    with RedisContainer("redis:8.12.2") as container:
        yield f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"


@pytest.fixture(scope="session")
def rabbitmq_url() -> Iterator[str]:
    """Starts only for the tests that need it: the broker is the slowest of the three."""
    container = DockerContainer("rabbitmq:4.4.2-alpine").with_exposed_ports(5672)
    with container.waiting_for(LogMessageWaitStrategy("Server startup complete")) as broker:
        host, port = broker.get_container_host_ip(), broker.get_exposed_port(5672)
        yield f"amqp://guest:guest@{host}:{port}/"


@pytest.fixture(scope="session")
def database_url(postgres: PostgresContainer) -> str:
    url: str = postgres.get_connection_url()
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture(scope="session")
def settings(
    database_url: str, redis_url: str, tmp_path_factory: pytest.TempPathFactory
) -> Settings:
    return Settings.model_validate(
        {
            "env": "test",
            "database_url": database_url,
            "redis_url": redis_url,
            "allowed_origins": [ORIGIN],
            "login_max_failures_per_ip": 20,
            "storage_dir": tmp_path_factory.mktemp("materials"),
            "max_upload_bytes": 1024 * 1024,
            "material_timeout_seconds": 20,
            "ollama_models": ["test-model"],
            # The imitation compares words, so its numbers are lower than those of a real model.
            "min_similarity": 0.1,
        }
    )


@pytest.fixture(scope="session")
async def running_app(settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def llm(running_app: FastAPI, settings: Settings) -> AsyncIterator[FakeOllama]:
    """An imitation behind the real adapter: the requests and answers are real HTTP messages."""
    fake = FakeOllama()
    before = running_app.state.models
    running_app.state.models = models = Models(
        settings,
        running_app.state.session_factory,
        ollama_transport=httpx.ASGITransport(fake.app),
    )
    yield fake
    await models.close()
    running_app.state.models = before


@pytest.fixture
async def app(running_app: FastAPI, llm: FakeOllama) -> FastAPI:
    """The application with an empty database and cache.

    Tables are cleared instead of rolling back a shared transaction: handlers really
    commit, and tests for simultaneous requests check real locks.
    """
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with running_app.state.session_factory() as db:
        await db.execute(text(f"TRUNCATE {tables} CASCADE"))
        await db.commit()
    redis: Redis = running_app.state.redis
    await redis.flushdb()
    return running_app


@pytest.fixture
async def db(app: FastAPI) -> AsyncIterator[AsyncSession]:
    async with app.state.session_factory() as session:
        yield session


@pytest.fixture
async def make_client(app: FastAPI) -> AsyncIterator[MakeClient]:
    clients: list[httpx.AsyncClient] = []

    def make(*, ip: str = "203.0.113.10", origin: str | None = ORIGIN) -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app, client=(ip, 50000)),
            base_url=ORIGIN,
            headers={"Origin": origin} if origin else {},
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()


@pytest.fixture
def client(make_client: MakeClient) -> httpx.AsyncClient:
    return make_client()


@pytest.fixture
def make_user(db: AsyncSession) -> MakeUser:
    async def make(role: Role, email: str | None = None) -> User:
        data = UserCreate(
            email=email or f"{role}@demo.example",
            full_name=f"Демо {role}",
            role=role,
            password=SecretStr(PASSWORD),
        )
        user = await create_user(db, data)
        await db.commit()
        return user

    return make


@pytest.fixture
def login(make_client: MakeClient) -> Login:
    async def do(email: str, password: str = PASSWORD) -> httpx.AsyncClient:
        client = make_client()
        response = await client.post("/api/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200, response.text
        return client

    return do
