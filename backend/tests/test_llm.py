"""Models: what leaves the school, what a call costs, what happens when a model fails."""

import json
from collections.abc import AsyncIterator
from decimal import Decimal

import httpx
import httpx2
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.llm.base import LLMError, LLMRejected, LLMUnavailable, Prompt, Usage
from app.llm.masking import Masker, Restorer
from app.llm.models import Choice, Models
from app.llm.ollama import Ollama
from app.llm.tables import LlmCall
from app.users.models import Role
from mocks.claude import FakeClaude
from mocks.ollama import FakeOllama
from tests.conftest import MakeUser

NAMES = ["Айгерим Сапарова", "Иван Кузнецов", "Пётр Мороз", "Вера Ли", "Ерсултанбек Ким"]
OPUS = Choice("anthropic", "claude-opus-5-6")


@pytest.fixture
def claude() -> FakeClaude:
    return FakeClaude()


@pytest.fixture
async def models(app: FastAPI, settings: Settings, claude: FakeClaude) -> AsyncIterator[Models]:
    http = DefaultAsyncHttpxClient(transport=httpx2.ASGITransport(claude.app))
    client = AsyncAnthropic(api_key="imitation", http_client=http, max_retries=0)
    models = Models(settings, app.state.session_factory, claude=client)
    yield models
    await models.close()


async def ask(models: Models, db: AsyncSession, text: str) -> str:
    provider = await models.provider(db, OPUS)
    prompt = Prompt(system="Правила", user=text, version="test")
    async with models.call("test", provider, prompt) as call:
        return "".join([part async for part in provider.stream(prompt, call.usage)])


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("Пишите на ivan.k@mail.example, жду", "Пишите на [ПОЧТА_1], жду"),
        ("Звоните +7 (701) 123-45-67 вечером", "Звоните [ТЕЛЕФОН_1] вечером"),
        ("Звоните 87011234567.", "Звоните [ТЕЛЕФОН_1]."),
        ("Мой номер +44 20 7946 0958", "Мой номер [ТЕЛЕФОН_1]"),
        ("Телеграм @aigerim_s и t.me/aigerim_s", "Телеграм [ЛОГИН_1] и t.me/[ЛОГИН_2]"),
        ("Я Айгерим Сапарова", "Я [ИМЯ_1] [ИМЯ_2]"),
        ("Спросите у Айгерим Сапаровой", "Спросите у [ИМЯ_1] [ИМЯ_2]"),
        ("Меня проверял Иван Кузнецов, спасибо Кузнецову", None),
        ("я айгерим, помогите", "я [ИМЯ_1], помогите"),
        # Not in the dictionary, and still a name of ours.
        ("ерсултанбек дома?", "[ИМЯ_1] дома?"),
        ("Работу сделал Петр Мороз", "Работу сделал [ИМЯ_1] [ИМЯ_2]"),
    ],
)
def test_personal_data_is_hidden(text: str, hidden: str | None) -> None:
    masker = Masker(NAMES)
    result = masker.hide(text)
    assert masker.restore(result) == text
    if hidden is None:
        assert "Кузнецов" not in result
        assert "Иван" not in result
    else:
        assert result == hidden


@pytest.mark.parametrize(
    "text",
    [
        # Course material must stay readable: numbers, dates, code, ordinary words.
        "Таблица занимает 1 234 567 890 байт, план от 2026-12-28, порт 5432",
        "SELECT * FROM users WHERE id = 12345678901;",
        "На улице мороз, а вера в успех есть",
        "Индекс (a, b) не помогает условию по b",
    ],
)
def test_ordinary_text_is_not_touched(text: str) -> None:
    assert Masker(NAMES).hide(text) == text


def test_decorators_look_like_usernames_but_come_back() -> None:
    """A known price of the simple rule. The student does not notice it."""
    masker = Masker(NAMES)
    assert masker.hide("Декоратор @property") == "Декоратор [ЛОГИН_1]"
    assert masker.restore("Уберите [ЛОГИН_1]") == "Уберите @property"


def test_placeholders_come_back_from_a_stream_cut_anywhere() -> None:
    masker = Masker(NAMES)
    masker.hide("Айгерим")
    answer = "Да, [ИМЯ_1], это так [1]. Массив a[2"
    for size in range(1, len(answer)):
        restorer = Restorer(masker)
        parts = [answer[i : i + size] for i in range(0, len(answer), size)]
        text = "".join(t for part in parts for t in restorer.feed(part))
        text += "".join(restorer.finish())
        assert text == "Да, Айгерим, это так [1]. Массив a[2"


async def test_nothing_personal_leaves_the_school(
    models: Models, claude: FakeClaude, db: AsyncSession, make_user: MakeUser
) -> None:
    """Checks the bytes of the request, not our own function."""
    student = await make_user(Role.STUDENT, "s@demo.example")
    student.full_name = "Айгерим Сапарова"
    await db.commit()
    claude.reply = lambda prompt: "Ответ для [ИМЯ_1] [1]."
    text = "Я Айгерим Сапарова, пишите на s@demo.example или +7 701 123 45 67: что такое индекс?"
    assert await ask(models, db, text) == "Ответ для Айгерим [1]."
    sent = json.dumps(claude.requests, ensure_ascii=False)
    for secret in ("Айгерим", "Сапарова", "s@demo.example", "123 45 67"):
        assert secret not in sent
    assert "что такое индекс?" in sent


async def test_call_is_logged_with_its_price(
    models: Models, claude: FakeClaude, db: AsyncSession
) -> None:
    await ask(models, db, "Вопрос")
    row = await db.scalar(select(LlmCall))
    assert row is not None
    assert (row.provider, row.model, row.status) == ("anthropic", "claude-opus-5-6", "ok")
    assert (row.input_tokens, row.output_tokens) == (1000, 200)
    # 1000 × $4 + 200 × $20 per million.
    assert row.cost_usd == Decimal("0.008")
    assert "Вопрос" not in str(vars(row))
    assert claude.requests[0]["output_config"] == {"effort": "low"}


async def test_daily_limit_stops_the_external_model_only(
    models: Models, claude: FakeClaude, db: AsyncSession, settings: Settings
) -> None:
    spent = Decimal(str(settings.daily_cost_limit_usd))
    fields = {"provider": "anthropic", "model": "m", "prompt_version": "v", "status": "ok"}
    numbers = {"input_tokens": 1, "output_tokens": 1, "latency_ms": 1}
    db.add(LlmCall(purpose="chat", cost_usd=spent, **fields, **numbers))
    await db.commit()
    with pytest.raises(LLMUnavailable, match="over_budget"):
        await ask(models, db, "Вопрос")
    assert claude.requests == []
    local = await models.provider(db, Choice("ollama", "test-model"))
    assert local.name == "ollama"


@pytest.mark.parametrize(
    ("status", "error", "code"),
    [
        (401, LLMUnavailable, "bad_key"),
        (429, LLMUnavailable, "http_429"),
        (529, LLMUnavailable, "http_529"),
        (400, LLMRejected, "http_400"),
    ],
)
async def test_failure_is_logged_and_has_our_own_code(
    models: Models,
    claude: FakeClaude,
    db: AsyncSession,
    status: int,
    error: type[LLMError],
    code: str,
) -> None:
    claude.error = status
    with pytest.raises(error, match=code):
        await ask(models, db, "Вопрос")
    assert await db.scalar(select(LlmCall.status)) == code


@pytest.mark.parametrize("reason", ["refusal", "max_tokens", "schema_enforcement_failed"])
async def test_unfinished_answer_is_not_trusted(
    models: Models, claude: FakeClaude, db: AsyncSession, reason: str
) -> None:
    claude.stop_reason = reason
    provider = await models.provider(db, OPUS)
    usage = Usage()
    with pytest.raises(LLMRejected, match=reason):
        await provider.json(Prompt("s", "u", "test"), {"type": "object"}, usage)
    # The tokens are paid for anyway.
    assert usage.output_tokens == 200


async def test_schema_reaches_both_models(
    models: Models, claude: FakeClaude, db: AsyncSession, llm: FakeOllama, app: FastAPI
) -> None:
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    claude.reply = lambda _: "{}"
    prompt = Prompt("s", "u", "test")
    assert await (await models.provider(db, OPUS)).json(prompt, schema, Usage()) == "{}"
    sent = claude.requests[0]["output_config"]
    assert sent == {"effort": "medium", "format": {"type": "json_schema", "schema": schema}}

    llm.reply = lambda _: "{}"
    local = await app.state.models.provider(db)
    assert await local.json(prompt, schema, Usage()) == "{}"


@pytest.mark.parametrize(
    "lines",
    [
        ['{"error": "out of memory"}'],
        ["not json"],
        ['{"message": {"content": "Половина"}, "done": false}'],
        ['{"message": {"content": "Длинно"}, "done": true, "done_reason": "length"}'],
    ],
)
async def test_broken_answer_of_the_local_model_is_an_error(lines: list[str]) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text="\n".join(lines)))
    async with httpx.AsyncClient(transport=transport, base_url="http://ollama") as http:
        with pytest.raises(LLMError):
            async for _ in Ollama(http, "m").stream(Prompt("s", "u", "v"), Usage()):
                pass


def test_external_model_needs_a_key(settings: Settings) -> None:
    def providers(key: SecretStr | None) -> set[str]:
        changed = settings.model_copy(update={"anthropic_api_key": key})
        return {c.provider for c in Models(changed, None).available()}  # type: ignore[arg-type]

    assert providers(None) == {"ollama"}
    assert providers(SecretStr("key")) == {"anthropic", "ollama"}
