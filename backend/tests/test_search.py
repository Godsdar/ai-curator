"""The search itself, with vectors made by hand: no model, real PostgreSQL."""

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.materials.models import EMBEDDING_SIZE, Chunk
from app.retrieval.search import CANDIDATES, Fragment, Query, search
from tests.conftest import MakeUser
from tests.school import Class, add_material, make_class


def vector(*parts: float) -> list[float]:
    return [*parts, *[0.0] * (EMBEDDING_SIZE - len(parts))]


@pytest.fixture
async def mine(db: AsyncSession, make_user: MakeUser) -> Class:
    return await make_class(db, make_user, "a")


async def place(db: AsyncSession, text: str, *parts: float) -> None:
    await db.execute(update(Chunk).where(Chunk.text == text).values(embedding=vector(*parts)))
    await db.commit()


async def find(db: AsyncSession, mine: Class, text: str, *parts: float) -> list[Fragment]:
    query = Query(text, vector(*parts))
    return (await search(db, mine.course.id, [query], model="bge-m3")).fragments


async def test_rare_term_is_found_even_if_its_vector_is_the_furthest(
    db: AsyncSession, mine: Class
) -> None:
    # More neighbours than the search by meaning looks at.
    others = [f"Соседний фрагмент {n}." for n in range(CANDIDATES + 5)]
    rare = "BRIN хранит минимум и максимум."
    await add_material(db, mine.lesson, *others, rare)
    for text in others:
        await place(db, text, 1)
    await place(db, rare, 0, 1)
    # "Работает" is not in the fragment: one common word has to be enough.
    assert rare in [f.text for f in await find(db, mine, "Как работает BRIN?", 1)]


async def test_found_by_both_searches_goes_first(db: AsyncSession, mine: Class) -> None:
    await add_material(
        db, mine.lesson, "Индекс и таблица.", "Индекс: план с индексом.", "Команда VACUUM."
    )
    await place(db, "Индекс и таблица.", 0.5, 1)
    await place(db, "Индекс: план с индексом.", 0.9, 0.1)
    await place(db, "Команда VACUUM.", 1)
    found = [f.text for f in await find(db, mine, "индекс", 1)]
    # The first by words and the second by meaning. The closest vector alone is worth less.
    assert found == ["Индекс: план с индексом.", "Индекс и таблица.", "Команда VACUUM."]


async def test_vectors_of_another_model_are_not_compared(db: AsyncSession, mine: Class) -> None:
    await add_material(db, mine.lesson, "Старый индекс.", "Новый индекс.")
    await db.execute(
        update(Chunk).where(Chunk.text == "Старый индекс.").values(embedding_model="old-model")
    )
    await db.commit()
    assert [f.text for f in await find(db, mine, "индекс", 1)] == ["Новый индекс."]


async def test_words_in_a_heading_are_searched_too(db: AsyncSession, mine: Class) -> None:
    others = [f"Соседний фрагмент {n}." for n in range(CANDIDATES + 5)]
    await add_material(db, mine.lesson, *others)
    await add_material(db, mine.lesson, "Он хранит минимум.", heading="Индекс BRIN")
    for text in others:
        await place(db, text, 1)
    await place(db, "Он хранит минимум.", 0, 1)
    found = await find(db, mine, "BRIN", 1)
    assert [f.heading_path for f in found if f.text == "Он хранит минимум."] == [["Индекс BRIN"]]
