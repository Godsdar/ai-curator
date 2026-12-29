"""One question from start to finish: search, model, check, saving. Decisions D8, D9, D17.

No database connection is held while the model is writing: an answer takes seconds, and there
are only fifteen connections for the whole school.
"""

import hashlib
import json
import logging
import uuid
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import asdict, dataclass
from typing import Any

from anyio import CancelScope
from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chat import prompt as prompts
from app.chat.models import ChatMessage, Citation, Handoff, MessageStatus, Reason
from app.chat.prompt import Exchange
from app.core.config import Settings
from app.llm.base import LLMError
from app.llm.models import Models
from app.retrieval.search import Fragment, Query, Result, index_version, search

logger = logging.getLogger(__name__)
Sessions = async_sessionmaker[AsyncSession]
DAY = 24 * 60 * 60
REFUSALS = {
    Reason.NO_MATERIAL: "В материалах курса об этом ничего нет.",
    Reason.NO_ANSWER: "В материалах курса нет ответа на этот вопрос.",
    Reason.NO_CITATION: "Не получилось подтвердить ответ материалами курса.",
}
ANSWERS = Counter(
    "curator_answers", "Answers of the curator. Only a refusal has a reason", ["result", "reason"]
)
# With zeros from the start the first failure is visible too: Prometheus counts only changes.
for _result, _reason in (
    (MessageStatus.COMPLETE, ""),
    (MessageStatus.FAILED, ""),
    (MessageStatus.INTERRUPTED, ""),
    *((MessageStatus.REFUSED, reason) for reason in REFUSALS),
):
    ANSWERS.labels(_result, _reason)
CACHE = Counter("curator_cache_reads", "Reads from the cache", ["kind", "result"])
for _kind in ("answer", "vector"):
    CACHE.labels(_kind, "hit")
HANDED_OVER = " Я передал вопрос преподавателю: его ответ появится здесь."


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any]


@dataclass(frozen=True)
class Question:
    id: uuid.UUID
    answer_id: uuid.UUID
    course_id: uuid.UUID
    student_id: uuid.UUID
    text: str
    history: Sequence[Exchange]


@dataclass(frozen=True)
class Ready:
    """A checked answer."""

    text: str
    cited: list[tuple[int, Fragment]]


class Answering:
    def __init__(
        self, sessions: Sessions, redis: Redis, models: Models, settings: Settings
    ) -> None:
        self._sessions = sessions
        self._redis = redis
        self._models = models
        self._settings = settings

    async def run(self, question: Question) -> AsyncGenerator[Event, None]:
        """Whatever happens, the answer does not stay "in progress" in the database.

        A stream inside a stream needs aclosing: without it a closed page leaves the inner one
        to the garbage collector, and the model goes on writing until then.
        """
        finished = False
        try:
            yield Event("meta", {"question_id": question.id, "answer_id": question.answer_id})
            async with aclosing(self._answer(question)) as events:
                async for event in events:
                    finished = finished or event.name in {"done", "refusal"}
                    yield event
        except Exception as exc:
            if isinstance(exc, LLMError):
                logger.warning("no answer", extra={"error": exc.code, "question_id": question.id})
            else:
                logger.exception("answering has crashed", extra={"question_id": question.id})
            await self._give_up(question, MessageStatus.FAILED)
            finished = True
            yield Event("error", {"message": "Куратор сейчас не отвечает. Попробуйте ещё раз"})
        finally:
            if not finished:
                # The student has closed the page.
                with CancelScope(shield=True):
                    await self._give_up(question, MessageStatus.INTERRUPTED)

    async def _answer(self, question: Question) -> AsyncGenerator[Event, None]:
        found, version = await self._search(question)
        if not found.fragments or found.similarity < self._settings.min_similarity:
            yield await self._refuse(question, Reason.NO_MATERIAL)
            return

        prompt = prompts.build(question.text, found.fragments, question.history)
        async with self._sessions() as db:
            provider = await self._models.provider(db)
        # The prompt includes the conversation, so an answer never comes from another context.
        cache_key = _key("answer", version, provider.model, prompt)
        if cached := await self._load(cache_key):
            ready = _unpack(cached)
            yield Event("delta", {"text": ready.text})
            for event in await self._save(question, ready, None):
                yield event
            return

        text, shown = "", 0
        async with (
            self._models.call("chat", provider, prompt) as call,
            aclosing(provider.stream(prompt, call.usage)) as parts,
        ):
            async for part in parts:
                call.got_text()
                text += part
                if prompts.may_become_refusal(text):
                    continue
                yield Event("delta", {"text": text[shown:]})
                shown = len(text)

        if prompts.is_refusal(text):
            yield await self._refuse(question, Reason.NO_ANSWER, call.id)
            return
        checked, numbers = prompts.check_markers(text, len(found.fragments))
        if not numbers:
            yield await self._refuse(question, Reason.NO_CITATION, call.id)
            return
        ready = Ready(checked, [(n, found.fragments[n - 1]) for n in sorted(numbers)])
        for event in await self._save(question, ready, call.id):
            yield event
        await self._store(cache_key, json.dumps(asdict(ready), default=str))

    async def _search(self, question: Question) -> tuple[Result, str]:
        texts = [question.text]
        if question.history:
            # "And why is that?" means nothing without the question before it.
            texts.append(f"{question.history[-1].question}\n{question.text}")
        queries = [Query(text, await self._embed(text)) for text in texts]
        model = self._models.embedder.model
        async with self._sessions() as db:
            version = await index_version(db, question.course_id)
            found = await search(db, question.course_id, queries, model=model)
        return found, f"{question.course_id}:{model}:{version}"

    async def _embed(self, text: str) -> list[float]:
        key = _key("vector", self._models.embedder.model, text)
        if cached := await self._load(key):
            vector: list[float] = json.loads(cached)
            return vector
        [vector] = await self._models.embedder.embed([text])
        await self._store(key, json.dumps(vector))
        return vector

    async def _save(
        self, question: Question, ready: Ready, call_id: uuid.UUID | None
    ) -> list[Event]:
        async with self._sessions() as db:
            await _finish(db, question, MessageStatus.COMPLETE, ready.text, call_id)
            db.add_all(
                Citation(
                    message_id=question.answer_id,
                    marker=number,
                    lesson_id=fragment.lesson_id,
                    chunk_id=fragment.chunk_id,
                    quote=fragment.text,
                    heading_path=fragment.heading_path,
                    page_from=fragment.page_from,
                    page_to=fragment.page_to,
                )
                for number, fragment in ready.cited
            )
            await db.commit()
        citations = [
            Event(
                "citation",
                {
                    "marker": number,
                    "lesson_id": fragment.lesson_id,
                    "lesson_title": fragment.lesson_title,
                    "quote": fragment.text,
                    "heading_path": fragment.heading_path,
                    "page_from": fragment.page_from,
                    "page_to": fragment.page_to,
                },
            )
            for number, fragment in ready.cited
        ]
        # The final text replaces the one shown so far: links that lead nowhere are removed.
        return [*citations, Event("done", {"text": ready.text})]

    async def _refuse(
        self, question: Question, reason: Reason, call_id: uuid.UUID | None = None
    ) -> Event:
        text = REFUSALS[reason] + HANDED_OVER
        async with self._sessions() as db:
            await _finish(db, question, MessageStatus.REFUSED, text, call_id, reason)
            db.add(
                Handoff(
                    question_id=question.id,
                    course_id=question.course_id,
                    student_id=question.student_id,
                    reason=reason,
                )
            )
            await db.commit()
        logger.info("refused", extra={"reason": reason, "question_id": question.id})
        return Event("refusal", {"reason": reason, "text": text})

    async def _give_up(self, question: Question, status: MessageStatus) -> None:
        async with self._sessions() as db:
            await _finish(db, question, status, "", None)
            await db.commit()

    async def _load(self, key: str) -> str | None:
        try:
            value = await self._redis.get(key)
        except RedisError:
            return None
        CACHE.labels(key.split(":")[1], "hit" if value else "miss").inc()
        return value.decode() if isinstance(value, bytes) else value

    async def _store(self, key: str, value: str) -> None:
        try:
            await self._redis.set(key, value, ex=DAY)
        except RedisError:
            logger.warning("Redis is unavailable, the answer was not cached")


async def _finish(
    db: AsyncSession,
    question: Question,
    status: MessageStatus,
    text: str,
    call_id: uuid.UUID | None,
    reason: str = "",
) -> None:
    saved = await db.scalar(
        update(ChatMessage)
        # A saved answer stays, even if the page was closed right after that.
        .where(ChatMessage.id == question.answer_id, ChatMessage.status == MessageStatus.STREAMING)
        .values(status=status, content=text, llm_call_id=call_id)
        .returning(ChatMessage.id)
    )
    if saved:
        ANSWERS.labels(status, reason).inc()


def _key(kind: str, *parts: object) -> str:
    # A hash: questions of students must not be readable in the names of Redis keys.
    return f"chat:{kind}:" + hashlib.sha256(repr(parts).encode()).hexdigest()


def _unpack(cached: str) -> Ready:
    data = json.loads(cached)
    cited = [
        (
            number,
            Fragment(
                **fragment
                | {
                    "chunk_id": uuid.UUID(fragment["chunk_id"]),
                    "lesson_id": uuid.UUID(fragment["lesson_id"]),
                }
            ),
        )
        for number, fragment in data["cited"]
    ]
    return Ready(data["text"], cited)
