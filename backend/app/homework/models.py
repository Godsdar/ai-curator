"""Assignments, works of students, drafts of the model and decisions of teachers. Decision D10."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, text_enum


class WorkStatus(StrEnum):
    """What happens to a work. A student sees only two states of these five, see schemas.py."""

    SUBMITTED = "submitted"
    DRAFTING = "drafting"
    DRAFT_READY = "draft_ready"
    # There will be no draft, the teacher reviews by hand.
    DRAFT_FAILED = "draft_failed"
    PUBLISHED = "published"


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (CheckConstraint("max_attempts > 0", name="max_attempts_positive"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    lesson_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("lessons.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    instructions_md: Mapped[str] = mapped_column(Text)
    # A late work is still accepted, the teacher sees that it is late.
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_attempts: Mapped[int]
    is_published: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CriterionRow(Base):
    __tablename__ = "criteria"
    __table_args__ = (
        UniqueConstraint("assignment_id", "position"),
        CheckConstraint("max_score > 0", name="max_score_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assignments.id", ondelete="CASCADE")
    )
    position: Mapped[int]
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    max_score: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (
        UniqueConstraint("assignment_id", "student_id", "attempt_no"),
        CheckConstraint("attempt_no > 0", name="attempt_no_positive"),
        CheckConstraint(
            "(status = 'draft_failed') = (error_code IS NOT NULL)", name="error_only_failed"
        ),
        # The teacher's queue.
        Index(
            "ix_submissions_waiting",
            "submitted_at",
            postgresql_where=text("status <> 'published'"),
        ),
        # The scheduler looks here for tasks that got stuck.
        Index(
            "ix_submissions_unfinished",
            "status_changed_at",
            postgresql_where=text("status IN ('submitted', 'drafting')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assignments.id", ondelete="CASCADE")
    )
    student_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    attempt_no: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[WorkStatus] = mapped_column(
        text_enum(WorkStatus, "status"), server_default="submitted"
    )
    # Why there is no draft.
    error_code: Mapped[str | None] = mapped_column(String(40))
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReviewDraft(Base):
    """What the model suggested. Never changes, so it can always be compared with the review."""

    __tablename__ = "review_drafts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    # Unique: an event delivered twice does not give a second draft.
    submission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("submissions.id", ondelete="CASCADE"), unique=True
    )
    llm_call_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("llm_calls.id", ondelete="SET NULL")
    )
    injection_suspected: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewDraftItem(Base):
    __tablename__ = "review_draft_items"
    __table_args__ = (
        UniqueConstraint("draft_id", "criterion_id"),
        CheckConstraint("score >= 0", name="score_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    draft_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_drafts.id", ondelete="CASCADE"))
    criterion_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("criteria.id", ondelete="CASCADE"), index=True
    )
    score: Mapped[int]
    quote: Mapped[str] = mapped_column(Text)
    # False: the model has made the quote up, or has not given any.
    quote_found: Mapped[bool]
    comment: Mapped[str] = mapped_column(Text)


class Review(Base):
    """The decision of the teacher, the only thing a student sees."""

    __tablename__ = "reviews"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    submission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("submissions.id", ondelete="CASCADE"), unique=True
    )
    teacher_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The draft the teacher had on the screen. Empty if the work was reviewed by hand.
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("review_drafts.id", ondelete="SET NULL")
    )
    summary: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReviewItem(Base):
    __tablename__ = "review_items"
    __table_args__ = (
        UniqueConstraint("review_id", "criterion_id"),
        CheckConstraint("score >= 0", name="score_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    review_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"))
    criterion_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("criteria.id", ondelete="CASCADE"), index=True
    )
    score: Mapped[int]
    quote: Mapped[str] = mapped_column(Text)
    comment: Mapped[str] = mapped_column(Text)


# The whole prompt, the largest work included, has to fit into the memory of the local model.
MAX_WORK = 20_000
MAX_INSTRUCTIONS = 5_000
MAX_DESCRIPTION = 500
MAX_CRITERIA = 10
MAX_SCORE = 100
MAX_QUOTE = 2_000
MAX_COMMENT = 4_000
