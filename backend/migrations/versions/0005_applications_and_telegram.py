"""Applications for courses, Telegram, notifications

Revision ID: 0005
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _time(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=20)


def _user(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id"], ["users.id"], name=op.f(f"fk_{table}_user_id_users"), ondelete="CASCADE"
    )


def upgrade() -> None:
    op.create_table(
        "course_applications",
        _id(),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("idempotency_key", sa.Uuid(), nullable=False),
        sa.Column(
            "crm_status",
            _enum("crm_status", "waiting", "not_connected", "sent", "failed"),
            server_default="waiting",
            nullable=False,
        ),
        sa.Column("crm_deal_id", sa.String(length=50), nullable=True),
        sa.Column("crm_error", sa.String(length=40), nullable=True),
        _time("status_changed_at"),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        _time("created_at"),
        sa.CheckConstraint(
            "(crm_status = 'sent') = (crm_deal_id IS NOT NULL)",
            name=op.f("ck_course_applications_deal_when_sent"),
        ),
        sa.CheckConstraint(
            "crm_status <> 'failed' OR crm_error IS NOT NULL",
            name=op.f("ck_course_applications_error_if_failed"),
        ),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["courses.id"],
            name=op.f("fk_course_applications_course_id_courses"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_course_applications")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_course_applications_idempotency_key")),
    )
    op.create_index(
        "uq_course_applications_open",
        "course_applications",
        ["course_id", "email"],
        unique=True,
        postgresql_where=sa.text("closed_at IS NULL"),
    )
    op.create_index("ix_course_applications_created_at", "course_applications", ["created_at"])
    op.create_index(
        "ix_course_applications_unsent",
        "course_applications",
        ["status_changed_at"],
        postgresql_where=sa.text("crm_status IN ('waiting', 'not_connected')"),
    )

    op.create_table(
        "telegram_links",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        _time("linked_at"),
        _user("telegram_links"),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_telegram_links")),
        sa.UniqueConstraint("chat_id", name=op.f("uq_telegram_links_chat_id")),
    )
    op.create_table(
        "telegram_link_tokens",
        sa.Column("token_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        _user("telegram_link_tokens"),
        sa.PrimaryKeyConstraint("token_hash", name=op.f("pk_telegram_link_tokens")),
    )
    op.create_index(op.f("ix_telegram_link_tokens_user_id"), "telegram_link_tokens", ["user_id"])

    op.create_table(
        "notifications",
        _id(),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            _enum("kind", "teacher_answer", "review_published", "deadline_reminder"),
            nullable=False,
        ),
        sa.Column("dedupe_key", sa.String(length=200), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        _time("scheduled_at"),
        sa.Column(
            "status",
            _enum("status", "scheduled", "queued", "sent", "skipped", "failed"),
            server_default="scheduled",
            nullable=False,
        ),
        _time("status_changed_at"),
        sa.Column("reason", sa.String(length=40), nullable=True),
        _time("created_at"),
        _user("notifications"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint("dedupe_key", name=op.f("uq_notifications_dedupe_key")),
    )
    op.create_index(
        "ix_notifications_scheduled",
        "notifications",
        ["scheduled_at"],
        postgresql_where=sa.text("status IN ('scheduled', 'queued')"),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])


def downgrade() -> None:
    for table in (
        "notifications",
        "telegram_link_tokens",
        "telegram_links",
        "course_applications",
    ):
        op.drop_table(table)
    # Nobody else handles these events, and an unknown topic would stop the scheduler.
    op.execute("DELETE FROM outbox WHERE topic IN ('crm.create_deal', 'notifications.send')")
