"""Chooses the model by the school's settings, counts money, writes the call log."""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal

import httpx
from anthropic import AsyncAnthropic
from anyio import CancelScope
from prometheus_client import Counter, Histogram
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.llm.base import Embedder, LLMError, LLMUnavailable, Prompt, Provider, Usage
from app.llm.claude import Claude
from app.llm.masking import Masker
from app.llm.ollama import Ollama, OllamaEmbedder
from app.llm.tables import AppSetting, LlmCall
from app.users.models import User

logger = logging.getLogger(__name__)
Sessions = async_sessionmaker[AsyncSession]
SETTING = "llm"

CALL_SECONDS = Histogram(
    "curator_llm_call_seconds",
    "Time of a call to a model. The status is ok or the code of the error",
    ["model", "purpose", "status"],
    buckets=(0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 180),
)
FIRST_TEXT_SECONDS = Histogram(
    "curator_llm_first_text_seconds",
    "Time until the first piece of text from a model",
    ["model", "purpose"],
    buckets=(0.25, 0.5, 1, 1.5, 2, 3, 5, 10, 20, 60),
)
TOKENS = Counter("curator_llm_tokens", "Tokens", ["model", "purpose", "direction"])
COST = Counter("curator_llm_cost_usd", "Cost of calls in dollars", ["model", "purpose"])

# Dollars per million tokens, input and output. Checked on 29 December 2026 against
# https://platform.claude.com/docs/en/about-claude/pricing. The local model has no API price.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-6": (Decimal(4), Decimal(20)),
    "claude-sonnet-5-6": (Decimal(2), Decimal(10)),
    "claude-haiku-5-5": (Decimal("0.1"), Decimal("0.5")),
}


@dataclass(frozen=True)
class Choice:
    provider: str
    model: str


@dataclass
class Call:
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    usage: Usage = field(default_factory=Usage)
    first_text_at: float | None = None

    def got_text(self) -> None:
        self.first_text_at = self.first_text_at or time.perf_counter()


class Models:
    def __init__(
        self,
        settings: Settings,
        sessions: Sessions,
        *,
        ollama_transport: httpx.AsyncBaseTransport | None = None,
        claude: AsyncAnthropic | None = None,
    ) -> None:
        self._settings = settings
        self._sessions = sessions
        # The first request also loads the model into memory, which may take a minute.
        timeout = httpx.Timeout(settings.llm_timeout_seconds, connect=3)
        self._ollama = httpx.AsyncClient(
            base_url=str(settings.ollama_url), timeout=timeout, transport=ollama_transport
        )
        key = settings.anthropic_api_key
        self._claude = claude or (
            AsyncAnthropic(api_key=key.get_secret_value(), timeout=settings.llm_timeout_seconds)
            if key
            else None
        )
        self.embedder: Embedder = OllamaEmbedder(self._ollama, settings.embedding_model)

    async def close(self) -> None:
        await self._ollama.aclose()
        if self._claude:
            await self._claude.close()

    def available(self) -> list[Choice]:
        external = [Choice("anthropic", model) for model in PRICES] if self._claude else []
        return external + [Choice("ollama", model) for model in self._settings.ollama_models]

    async def chosen(self, db: AsyncSession) -> Choice:
        saved = await db.get(AppSetting, SETTING)
        choices = self.available()
        if saved:
            choice = Choice(saved.value["provider"], saved.value["model"])
            if choice in choices:
                return choice
            # The key or the model may have been removed since then: fall back instead of failing
            # every question. But a school that chose a local model has not agreed to send its
            # texts outside, so a local one is replaced only by a local one. Decision D49.
            if choice.provider == "ollama":
                return next(c for c in choices if c.provider == "ollama")
        return choices[0]

    async def provider(self, db: AsyncSession, choice: Choice | None = None) -> Provider:
        choice = choice or await self.chosen(db)
        if choice.provider == "ollama":
            return Ollama(self._ollama, choice.model)
        if self._claude is None:
            raise LLMUnavailable("no_key")
        # Checked here, so no part of the application can forget about it.
        if await spent_today(db) >= Decimal(str(self._settings.daily_cost_limit_usd)):
            raise LLMUnavailable("over_budget")
        names = await db.scalars(select(User.full_name))
        # The dictionaries load for a moment, and the event loop must not wait for them.
        masker = await asyncio.to_thread(Masker, list(names))
        return Claude(self._claude, choice.model, masker)

    @asynccontextmanager
    async def call(self, purpose: str, provider: Provider, prompt: Prompt) -> AsyncIterator[Call]:
        """Everything that happens inside is written to the call log, failures too."""
        call, started, status = Call(), time.perf_counter(), "ok"
        try:
            yield call
        except LLMError as exc:
            status = exc.code
            raise
        except BaseException as exc:
            status = "cancelled" if isinstance(exc, asyncio.CancelledError) else "error"
            raise
        finally:
            ended = time.perf_counter()
            spent = cost(provider.model, call.usage)
            labels = (provider.model, purpose)
            CALL_SECONDS.labels(*labels, status).observe(ended - started)
            if call.first_text_at:
                FIRST_TEXT_SECONDS.labels(*labels).observe(call.first_text_at - started)
            TOKENS.labels(*labels, "input").inc(call.usage.input_tokens)
            TOKENS.labels(*labels, "output").inc(call.usage.output_tokens)
            COST.labels(*labels).inc(float(spent))
            row = LlmCall(
                id=call.id,
                purpose=purpose,
                provider=provider.name,
                model=provider.model,
                prompt_version=prompt.version,
                input_tokens=call.usage.input_tokens,
                output_tokens=call.usage.output_tokens,
                cost_usd=spent,
                ttft_ms=_ms(started, call.first_text_at) if call.first_text_at else None,
                latency_ms=_ms(started, ended),
                status=status[:40],
            )
            # The student may have closed the page, but the money has been spent.
            with CancelScope(shield=True):
                async with self._sessions() as db:
                    db.add(row)
                    await db.commit()


async def spent_today(db: AsyncSession) -> Decimal:
    """Counted in PostgreSQL, not in Redis: the limit on money must survive a restart."""
    today = func.date_trunc("day", func.now())
    spent = await db.scalar(
        select(func.coalesce(func.sum(LlmCall.cost_usd), 0)).where(LlmCall.created_at >= today)
    )
    return Decimal(spent or 0)


def cost(model: str, usage: Usage) -> Decimal:
    price_in, price_out = PRICES.get(model, (Decimal(0), Decimal(0)))
    return (usage.input_tokens * price_in + usage.output_tokens * price_out) / 1_000_000


def _ms(start: float, end: float) -> int:
    return round((end - start) * 1000)
