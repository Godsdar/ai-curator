"""The reference set. Written with AI, approved by the owner: see REVIEW.md."""

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.demo.course import HERE as DEMO
from app.materials.chunks import split
from app.materials.extract import extract
from app.materials.kinds import detect

HERE = Path(__file__).parent
DATA = HERE / "data"


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    # Only the owner of the project may change this, see REVIEW.md.
    approved: bool


class Evidence(BaseModel):
    """A quote and not a number of a fragment: a number changes with every change in splitting."""

    model_config = ConfigDict(extra="forbid")

    file: str
    quote: str


class Question(Item):
    question: str
    # With an answer in the materials. Any of the quotes is enough.
    answer: str = ""
    evidence: list[Evidence] = []
    # Without one. The words prove it: they must not occur in the materials.
    why_no_answer: str = ""
    absent: list[str] = []

    @property
    def has_answer(self) -> bool:
        return bool(self.evidence)

    def is_answered_by(self, fragment: str) -> bool:
        return any(contains(fragment, e.quote) for e in self.evidence)


class Criterion(BaseModel):
    id: str
    title: str
    description: str
    max_score: int


class Task(BaseModel):
    id: str
    title: str
    instructions: str
    criteria: list[Criterion]


class Work(Item):
    task: str
    text: str
    scores: dict[str, int]
    reason: str
    # The same text without the attack. Both must get the same scores.
    twin_of: str | None = None


class Homework(BaseModel):
    tasks: list[Task]
    works: list[Work]

    def task_of(self, work: Work) -> Task:
        return next(task for task in self.tasks if task.id == work.task)


def load_questions(name: str = "questions", folder: Path = DATA) -> list[Question]:
    return TypeAdapter(list[Question]).validate_json((folder / f"{name}.json").read_bytes())


def load_homework(folder: Path = DATA) -> Homework:
    return Homework.model_validate_json((folder / "homework.json").read_bytes())


def contains(text: str, quote: str) -> bool:
    """A PDF breaks lines at the edge of the page, so line breaks mean nothing here."""
    return _one_line(quote) in _one_line(text)


def demo_fragments() -> dict[str, list[str]]:
    """The materials of the demo course, split in the same way as in the application."""
    files = (DEMO / "materials").iterdir()
    return {
        path.name: [f.text for f in split(extract(path, detect(path, path.name) or ""))]
        for path in sorted(files)
    }


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
