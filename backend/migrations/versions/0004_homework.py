"""Assignments, works, drafts of the model and reviews of teachers

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _time(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _foreign_key(table: str, column: str, target: str, ondelete: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}"), ondelete=ondelete
    )


def _scored_items(table: str, parent: str, parent_table: str, *more: sa.Column[object]) -> None:
    """A draft and a review have the same shape, that is what makes them comparable."""
    op.create_table(
        table,
        _id(),
        sa.Column(parent, sa.Uuid(), nullable=False),
        sa.Column("criterion_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        *more,
        sa.Column("comment", sa.Text(), nullable=False),
        sa.CheckConstraint("score >= 0", name=op.f(f"ck_{table}_score_not_negative")),
        _foreign_key(table, parent, parent_table, "CASCADE"),
        _foreign_key(table, "criterion_id", "criteria", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint(parent, "criterion_id", name=op.f(f"uq_{table}_{parent}_criterion_id")),
    )
    op.create_index(op.f(f"ix_{table}_criterion_id"), table, ["criterion_id"])


def upgrade() -> None:
    op.create_table(
        "assignments",
        _id(),
        sa.Column("lesson_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("instructions_md", sa.Text(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("is_published", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _time("created_at"),
        sa.CheckConstraint("max_attempts > 0", name=op.f("ck_assignments_max_attempts_positive")),
        _foreign_key("assignments", "lesson_id", "lessons", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assignments")),
    )
    op.create_index(op.f("ix_assignments_lesson_id"), "assignments", ["lesson_id"])
    op.create_table(
        "criteria",
        _id(),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("max_score", sa.Integer(), nullable=False),
        _time("created_at"),
        sa.CheckConstraint("max_score > 0", name=op.f("ck_criteria_max_score_positive")),
        _foreign_key("criteria", "assignment_id", "assignments", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_criteria")),
        sa.UniqueConstraint(
            "assignment_id", "position", name=op.f("uq_criteria_assignment_id_position")
        ),
    )
    op.create_table(
        "submissions",
        _id(),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("student_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "submitted",
                "drafting",
                "draft_ready",
                "draft_failed",
                "published",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            server_default="submitted",
            nullable=False,
        ),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        _time("status_changed_at"),
        _time("submitted_at"),
        sa.CheckConstraint("attempt_no > 0", name=op.f("ck_submissions_attempt_no_positive")),
        sa.CheckConstraint(
            "(status = 'draft_failed') = (error_code IS NOT NULL)",
            name=op.f("ck_submissions_error_only_failed"),
        ),
        _foreign_key("submissions", "assignment_id", "assignments", "CASCADE"),
        _foreign_key("submissions", "student_id", "users", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submissions")),
        sa.UniqueConstraint(
            "assignment_id",
            "student_id",
            "attempt_no",
            name=op.f("uq_submissions_assignment_id_student_id_attempt_no"),
        ),
    )
    op.create_index(op.f("ix_submissions_student_id"), "submissions", ["student_id"])
    op.create_index(
        "ix_submissions_waiting",
        "submissions",
        ["submitted_at"],
        postgresql_where=sa.text("status <> 'published'"),
    )
    op.create_index(
        "ix_submissions_unfinished",
        "submissions",
        ["status_changed_at"],
        postgresql_where=sa.text("status IN ('submitted', 'drafting')"),
    )
    op.create_table(
        "review_drafts",
        _id(),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("llm_call_id", sa.Uuid(), nullable=True),
        sa.Column("injection_suspected", sa.Boolean(), nullable=False),
        _time("created_at"),
        _foreign_key("review_drafts", "submission_id", "submissions", "CASCADE"),
        _foreign_key("review_drafts", "llm_call_id", "llm_calls", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_drafts")),
        sa.UniqueConstraint("submission_id", name=op.f("uq_review_drafts_submission_id")),
    )
    _scored_items(
        "review_draft_items",
        "draft_id",
        "review_drafts",
        sa.Column("quote_found", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "reviews",
        _id(),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("teacher_id", sa.Uuid(), nullable=True),
        sa.Column("draft_id", sa.Uuid(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        _time("published_at"),
        _foreign_key("reviews", "submission_id", "submissions", "CASCADE"),
        _foreign_key("reviews", "teacher_id", "users", "SET NULL"),
        _foreign_key("reviews", "draft_id", "review_drafts", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reviews")),
        sa.UniqueConstraint("submission_id", name=op.f("uq_reviews_submission_id")),
    )
    _scored_items("review_items", "review_id", "reviews")


def downgrade() -> None:
    for table in (
        "review_items",
        "reviews",
        "review_draft_items",
        "review_drafts",
        "submissions",
        "criteria",
        "assignments",
    ):
        op.drop_table(table)
    # Events of a queue that the code before this migration does not know.
    op.execute("DELETE FROM outbox WHERE topic = 'homework.review'")
