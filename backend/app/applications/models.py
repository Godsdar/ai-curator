"""Applications for a course: people who have no account yet."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, text_enum


class CrmStatus(StrEnum):
    # The event is in the queue, or a new attempt is waiting for its time.
    WAITING = "waiting"
    # The server has no address of a CRM. The application is sent once it gets one.
    NOT_CONNECTED = "not_connected"
    SENT = "sent"
    # Another attempt needs a person: a wrong setting, or all attempts are used up.
    FAILED = "failed"


class CourseApplication(Base):
    """The row exists only with the consent to processing personal data, so its creation time
    is also the time of the consent."""

    __tablename__ = "course_applications"
    __table_args__ = (
        # One open application per course and email. The email is stored in lower case.
        Index(
            "uq_course_applications_open",
            "course_id",
            "email",
            unique=True,
            postgresql_where=text("closed_at IS NULL"),
        ),
        CheckConstraint("(crm_status = 'sent') = (crm_deal_id IS NOT NULL)", name="deal_when_sent"),
        CheckConstraint("crm_status <> 'failed' OR crm_error IS NOT NULL", name="error_if_failed"),
        Index("ix_course_applications_created_at", "created_at"),
        # The scheduler looks here for the ones left behind.
        Index(
            "ix_course_applications_unsent",
            "status_changed_at",
            postgresql_where=text("crm_status IN ('waiting', 'not_connected')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    course_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"))
    full_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254))
    phone: Mapped[str] = mapped_column(String(20))
    # From a repeated form: a corrected typo, or a stranger who knows the email. A person decides.
    other_phone: Mapped[str | None] = mapped_column(String(20))
    # Made by the page. The same key means the same form, sent once more.
    idempotency_key: Mapped[uuid.UUID] = mapped_column(unique=True)
    crm_status: Mapped[CrmStatus] = mapped_column(
        text_enum(CrmStatus, "crm_status"), server_default="waiting"
    )
    crm_deal_id: Mapped[str | None] = mapped_column(String(50))
    # Also set while waiting: why the last attempt did not work.
    crm_error: Mapped[str | None] = mapped_column(String(40))
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # After this the same person may apply for the same course again.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
