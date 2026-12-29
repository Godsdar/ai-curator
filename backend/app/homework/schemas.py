"""What goes in and out. Students and teachers have separate schemas: a draft must not get into
an answer for a student even by mistake, so there is no field for it. Decision D42."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)
from pydantic_core import PydanticCustomError

from app.core.schemas import Patch, Request, Title
from app.core.text import storable
from app.homework.models import (
    MAX_COMMENT,
    MAX_CRITERIA,
    MAX_DESCRIPTION,
    MAX_INSTRUCTIONS,
    MAX_QUOTE,
    MAX_SCORE,
    MAX_WORK,
    WorkStatus,
)


def _text(limit: int, *, required: bool) -> StringConstraints:
    return StringConstraints(
        strip_whitespace=True, min_length=1 if required else 0, max_length=limit
    )


Instructions = Annotated[str, _text(MAX_INSTRUCTIONS, required=True), AfterValidator(storable)]


# Assignments.


class CriterionIn(Request):
    title: Title
    description: Annotated[str, _text(MAX_DESCRIPTION, required=True), AfterValidator(storable)]
    max_score: Annotated[int, Field(strict=True, ge=1, le=MAX_SCORE)]


Criteria = Annotated[list[CriterionIn], Field(min_length=1, max_length=MAX_CRITERIA)]
Attempts = Annotated[int, Field(strict=True, ge=1, le=10)]


class AssignmentCreate(Request):
    title: Title
    instructions_md: Instructions
    criteria: Criteria
    max_attempts: Attempts = 1
    due_at: AwareDatetime | None = None
    is_published: bool = False


class AssignmentUpdate(Patch):
    title: Title | None = None
    instructions_md: Instructions | None = None
    # The whole list. After the first work only the same list is accepted.
    criteria: Criteria | None = None
    max_attempts: Attempts | None = None
    due_at: AwareDatetime | None = None
    is_published: bool | None = None

    @field_validator(
        "title", "instructions_md", "criteria", "max_attempts", "is_published", mode="before"
    )
    @classmethod
    def reject_null(cls, value: object) -> object:
        # The deadline is the only thing that can be taken away.
        if value is None:
            raise PydanticCustomError("null_forbidden", "null is not allowed")
        return value


class CriterionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: str
    max_score: int


class AssignmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lesson_id: uuid.UUID
    title: str
    instructions_md: str
    due_at: datetime | None
    max_attempts: int
    is_published: bool
    criteria: list[CriterionOut] = []
    # Someone has submitted a work. Only for teachers, for students it is always false.
    criteria_locked: bool = False


class AssignmentList(BaseModel):
    items: list[AssignmentOut]


# What a student sees.


class StudentStatus(StrEnum):
    UNDER_REVIEW = "under_review"
    REVIEWED = "reviewed"


class SubmissionIn(Request):
    text: Annotated[str, _text(MAX_WORK, required=True), AfterValidator(storable)]


class ResultItem(BaseModel):
    title: str
    max_score: int
    score: int
    quote: str
    comment: str


class Result(BaseModel):
    summary: str
    published_at: datetime
    total: int
    max_total: int
    items: list[ResultItem]


class MySubmission(BaseModel):
    id: uuid.UUID
    assignment_id: uuid.UUID
    assignment_title: str
    lesson_id: uuid.UUID
    attempt_no: int
    submitted_at: datetime
    status: StudentStatus


class MySubmissionList(BaseModel):
    items: list[MySubmission]


class MySubmissionDetails(MySubmission):
    text: str
    # Empty until a teacher has published the review.
    result: Result | None


class MyAssignment(AssignmentOut):
    submissions: list[MySubmission]


# What a teacher sees.


class QueueItem(BaseModel):
    submission_id: uuid.UUID
    course_title: str
    lesson_title: str
    assignment_title: str
    student_name: str
    attempt_no: int
    submitted_at: datetime
    due_at: datetime | None
    status: WorkStatus


class Queue(BaseModel):
    items: list[QueueItem]
    # Of the whole queue, not of this page.
    waiting: int


class DraftItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    criterion_id: uuid.UUID
    score: int
    quote: str
    quote_found: bool
    comment: str


class DraftOut(BaseModel):
    id: uuid.UUID
    injection_suspected: bool
    items: list[DraftItemOut]


class ReviewDetails(QueueItem):
    text: str
    instructions_md: str
    criteria: list[CriterionOut]
    draft: DraftOut | None
    # Empty until the review is published.
    result: Result | None


class ReviewItemIn(Request):
    criterion_id: uuid.UUID
    score: Annotated[int, Field(strict=True, ge=0, le=MAX_SCORE)]
    quote: Annotated[str, _text(MAX_QUOTE, required=False), AfterValidator(storable)] = ""
    comment: Annotated[str, _text(MAX_COMMENT, required=False), AfterValidator(storable)] = ""


class ReviewIn(Request):
    # The draft that was on the screen. Without it the difference between the draft and the review
    # would say nothing about the model.
    draft_id: uuid.UUID | None
    summary: Annotated[str, _text(MAX_COMMENT, required=False), AfterValidator(storable)] = ""
    items: Annotated[list[ReviewItemIn], Field(min_length=1, max_length=MAX_CRITERIA)]
