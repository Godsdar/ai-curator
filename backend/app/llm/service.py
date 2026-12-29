"""Which model answers, what it has cost today, and whether it works at all."""

import asyncio
import time
import uuid

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.llm.base import LLMError, Prompt
from app.llm.models import PRICES, SETTING, Choice, Models, spent_today
from app.llm.schemas import CheckOut, ModelOut, SettingsOut
from app.llm.tables import AppSetting

# Less than Nginx waits for an answer. Loading the local model takes 4-10 seconds of it.
CHECK_SECONDS = 30
CHECK = Prompt(
    system="Ответь одним словом: да.", user="Ты работаешь?", version="check-1", max_tokens=50
)
REASONS = {
    "no_vectors": "Не работает поиск по материалам: Ollama не отвечает или в ней нет модели {}",
    "no_key": "Не задан ключ внешней модели",
    "bad_key": "Сервис не принял ключ. Проверьте его в настройках сервера",
    "over_budget": "Дневной лимит расходов исчерпан. Внешняя модель включится завтра",
    "too_slow": "Модель не ответила за 30 секунд. Она могла ещё загружаться: повторите проверку",
    "http_404": "Такой модели нет. Локальную нужно сначала скачать в Ollama",
    "http_429": "Сервис просит подождать: слишком много запросов",
    "no_connection": "Нет связи с моделью",
}


async def read_settings(db: AsyncSession, models: Models, settings: Settings) -> SettingsOut:
    current = await models.chosen(db)
    saved = await db.get(AppSetting, SETTING)
    is_missing = saved is not None and _saved(saved) != current
    return SettingsOut(
        current=_describe(current),
        available=[_describe(choice) for choice in models.available()],
        missing=saved.value["model"] if saved and is_missing else None,
        has_key=settings.anthropic_api_key is not None,
        spent_today_usd=await spent_today(db),
        daily_limit_usd=settings.daily_cost_limit_usd,
    )


async def save_choice(
    db: AsyncSession, models: Models, choice: Choice, *, by: uuid.UUID | None = None
) -> None:
    if choice not in models.available():
        raise AppError(422, "unknown_model", "Этой модели нет в списке доступных")
    values = {"value": {"provider": choice.provider, "model": choice.model}, "updated_by": by}
    await db.execute(
        insert(AppSetting)
        .values(key=SETTING, **values)
        # Two administrators at once: the last one wins, nobody gets an error.
        .on_conflict_do_update(index_elements=["key"], set_=values | {"updated_at": func.now()})
    )
    await db.commit()


async def check(db: AsyncSession, models: Models) -> CheckOut:
    """Everything an answer needs: the vectors, which are always local, and the chosen model."""
    choice = await models.chosen(db)
    started, code = time.perf_counter(), None
    try:
        provider = await models.provider(db, choice)
        # The connection goes back to the pool: the model may take seconds.
        await db.commit()
        async with asyncio.timeout(CHECK_SECONDS):
            await models.embedder.embed(["проверка"])
            started = time.perf_counter()
            async with models.call("check", provider, CHECK) as call:
                async for _ in provider.stream(CHECK, call.usage):
                    call.got_text()
    except LLMError as exc:
        code = exc.code
    except TimeoutError:
        code = "too_slow"
    return CheckOut(
        model=choice.model,
        ok=code is None,
        latency_ms=round((time.perf_counter() - started) * 1000),
        message=_explain(code, models.embedder.model) if code else "Модель отвечает",
    )


def _explain(code: str, embedding_model: str) -> str:
    return REASONS.get(code, "Модель ответила ошибкой: " + code).format(embedding_model)


def _saved(row: AppSetting) -> Choice:
    return Choice(row.value["provider"], row.value["model"])


def _describe(choice: Choice) -> ModelOut:
    input_price, output_price = PRICES.get(choice.model, (None, None))
    return ModelOut(
        provider=choice.provider,
        model=choice.model,
        is_external=choice.provider != "ollama",
        input_price=input_price,
        output_price=output_price,
    )
