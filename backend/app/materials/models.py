"""Uploaded files and the text fragments made from them."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, text_enum
from app.core.vector import Vector

# The size of a bge-m3 vector. Another model means another migration.
EMBEDDING_SIZE = 1024


class Kind(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    MARKDOWN = "markdown"


class Status(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class Material(Base):
    __tablename__ = "materials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["lesson_id", "course_id"], ["lessons.id", "lessons.course_id"], ondelete="CASCADE"
        ),
        # The same file cannot be added to a lesson twice.
        UniqueConstraint("lesson_id", "sha256"),
        UniqueConstraint("id", "lesson_id", "course_id"),
        CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="error_only_failed"),
        Index("ix_materials_course_id", "course_id"),
        # The scheduler looks here for tasks that got stuck.
        Index(
            "ix_materials_unfinished",
            "status_changed_at",
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    course_id: Mapped[uuid.UUID]
    lesson_id: Mapped[uuid.UUID]
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    original_name: Mapped[str] = mapped_column(String(255))
    kind: Mapped[Kind] = mapped_column(text_enum(Kind, "kind"))
    size_bytes: Mapped[int]
    sha256: Mapped[bytes] = mapped_column(LargeBinary(32))
    # A random name on disk. The name given by the user never becomes part of a path.
    storage_key: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[Status] = mapped_column(text_enum(Status, "status"), server_default="queued")
    error_code: Mapped[str | None] = mapped_column(String(30))
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Chunk(Base):
    """A fragment of a material: what the search finds and what an answer cites."""

    __tablename__ = "chunks"
    __table_args__ = (
        # The course is repeated here on purpose: every search is filtered by it,
        # and the composite key keeps it from disagreeing with the material.
        ForeignKeyConstraint(
            ["material_id", "lesson_id", "course_id"],
            ["materials.id", "materials.lesson_id", "materials.course_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("material_id", "ordinal"),
        Index("ix_chunks_course_id", "course_id"),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    material_id: Mapped[uuid.UUID]
    lesson_id: Mapped[uuid.UUID]
    course_id: Mapped[uuid.UUID]
    ordinal: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    # Only PDF has pages.
    page_from: Mapped[int | None]
    page_to: Mapped[int | None]
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_SIZE))
    # Vectors of different models cannot be compared.
    embedding_model: Mapped[str] = mapped_column(String(100))
    # Headings weigh more than the text. The function comes from migration 0003.
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("chunk_tsv(heading_path, text)", persisted=True)
    )
