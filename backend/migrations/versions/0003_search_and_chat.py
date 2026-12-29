"""Search, chat, handing over to a teacher, model settings

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.vector import Vector

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at(default: str = "now()") -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text(default), nullable=False
    )


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=20)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # A generated column accepts only immutable functions, and array_to_string is not marked
    # as one because of dates. For text the result never changes, so the wrapper is honest.
    op.execute(
        """
        CREATE FUNCTION chunk_tsv(headings text[], body text) RETURNS tsvector
        LANGUAGE sql IMMUTABLE PARALLEL SAFE
        RETURN setweight(to_tsvector('russian'::regconfig, array_to_string(headings, ' ')), 'A')
            || setweight(to_tsvector('russian'::regconfig, body), 'B')
        """
    )
    # Fragments made in stage 2 have no vectors. The files are still there, so every material
    # simply goes through the queue once more.
    op.execute("DELETE FROM chunks")
    op.execute(
        """
        INSERT INTO outbox (topic, payload)
        SELECT 'materials.process', jsonb_build_object('material_id', id)
        FROM materials WHERE status = 'ready'
        """
    )
    op.execute(
        "UPDATE materials SET status = 'queued', status_changed_at = now() WHERE status = 'ready'"
    )
    op.add_column("chunks", sa.Column("embedding", Vector(1024), nullable=False))
    op.add_column("chunks", sa.Column("embedding_model", sa.String(length=100), nullable=False))
    op.add_column(
        "chunks",
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed("chunk_tsv(heading_path, text)", persisted=True),
            nullable=False,
        ),
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], unique=False, postgresql_using="gin")

    op.create_table(
        "llm_calls",
        _id(),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("provider", sa.String(length=20), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("ttft_ms", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_calls")),
    )
    op.create_index("ix_llm_calls_created_at", "llm_calls", ["created_at"], unique=False)
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=50), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_app_settings_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_app_settings")),
    )

    op.create_table(
        "chat_threads",
        _id(),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("student_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["courses.id"],
            name=op.f("fk_chat_threads_course_id_courses"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["student_id"],
            ["users.id"],
            name=op.f("fk_chat_threads_student_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_threads")),
    )
    op.create_index("ix_chat_threads_student_id", "chat_threads", ["student_id", "course_id"])
    op.create_index(op.f("ix_chat_threads_course_id"), "chat_threads", ["course_id"])
    op.create_table(
        "chat_messages",
        _id(),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("author", _enum("author", "student", "assistant", "teacher"), nullable=False),
        sa.Column(
            "status",
            _enum("status", "streaming", "complete", "refused", "interrupted", "failed"),
            server_default="complete",
            nullable=False,
        ),
        sa.Column("content", sa.Text(), server_default="", nullable=False),
        sa.Column("client_message_id", sa.Uuid(), nullable=True),
        sa.Column("reply_to_id", sa.Uuid(), nullable=True),
        sa.Column("llm_call_id", sa.Uuid(), nullable=True),
        _created_at("clock_timestamp()"),
        sa.ForeignKeyConstraint(
            ["llm_call_id"],
            ["llm_calls.id"],
            name=op.f("fk_chat_messages_llm_call_id_llm_calls"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reply_to_id"],
            ["chat_messages.id"],
            name=op.f("fk_chat_messages_reply_to_id_chat_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["chat_threads.id"],
            name=op.f("fk_chat_messages_thread_id_chat_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_messages")),
        sa.UniqueConstraint(
            "thread_id",
            "client_message_id",
            name=op.f("uq_chat_messages_thread_id_client_message_id"),
        ),
    )
    op.create_index("ix_chat_messages_thread_id", "chat_messages", ["thread_id", "created_at"])
    op.create_index(op.f("ix_chat_messages_reply_to_id"), "chat_messages", ["reply_to_id"])
    op.create_index(
        "ix_chat_messages_streaming",
        "chat_messages",
        ["created_at"],
        postgresql_where=sa.text("status = 'streaming'"),
    )
    op.create_table(
        "message_citations",
        _id(),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("marker", sa.Integer(), nullable=False),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_id", sa.Uuid(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("heading_path", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("page_from", sa.Integer(), nullable=True),
        sa.Column("page_to", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunks.id"],
            name=op.f("fk_message_citations_chunk_id_chunks"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["lesson_id"],
            ["lessons.id"],
            name=op.f("fk_message_citations_lesson_id_lessons"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["chat_messages.id"],
            name=op.f("fk_message_citations_message_id_chat_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_citations")),
        sa.UniqueConstraint(
            "message_id", "marker", name=op.f("uq_message_citations_message_id_marker")
        ),
    )
    op.create_index(op.f("ix_message_citations_chunk_id"), "message_citations", ["chunk_id"])
    op.create_index(op.f("ix_message_citations_lesson_id"), "message_citations", ["lesson_id"])
    op.create_table(
        "handoffs",
        _id(),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("student_id", sa.Uuid(), nullable=False),
        sa.Column(
            "reason",
            _enum("reason", "no_material", "no_answer", "no_citation", "student_asked"),
            nullable=False,
        ),
        sa.Column(
            "status",
            _enum("status", "open", "answered", "closed"),
            server_default="open",
            nullable=False,
        ),
        sa.Column("answer_id", sa.Uuid(), nullable=True),
        sa.Column("closed_by", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["answer_id"],
            ["chat_messages.id"],
            name=op.f("fk_handoffs_answer_id_chat_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["closed_by"],
            ["users.id"],
            name=op.f("fk_handoffs_closed_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["courses.id"],
            name=op.f("fk_handoffs_course_id_courses"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["chat_messages.id"],
            name=op.f("fk_handoffs_question_id_chat_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["student_id"],
            ["users.id"],
            name=op.f("fk_handoffs_student_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_handoffs")),
        sa.UniqueConstraint("question_id", name=op.f("uq_handoffs_question_id")),
    )
    op.create_index("ix_handoffs_course_id", "handoffs", ["course_id", "status", "created_at"])
    op.create_index(op.f("ix_handoffs_student_id"), "handoffs", ["student_id"])


def downgrade() -> None:
    for table in (
        "handoffs",
        "message_citations",
        "chat_messages",
        "chat_threads",
        "app_settings",
        "llm_calls",
    ):
        op.drop_table(table)
    op.drop_index("ix_chunks_tsv", table_name="chunks", postgresql_using="gin")
    for column in ("tsv", "embedding_model", "embedding"):
        op.drop_column("chunks", column)
    op.execute("DROP FUNCTION chunk_tsv(text[], text)")
    # The extension stays: the database may have had it before us.
