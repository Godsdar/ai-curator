"""Messages for students, waiting for their time or already sent."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, text_enum


class Kind(StrEnum):
    TEACHER_ANSWER = "teacher_answer"
    REVIEW_PUBLISHED = "review_published"
    DEADLINE_REMINDER = "deadline_reminder"


class Status(StrEnum):
    # Waits for its time.
    SCHEDULED = "scheduled"
    # The event is in the queue.
    QUEUED = "queued"
    SENT = "sent"
    # Nobody to send it to, or it is too late to be useful.
    SKIPPED = "skipped"
    FAILED = "failed"


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        # The scheduler looks here every minute.
        Index(
            "ix_notifications_scheduled",
            "scheduled_at",
            postgresql_where=text("status IN ('scheduled', 'queued')"),
        ),
        Index("ix_notifications_user_id", "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[Kind] = mapped_column(text_enum(Kind, "kind"))
    # What the message is about, for example teacher_answer:<id>. One event, one message.
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    # Short pieces for the text, see texts.py.
    payload: Mapped[dict[str, str]] = mapped_column(JSONB)
    scheduled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    status: Mapped[Status] = mapped_column(text_enum(Status, "status"), server_default="scheduled")
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Why it was skipped or has failed.
    reason: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
