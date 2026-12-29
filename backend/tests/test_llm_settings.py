"""The administrator's page for models: the choice, today's bill, a check that it works."""

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import httpx
import httpx2
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.llm import service
from app.llm.base import LLMUnavailable, Usage
from app.llm.models import Choice, Models
from app.llm.tables import AppSetting, LlmCall
from app.users.models import Role
from mocks.claude import FakeClaude
from mocks.ollama import FakeOllama
from tests.conftest import Login, MakeUser

URL = "/api/admin/settings/llm"
LOCAL = {"provider": "ollama", "model": "test-model"}
OPUS = {"provider": "anthropic", "model": "claude-opus-5-6"}


@pytest.fixture
async def admin(login: Login, make_user: MakeUser) -> httpx.AsyncClient:
    await make_user(Role.ADMIN)
    return await login("admin@demo.example")


@pytest.fixture
async def claude(app: FastAPI, llm: FakeOllama, settings: Settings) -> AsyncIterator[FakeClaude]:
    """The application of a school that has bought a key."""
    fake = FakeClaude()
    http = DefaultAsyncHttpxClient(transport=httpx2.ASGITransport(fake.app))
    models = Models(
        settings,
        app.state.session_factory,
        ollama_transport=httpx.ASGITransport(llm.app),
        claude=AsyncAnthropic(api_key="imitation", http_client=http, max_retries=0),
    )
    before = app.state.models
    app.state.models = models
    app.state.settings = settings.model_copy(
        update={"anthropic_api_key": SecretStr("sk-imitation")}
    )
    yield fake
    app.state.models, app.state.settings = before, settings
    await models.close()


def spent(usd: str) -> LlmCall:
    return LlmCall(
        purpose="chat", provider="anthropic", model="m", prompt_version="v", status="ok",
        input_tokens=1, output_tokens=1, latency_ms=1, cost_usd=Decimal(usd),
    )  # fmt: skip


async def test_without_a_key_only_the_local_model_is_offered(admin: httpx.AsyncClient) -> None:
    reply = await admin.get(URL)
    assert reply.status_code == 200
    local = LOCAL | {"is_external": False, "input_price": None, "output_price": None}
    assert reply.json() == {
        "current": local,
        "available": [local],
        "missing": None,
        "has_key": False,
        "spent_today_usd": "0",
        "daily_limit_usd": 5,
    }
    refused = await admin.put(URL, json=OPUS)
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "unknown_model")


async def test_chosen_model_answers_and_the_key_is_never_shown(
    admin: httpx.AsyncClient, claude: FakeClaude, db: AsyncSession
) -> None:
    db.add(spent("0.125"))
    await db.commit()
    first = await admin.put(URL, json=OPUS)
    assert first.status_code == 200
    saved = first.json()
    assert (saved["current"]["model"], saved["current"]["is_external"]) == (OPUS["model"], True)
    assert (saved["current"]["input_price"], saved["current"]["output_price"]) == ("4", "20")
    assert (saved["has_key"], Decimal(saved["spent_today_usd"])) == (True, Decimal("0.125"))
    assert "sk-imitation" not in first.text

    checked = (await admin.post(f"{URL}/check")).json()
    assert (checked["model"], checked["ok"]) == (OPUS["model"], True)
    assert len(claude.requests) == 1

    assert (await admin.put(URL, json=LOCAL)).json()["current"]["model"] == "test-model"
    assert (await admin.get(URL)).json()["current"]["model"] == "test-model"
    row = await db.scalar(select(AppSetting))
    assert row is not None
    assert (row.key, row.value) == ("llm", LOCAL)
    assert row.updated_by is not None


async def test_two_administrators_save_at_once(
    admin: httpx.AsyncClient, claude: FakeClaude, db: AsyncSession
) -> None:
    replies = await asyncio.gather(*(admin.put(URL, json=c) for c in [OPUS, LOCAL] * 5))
    assert {reply.status_code for reply in replies} == {200}
    assert await db.scalar(select(func.count()).select_from(AppSetting)) == 1


async def test_a_model_that_has_gone_is_named(admin: httpx.AsyncClient, db: AsyncSession) -> None:
    """The key was removed after the choice. Another model answers, and the page must say so."""
    db.add(AppSetting(key="llm", value=OPUS))
    await db.commit()
    reply = (await admin.get(URL)).json()
    assert (reply["current"]["model"], reply["missing"]) == ("test-model", OPUS["model"])


async def test_a_local_model_that_has_gone_is_not_replaced_by_an_external_one(
    admin: httpx.AsyncClient, claude: FakeClaude, db: AsyncSession
) -> None:
    """There is a key, but this school has never agreed to send its texts outside."""
    db.add(AppSetting(key="llm", value={"provider": "ollama", "model": "old-model"}))
    await db.commit()
    reply = (await admin.get(URL)).json()
    assert (reply["current"]["model"], reply["missing"]) == ("test-model", "old-model")
    assert (await admin.post(f"{URL}/check")).json()["model"] == "test-model"
    assert claude.requests == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        LOCAL | {"key": "secret"},
        {"provider": "ollama", "model": ""},
        {"provider": "ollama", "model": "m" * 101},
        {"provider": "ollama", "model": None},
        # A real model under a wrong provider.
        {"provider": "anthropic", "model": "test-model"},
    ],
)
async def test_wrong_choice_changes_nothing(
    body: dict[str, Any], admin: httpx.AsyncClient, db: AsyncSession
) -> None:
    assert (await admin.put(URL, json=body)).status_code == 422
    assert await db.scalar(select(AppSetting)) is None


async def test_check_asks_the_model_once_and_is_logged(
    admin: httpx.AsyncClient, llm: FakeOllama, db: AsyncSession
) -> None:
    llm.reply = lambda _: "Да."
    reply = (await admin.post(f"{URL}/check")).json()
    assert reply["latency_ms"] >= 0
    del reply["latency_ms"]
    assert reply == {"model": "test-model", "ok": True, "message": "Модель отвечает"}
    assert len(llm.prompts) == 1
    call = await db.scalar(select(LlmCall))
    assert call is not None
    assert (call.purpose, call.status) == ("check", "ok")


async def test_check_says_what_is_wrong_with_the_external_model(
    admin: httpx.AsyncClient, claude: FakeClaude, llm: FakeOllama, db: AsyncSession
) -> None:
    await admin.put(URL, json=OPUS)

    async def message() -> str:
        reply = await admin.post(f"{URL}/check")
        assert (reply.status_code, reply.json()["ok"]) == (200, False)
        text: str = reply.json()["message"]
        return text

    claude.error = 401
    assert "не принял ключ" in await message()
    claude.error = 500
    assert await message() == "Модель ответила ошибкой: http_500"
    claude.error = None
    # The vectors are always local: without them the external model gets no fragments.
    llm.is_down = True
    assert "Ollama не отвечает или в ней нет модели bge-m3" in await message()
    llm.is_down = False
    db.add(spent("5"))
    await db.commit()
    asked = len(claude.requests)
    assert "Дневной лимит" in await message()
    assert len(claude.requests) == asked


async def test_a_model_that_hangs_does_not_hold_the_page(
    admin: httpx.AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch, db: AsyncSession
) -> None:
    async def hang(_: object) -> list[list[float]]:
        # Another request can use the database meanwhile: no connection is held.
        engine = app.state.session_factory.kw["bind"]
        held.append(engine.pool.checkedout())
        await asyncio.sleep(60)
        return []

    held: list[int] = []
    await db.close()
    monkeypatch.setattr(service, "CHECK_SECONDS", 0.05)
    monkeypatch.setattr(app.state.models.embedder, "embed", hang)
    reply = (await admin.post(f"{URL}/check")).json()
    assert (reply["ok"], "30 секунд" in reply["message"]) == (False, True)
    assert held == [0]


async def test_checks_are_limited(admin: httpx.AsyncClient, llm: FakeOllama) -> None:
    codes = [(await admin.post(f"{URL}/check")).status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]
    assert len(llm.prompts) == 10


async def test_local_models_stay_in_memory_between_questions(app: FastAPI) -> None:
    """Otherwise the first question after a quiet five minutes waits for loading."""
    seen: list[Any] = []

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append(request.read())
        return httpx.Response(503)

    models = Models(app.state.settings, None, ollama_transport=httpx.MockTransport(reply))  # type: ignore[arg-type]
    with pytest.raises(LLMUnavailable):
        await models.embedder.embed(["а"])
    provider = await models.provider(None, Choice("ollama", "test-model"))  # type: ignore[arg-type]
    with pytest.raises(LLMUnavailable):
        async for _ in provider.stream(service.CHECK, Usage()):
            pass
    await models.close()
    assert len(seen) == 2
    assert all(b'"keep_alive":"30m"' in body for body in seen)
