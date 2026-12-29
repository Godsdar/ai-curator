"""Finds fragments of a course for a question. Decision D6.

Two searches: by meaning (vectors) and by words (full text). The first understands "why is my
query slow", the second does not miss an exact term such as BRIN. Their lists are merged by
place in the list (reciprocal rank fusion), because the scores cannot be compared.
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Text, cast, func, literal, select
from sqlalchemy.dialects.postgresql import REGCONFIG, TSQUERY, aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.vector import cosine_distance
from app.courses.models import Lesson
from app.materials.models import Chunk, Material

CANDIDATES = 20
RRF_K = 60


@dataclass(frozen=True)
class Query:
    text: str
    vector: list[float]


@dataclass(frozen=True)
class Fragment:
    chunk_id: uuid.UUID
    lesson_id: uuid.UUID
    lesson_title: str
    text: str
    heading_path: list[str]
    page_from: int | None
    page_to: int | None


@dataclass(frozen=True)
class Result:
    fragments: list[Fragment]
    # Cosine similarity of the closest fragment. Low means the materials are about something else.
    similarity: float


async def search(
    db: AsyncSession,
    course_id: uuid.UUID,
    queries: Sequence[Query],
    *,
    model: str,
    limit: int = 5,
) -> Result:
    """Only published lessons: a student must not learn about a draft from an answer."""
    visible = (
        select(Chunk.id)
        .join(Lesson, Lesson.id == Chunk.lesson_id)
        .where(Chunk.course_id == course_id, Lesson.is_published, Chunk.embedding_model == model)
    )
    scores: defaultdict[uuid.UUID, float] = defaultdict(float)
    similarity = 0.0
    for query in queries:
        distance = cosine_distance(Chunk.embedding, query.vector)
        by_meaning = await db.execute(
            visible.add_columns(distance).order_by(distance, Chunk.id).limit(CANDIDATES)
        )
        rows = by_meaning.all()
        if rows:
            similarity = max(similarity, 1 - rows[0][1])
        words = _any_word(query.text)
        by_words = await db.scalars(
            visible.where(Chunk.tsv.op("@@")(words))
            .order_by(func.ts_rank_cd(Chunk.tsv, words).desc(), Chunk.id)
            .limit(CANDIDATES)
        )
        for ids in ([row[0] for row in rows], list(by_words)):
            for place, chunk_id in enumerate(ids, 1):
                scores[chunk_id] += 1 / (RRF_K + place)

    best = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))[:limit]
    found = await db.execute(
        select(Chunk, Lesson.title)
        .join(Lesson, Lesson.id == Chunk.lesson_id)
        .where(Chunk.id.in_(best))
    )
    fragments = {
        chunk.id: Fragment(
            chunk_id=chunk.id,
            lesson_id=chunk.lesson_id,
            lesson_title=title,
            text=chunk.text,
            heading_path=chunk.heading_path,
            page_from=chunk.page_from,
            page_to=chunk.page_to,
        )
        for chunk, title in found
    }
    return Result([fragments[i] for i in best if i in fragments], similarity)


async def index_version(db: AsyncSession, course_id: uuid.UUID) -> str:
    """Changes with anything the search can see. Part of the key of cached answers."""
    state = func.concat(Material.id, Material.status_changed_at, Lesson.title)
    version = await db.scalar(
        select(func.md5(func.string_agg(state, aggregate_order_by(literal(","), Material.id))))
        .join(Lesson, Lesson.id == Material.lesson_id)
        .where(Material.course_id == course_id, Lesson.is_published, Material.status == "ready")
    )
    return version or "empty"


def _any_word(question: str) -> object:
    """A question in human words: any of them may match. The usual query requires all of them."""
    every_word = func.plainto_tsquery(literal("russian", REGCONFIG), question)
    return cast(func.replace(cast(every_word, Text), "&", "|"), TSQUERY)
