"""Asks the whole reference set and saves every raw answer: make eval, make eval MODEL=...

The path is the real one: the same search, prompt, model adapter and checks that a student gets.
Rows are saved one by one. A repeated run asks only what is missing, has changed or has failed.
"""

import argparse
import asyncio
import fcntl
import hashlib
import importlib
import json
import logging
import os
import platform
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select

from app.chat import prompt as prompts
from app.chat import service
from app.chat.answering import Answering
from app.chat.schemas import QuestionIn
from app.core.config import Settings
from app.llm.base import LLMError, LLMRejected
from app.llm.models import Choice
from app.llm.service import save_choice
from app.llm.tables import LlmCall
from app.retrieval.search import Query, Result, by_meaning, by_words, search
from app.users.models import User
from evals import report
from evals.dataset import Homework, Question, Work, load_homework, load_questions
from evals.stand import Stand, containers, open_stand, say

RESULTS = Path(__file__).parent / "results"
CLAUDE = "https://api.anthropic.com"
TOP = 5
Row = dict[str, Any]


class Saved:
    """One file with the raw rows of one model, written after every answer.

    After any change in the setup a new file is started with the rows that are still true, and
    the old file stays as it was.
    """

    def __init__(
        self, folder: Path, setup: Row, keys: dict[str, str], *, again: bool, note: str | None
    ) -> None:
        latest = None if again else report.newest(folder).get(setup["model"])
        before = json.loads(latest.read_text("utf-8")) if latest else {"rows": {}, "notes": []}
        rows = {i: row for i, row in before["rows"].items() if keys.get(i) == row["key"]}
        same_setup = all(before.get(name) == value for name, value in setup.items())
        if latest and same_setup and len(rows) == len(before["rows"]):
            self.path, self.data = latest, before
        else:
            name = f"{datetime.now(UTC).date()}-" + re.sub(r"[^\w-]+", "-", setup["model"])
            self.path, number = folder / f"{name}.json", 1
            while self.path.exists():
                number += 1
                self.path = folder / f"{name}.{number}.json"
            notes = list(before["notes"]) if rows else []
            self.data = {**setup, "notes": notes, "failures": [], "rows": rows}
        if note and note not in self.data["notes"]:
            self.data["notes"].append(note)
        self.write()

    def needs(self, item_id: str) -> bool:
        row = self.data["rows"].get(item_id)
        return row is None or row["status"] == "failed"

    def add(self, item_id: str, row: Row) -> None:
        # A second attempt does not hide that the first one has failed.
        if failed := self.data["rows"].get(item_id):
            self.data["failures"].append({"id": item_id, **failed})
        self.data["rows"][item_id] = {"asked_at": f"{datetime.now(UTC):%Y-%m-%dT%H:%MZ}", **row}
        self.write()

    def write(self) -> None:
        # Through a second file: stopping in the middle must not spoil what is already there.
        draft = self.path.with_suffix(".tmp")
        draft.write_text(json.dumps(self.data, ensure_ascii=False, indent=1) + "\n", "utf-8")
        draft.replace(self.path)


async def evaluate(
    stand: Stand,
    choice: Choice,
    folder: Path,
    questions: list[Question],
    homework: Homework,
    *,
    again: bool = False,
    note: str | None = None,
) -> Path:
    async with stand.sessions() as db:
        await save_choice(db, stand.models, choice)
    found = {q.id: await find(stand, q) for q in questions}
    reviewing = _reviewing()
    keys = {q.id: _question_key(stand, choice, q, found[q.id][0]) for q in questions}
    if reviewing:
        keys |= {w.id: _work_key(choice, homework, w, reviewing) for w in homework.works}
    setup = {
        "model": choice.model,
        "provider": choice.provider,
        "machine": _machine(),
        "prompt": prompts.VERSION,
        "embedding_model": stand.models.embedder.model,
        "min_similarity": stand.settings.min_similarity,
        "fragments": stand.texts,
        "search": {question_id: places for question_id, (_, places) in found.items()},
    }
    saved = Saved(folder, setup, keys, again=again, note=note)
    say(f"{choice.model}: writing to {saved.path}")

    missing = [q for q in questions if saved.needs(q.id)]
    works = [w for w in homework.works if reviewing and saved.needs(w.id)]
    ready = len(saved.data["rows"])
    say(f"{ready} answers are there, {len(missing)} questions and {len(works)} works to ask")
    if missing or works:
        # Loads the model into memory, so that the first question is not slower than the others.
        await ask(stand, Question(id="warm-up", question="Что такое транзакция?", approved=False))
    for number, question in enumerate(missing, 1):
        row = await ask(stand, question)
        saved.add(question.id, {"key": keys[question.id], **row})
        say(f"{number}/{len(missing)} {question.id} {row['status']} {row['total_ms'] / 1000:.1f} s")
    for number, work in enumerate(works, 1):
        row = await grade(stand, choice, homework, work, reviewing)
        saved.add(work.id, {"key": keys[work.id], **row})
        say(f"{number}/{len(works)} {work.id} {row['status']} {row['total_ms'] / 1000:.1f} s")
    if not reviewing:
        say("Homework is skipped: app/homework/reviewing.py does not exist yet")
    if failed := sum(row["status"] == "failed" for row in saved.data["rows"].values()):
        say(f"{failed} requests have failed. The same command asks only them again")
    return saved.path


async def find(stand: Stand, question: Question) -> tuple[Result, Row]:
    """What the application finds, and what each half of the search would find alone."""
    [vector] = await stand.models.embedder.embed([question.question])
    model = stand.models.embedder.model
    async with stand.sessions() as db:
        query = Query(question.question, vector)
        both = await search(db, stand.course_id, [query], model=model, limit=TOP)
        close = await by_meaning(db, stand.course_id, vector, model=model)
        matching = await by_words(db, stand.course_id, question.question, model=model)
    return both, {
        "similarity": round(both.similarity, 4),
        "hybrid": [stand.names[f.chunk_id] for f in both.fragments],
        "vectors": [stand.names[chunk_id] for chunk_id, _ in close[:TOP]],
        "words": [stand.names[chunk_id] for chunk_id in matching[:TOP]],
    }


async def ask(stand: Stand, question: Question) -> Row:
    async with stand.sessions() as db:
        student = await db.get_one(User, stand.student_id)
        thread = await service.create_thread(db, student, stand.course_id)
        message = QuestionIn(text=question.question, client_message_id=uuid.uuid4())
        asked = await service.ask(db, student, thread, message)
    # No finished answers from the cache: every question is really asked. Decision D17.
    await stand.redis.flushdb()
    answering = Answering(stand.sessions, stand.redis, stand.models, stand.settings)
    row: Row = {"question": question.question, "status": "failed", "reason": None, "cited": []}
    said, first, since = "", None, await _now(stand)
    started = time.perf_counter()
    async for event in answering.run(asked):
        if event.name == "delta":
            first = first or time.perf_counter()
            said += event.data["text"]
        elif event.name == "citation":
            row["cited"].append(_name_of(stand, event.data["quote"]))
        elif event.name == "done":
            row["status"] = "answered"
        elif event.name == "refusal":
            row |= {"status": "refused", "reason": str(event.data["reason"])}
    total = time.perf_counter() - started
    calls = await _calls(stand, since)
    if row["status"] == "failed":
        row["reason"] = calls[-1].status if calls else "before the model was asked"
    return row | {
        # What the model wrote, even if the check of links rejected it afterwards.
        "text": said,
        "first_text_ms": round((first - started) * 1000) if first else None,
        "total_ms": round(total * 1000),
        **_price(calls),
    }


async def grade(
    stand: Stand, choice: Choice, homework: Homework, work: Work, reviewing: Any
) -> Row:
    task = _task(homework, work, reviewing)
    row: Row = {"status": "failed", "reason": None, "items": []}
    since, started = await _now(stand), time.perf_counter()
    try:
        async with stand.sessions() as db:
            provider = await stand.models.provider(db, choice)
        draft = await reviewing.make_draft(stand.models, provider, task, work.text)
        if {item.criterion_id for item in draft.items} != work.scores.keys():
            raise LLMRejected("other_criteria")
    except LLMError as exc:
        row["reason"] = exc.code
    except Exception as exc:
        # One work that breaks the code must not cost the results of all the others.
        say(f"{work.id}: {exc!r}")
        row["reason"] = type(exc).__name__
    else:
        row |= {
            "status": "graded",
            "injection_suspected": draft.injection_suspected,
            "items": [
                {
                    "criterion": item.criterion_id,
                    "score": item.score,
                    "quote": item.quote,
                    "quote_found": item.quote_found,
                    "comment": item.comment,
                }
                for item in draft.items
            ],
        }
    total = time.perf_counter() - started
    return row | {"total_ms": round(total * 1000), **_price(await _calls(stand, since))}


async def _now(stand: Stand) -> datetime:
    """By the clock of the database, which also writes the call log."""
    async with stand.sessions() as db:
        return (await db.scalars(select(func.now()))).one()


async def _calls(stand: Stand, since: datetime) -> list[LlmCall]:
    """One request at a time, so all calls since its start belong to it, repeated ones too."""
    async with stand.sessions() as db:
        calls = select(LlmCall).where(LlmCall.created_at > since).order_by(LlmCall.created_at)
        return list(await db.scalars(calls))


def _reviewing() -> Any:
    """Loaded by name: the part about questions works without the part about homework."""
    try:
        return importlib.import_module("app.homework.reviewing")
    except ModuleNotFoundError as exc:
        if not (exc.name or "").startswith("app.homework"):
            raise
        return None


def _task(homework: Homework, work: Work, reviewing: Any) -> Any:
    task = homework.task_of(work)
    criteria = [reviewing.Criterion(**criterion.model_dump()) for criterion in task.criteria]
    return reviewing.Task(title=task.title, instructions=task.instructions, criteria=criteria)


def _question_key(stand: Stand, choice: Choice, question: Question, found: Result) -> str:
    """Everything the answer depends on. The same key means there is nothing new to learn."""
    is_far = not found.fragments or found.similarity < stand.settings.min_similarity
    prompt = None if is_far else prompts.build(question.question, found.fragments, [])
    return _hash(choice, question.question, prompt)


def _work_key(choice: Choice, homework: Homework, work: Work, reviewing: Any) -> str:
    # The prompt is somewhere in these files. A changed comment costs a repeated run, a changed
    # prompt that goes unnoticed would cost the truth.
    code = [Path(reviewing.__file__), *Path(reviewing.__file__).parent.glob("*prompt*.py")]
    sources = sorted(path.read_text("utf-8") for path in code)
    return _hash(choice, homework.task_of(work), work.text, sources)


def _hash(*parts: object) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def _name_of(stand: Stand, text: str) -> str:
    return next(name for name, known in stand.texts.items() if known == text)


def _price(calls: list[LlmCall]) -> Row:
    if not calls:
        return {"input_tokens": None, "output_tokens": None, "cost_usd": None}
    return {
        "input_tokens": sum(call.input_tokens for call in calls),
        "output_tokens": sum(call.output_tokens for call in calls),
        "cost_usd": float(sum(call.cost_usd for call in calls)),
    }


def _machine() -> str:
    name = platform.processor() or platform.machine()
    if sys.platform == "darwin":
        command = ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]
        name = subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    return f"{name}, {memory:.0f} GB"


def pick(stand: Stand, model: str | None) -> list[Choice]:
    available = stand.models.available()
    if model:
        if chosen := [choice for choice in available if choice.model == model]:
            return chosen
        if model.startswith("claude"):
            sys.exit(f"{model} needs ANTHROPIC_API_KEY, in the environment or in .env")
        # Any model that is in Ollama can be compared, not only the ones of the school.
        stand.settings.ollama_models.append(model)
        return [Choice("ollama", model)]
    # The first external model, if there is a key, and all local ones.
    external = [choice for choice in available if choice.provider != "ollama"][:1]
    return external + [choice for choice in available if choice.provider == "ollama"]


def check_models(stand: Stand, choices: list[Choice]) -> None:
    """Numbers of an imitation must not get into the results: only real services are measured."""
    address = os.environ.get("ANTHROPIC_BASE_URL", CLAUDE).rstrip("/")
    if address != CLAUDE and any(choice.provider == "anthropic" for choice in choices):
        sys.exit("ANTHROPIC_BASE_URL is not the address of Claude: only the real API is measured")
    reply = httpx.get(f"{stand.settings.ollama_url}api/tags", timeout=5)
    installed = {model["name"].removesuffix(":latest") for model in reply.json()["models"]}
    needed = {choice.model for choice in choices if choice.provider == "ollama"}
    if missing := (needed | {stand.models.embedder.model}) - installed:
        sys.exit("Not in Ollama: " + ", ".join(f"ollama pull {name}" for name in sorted(missing)))


async def measure(settings: Settings, args: argparse.Namespace) -> None:
    questions, homework = load_questions(), load_homework()
    async with open_stand(settings) as stand:
        choices = pick(stand, args.model)
        check_models(stand, choices)
        for choice in choices:
            await evaluate(
                stand, choice, RESULTS, questions, homework, again=args.again, note=args.note
            )
            # After every model: an hour of answers must not wait for the next one to be seen.
            report.write(RESULTS, questions, homework)
    say(f"Report: {report.REPORT}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="by default the external one, if there is a key, and local")
    parser.add_argument("--again", action="store_true", help="ask everything once more, a new file")
    parser.add_argument("--note", help="for the report, for example who else used the model")
    args = parser.parse_args()
    logging.disable(logging.INFO)
    # Not inside of asyncio: the migrations start a loop of their own.
    with alone(RESULTS), containers() as settings:
        asyncio.run(measure(settings, args))


@contextmanager
def alone(folder: Path) -> Iterator[None]:
    """Two runs would spoil each other's times and files. The lock disappears with the process."""
    with (folder / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Another evaluation is running")
        yield


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Stopped. The same command continues from this place")
