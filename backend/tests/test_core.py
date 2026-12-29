import json
import logging
import subprocess
import sys

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import text

from app import cli
from app.core.config import Settings
from app.core.db import Base, create_engine
from app.core.logging import JsonFormatter
from app.core.middleware import RequestContextMiddleware
from app.main import create_app


def test_missing_setting_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("APP_DATABASE_URL", "APP_REDIS_URL", "APP_ALLOWED_ORIGINS", "APP_STORAGE_DIR"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert {e["loc"][0] for e in caught.value.errors()} == {
        "database_url",
        "redis_url",
        "allowed_origins",
        "storage_dir",
    }


def test_log_line_is_json_with_extra_fields() -> None:
    record = logging.makeLogRecord({"msg": "привет", "levelname": "INFO", "status": 200})
    entry = json.loads(JsonFormatter().format(record))
    assert entry["event"] == "привет"
    assert entry["status"] == 200
    assert "args" not in entry


async def test_request_id_is_returned_and_unsafe_value_replaced(
    client: httpx.AsyncClient,
) -> None:
    good = await client.get("/api/health/live", headers={"X-Request-ID": "abcdef-123456"})
    assert good.headers["x-request-id"] == "abcdef-123456"
    bad = await client.get("/api/health/live", headers={"X-Request-ID": 'x" , "admin": true'})
    assert len(bad.headers["x-request-id"]) == 32


async def test_access_log_has_route_template_not_path(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="app.access"):
        await client.patch("/api/admin/users/11111111-1111-1111-1111-111111111111", json={})
    record = next(r for r in caplog.records if r.name == "app.access")
    assert vars(record)["route"] == "/api/admin/users/{user_id}"
    assert vars(record)["status"] == 401


async def test_crash_returns_500_without_details() -> None:
    broken = FastAPI()
    broken.add_middleware(RequestContextMiddleware)

    @broken.get("/boom")
    async def boom() -> None:
        raise RuntimeError("секретная подробность")

    transport = httpx.ASGITransport(broken)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom")
    assert response.status_code == 500
    assert "секретная" not in response.text
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


async def test_database_outage_is_a_short_503(settings: Settings) -> None:
    dead = {"database_url": "postgresql+asyncpg://nobody@127.0.0.1:1/nothing"}
    app = create_app(Settings.model_validate(settings.model_dump() | dead))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="https://school.example",
            headers={"Origin": "https://school.example"},
        ) as client,
    ):
        body = {"email": "nobody@demo.example", "password": "x"}
        response = await client.post("/api/auth/login", json=body)
        ready = await client.get("/api/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "unavailable"
    assert (ready.status_code, ready.json()["postgres"]) == (503, "error")


async def test_hanging_database_does_not_hang_the_request(settings: Settings) -> None:
    engine = create_engine(str(settings.database_url), command_timeout=0.2)
    with pytest.raises(TimeoutError):
        async with engine.connect() as connection:
            await connection.execute(text("SELECT pg_sleep(5)"))
    await engine.dispose()


def test_api_docs_are_closed_in_production(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"env": "prod"}))
    assert app.openapi_url is None
    assert app.docs_url is None


def test_demo_data_is_refused_in_production(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    prod = settings.model_copy(update={"env": "prod"})
    monkeypatch.setattr(cli, "get_settings", lambda: prod)
    monkeypatch.setattr(cli, "_run", lambda *_: pytest.fail("reached the database"))
    monkeypatch.setenv("DEMO_PASSWORD", "не-важно-какой-123")
    monkeypatch.setattr("sys.argv", ["cli", "seed-demo"])
    with pytest.raises(SystemExit, match="production"):
        cli.main()


def test_mistyped_administrator_password_is_refused(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    typed = iter(["первый-пароль-123", "другой-пароль-123"])
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "_run", lambda *_: pytest.fail("reached the database"))
    monkeypatch.setattr("getpass.getpass", lambda _: next(typed))
    argv = ["cli", "create-admin", "--email", "a@demo.example", "--name", "Демо"]
    monkeypatch.setattr("sys.argv", argv)
    with pytest.raises(SystemExit, match="do not match"):
        cli.main()


@pytest.mark.parametrize("module", ["main", "worker", "scheduler", "cli"])
def test_every_process_knows_all_tables(module: str) -> None:
    """The tests import everything, so only a separate process shows a missing import."""
    code = (
        f"import app.{module}, app.core.db as db\n"
        "tables = db.Base.metadata.sorted_tables\n"
        "assert all(key.column is not None for t in tables for key in t.foreign_keys)\n"
        "print(*sorted(t.name for t in tables))"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)  # noqa: S603
    assert run.returncode == 0, run.stderr
    assert run.stdout.split() == sorted(Base.metadata.tables)


@pytest.mark.skipif(sys.platform != "linux", reason="macOS has no /proc")
@pytest.mark.parametrize("is_hidden", [False, True])
def test_child_cannot_read_our_environment(is_hidden: bool) -> None:
    child = "import os; open(f'/proc/{os.getppid()}/environ').read()"
    code = (
        "import subprocess, sys\n"
        "from app.core.process import hide_from_children\n"
        f"if {is_hidden}: hide_from_children()\n"
        f"sys.exit(subprocess.run([sys.executable, '-c', {child!r}]).returncode)"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)  # noqa: S603
    assert (run.returncode != 0) == is_hidden
    assert ("PermissionError" in run.stderr) == is_hidden
