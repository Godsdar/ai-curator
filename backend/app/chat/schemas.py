import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.chat.models import (
    MAX_ANSWER,
    MAX_QUESTION,
    Author,
    HandoffStatus,
    MessageStatus,
    Reason,
)
from app.core.schemas import Request
from app.core.text import storable


class QuestionIn(Request):
    text: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION),
        AfterValidator(storable),
    ]
    # Made by the page. The same id means the same question, sent once more.
    client_message_id: uuid.UUID


class AnswerIn(Request):
    text: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ANSWER),
        AfterValidator(storable),
    ]


class ThreadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    course_id: uuid.UUID
    created_at: datetime
    # The first question. Empty while nothing has been asked.
    title: str = ""


class ThreadList(BaseModel):
    items: list[ThreadOut]


class CitationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    marker: int
    lesson_id: uuid.UUID
    lesson_title: str
    quote: str
    heading_path: list[str]
    page_from: int | None
    page_to: int | None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    author: Author
    status: MessageStatus
    content: str
    reply_to_id: uuid.UUID | None
    created_at: datetime
    citations: list[CitationOut] = []
    # For a question: what happened to it after it was handed over to a teacher.
    handoff: HandoffStatus | None = None


class ThreadDetails(ThreadOut):
    messages: list[MessageOut]


class HandoffOut(BaseModel):
    id: uuid.UUID
    status: HandoffStatus
    reason: Reason
    created_at: datetime
    course_id: uuid.UUID
    course_title: str
    student_name: str
    question: str
    # What the student has already read: an answer of the curator or of a teacher.
    curator_answer: str | None
    teacher_answer: str | None


class HandoffList(BaseModel):
    items: list[HandoffOut]
    # Of the whole list, not of this page.
    open: int
