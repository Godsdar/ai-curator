"""Conversations of students with the curator, and questions handed over to a teacher."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Index, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, text_enum


class Author(StrEnum):
    STUDENT = "student"
    ASSISTANT = "assistant"
    TEACHER = "teacher"


class MessageStatus(StrEnum):
    STREAMING = "streaming"
    COMPLETE = "complete"
    # The materials have no answer. This is a normal result, not an error.
    REFUSED = "refused"
    # The student closed the page, or the server stopped in the middle.
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class Reason(StrEnum):
    """Why a question goes to a teacher."""

    # Nothing similar in the materials, the model was not even asked.
    NO_MATERIAL = "no_material"
    # The model has read the fragments and found no answer.
    NO_ANSWER = "no_answer"
    # The model has answered without a valid link to a fragment. Such an answer is not shown.
    NO_CITATION = "no_citation"
    # The student pressed "ask the teacher".
    STUDENT_ASKED = "student_asked"


class HandoffStatus(StrEnum):
    OPEN = "open"
    ANSWERED = "answered"
    CLOSED = "closed"


class Thread(Base):
    __tablename__ = "chat_threads"
    __table_args__ = (Index("ix_chat_threads_student_id", "student_id", "course_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        # A double click does not create a second question.
        UniqueConstraint("thread_id", "client_message_id"),
        Index("ix_chat_messages_thread_id", "thread_id", "created_at"),
        # The scheduler looks here for answers that were cut off together with the server.
        Index(
            "ix_chat_messages_streaming",
            "created_at",
            postgresql_where=text("status = 'streaming'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_threads.id", ondelete="CASCADE"))
    author: Mapped[Author] = mapped_column(text_enum(Author, "author"))
    status: Mapped[MessageStatus] = mapped_column(
        text_enum(MessageStatus, "status"), server_default="complete"
    )
    content: Mapped[str] = mapped_column(Text, server_default="")
    client_message_id: Mapped[uuid.UUID | None]
    # An answer points at its question.
    reply_to_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="CASCADE"), index=True
    )
    llm_call_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("llm_calls.id", ondelete="SET NULL")
    )
    # clock_timestamp, not now: a question and its answer are saved in one transaction,
    # and the order of a conversation must not depend on luck.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class Citation(Base):
    __tablename__ = "message_citations"
    __table_args__ = (UniqueConstraint("message_id", "marker"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="CASCADE")
    )
    # The number in the text of the answer: [1].
    marker: Mapped[int]
    lesson_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lessons.id", ondelete="CASCADE"), index=True
    )
    # The fragment may be gone after the file is replaced. The quote below stays.
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chunks.id", ondelete="SET NULL"), index=True
    )
    quote: Mapped[str] = mapped_column(Text)
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    page_from: Mapped[int | None]
    page_to: Mapped[int | None]


class Handoff(Base):
    __tablename__ = "handoffs"
    __table_args__ = (Index("ix_handoffs_course_id", "course_id", "status", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # Unique: a question is handed over once.
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="CASCADE"), unique=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    student_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    reason: Mapped[Reason] = mapped_column(text_enum(Reason, "reason"))
    status: Mapped[HandoffStatus] = mapped_column(
        text_enum(HandoffStatus, "status"), server_default="open"
    )
    answer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chat_messages.id", ondelete="SET NULL")
    )
    closed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Kept here, next to the column it fits.
MAX_QUESTION = 2000
MAX_ANSWER = 10_000
