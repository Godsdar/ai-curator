import json
import logging

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.core.middleware import RequestContextMiddleware


def test_missing_setting_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("APP_DATABASE_URL", "APP_REDIS_URL", "APP_ALLOWED_ORIGINS"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError) as caught:
        Settings()
    assert {e["loc"][0] for e in caught.value.errors()} == {
        "database_url",
        "redis_url",
        "allowed_origins",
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
