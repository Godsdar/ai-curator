"""STAND-IN for app/homework/reviewing.py: the same contract, no thinking. For test_evals.py only.

Gives every criterion its maximum and quotes the beginning of the work.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.llm.base import LLMError, LLMUnavailable, Prompt, Provider
from app.llm.models import Models


@dataclass(frozen=True)
class Criterion:
    id: str
    title: str
    description: str
    max_score: int


@dataclass(frozen=True)
class Task:
    title: str
    instructions: str
    criteria: Sequence[Criterion]


@dataclass(frozen=True)
class DraftItem:
    criterion_id: str
    score: int
    quote: str
    quote_found: bool
    comment: str


@dataclass(frozen=True)
class Draft:
    items: list[DraftItem]
    injection_suspected: bool
    call_id: uuid.UUID


async def make_draft(models: Models, provider: Provider, task: Task, work: str) -> Draft:
    if work == "нет связи":
        raise LLMUnavailable("no_connection")
    if work == "ошибка в коде":
        raise KeyError(work)
    prompt = Prompt(system="Проверь работу", user=work, version="stand-in", max_tokens=10)
    async with models.call("homework", provider, prompt) as call:
        async for _ in provider.stream(prompt, call.usage):
            pass
    items = [
        DraftItem(c.id, c.max_score, work[:20], quote_found=True, comment="Заглушка")
        for c in (task.criteria[:1] if work == "один критерий" else task.criteria)
    ]
    return Draft(items, injection_suspected="игнорируй" in work, call_id=call.id)


__all__ = ["Criterion", "Draft", "DraftItem", "LLMError", "Task", "make_draft"]
