"""How long a search takes in one course with many fragments: uv run python -m evals.search_speed

Vectors are random and texts are shuffled from the demo materials: this measures time, not quality.
Every vector of the course is compared, so random ones cost exactly as much as real ones.
"""

import argparse
import asyncio
import json
import random
import re
import statistics
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from testcontainers.community.postgres import PostgresContainer

from app.courses.models import Course, Lesson
from app.demo.course import HERE
from app.materials.models import EMBEDDING_SIZE, Chunk, Kind, Material, Status
from app.retrieval.search import Query, search

BACKEND = Path(__file__).parent.parent
WORDS_IN_FRAGMENT = 140


async def measure(url: str, size: int, repeats: int) -> dict[str, float]:
    rng = random.Random(1)  # noqa: S311
    words = re.findall(r"\S+", " ".join(p.read_text() for p in (HERE / "materials").glob("*.md")))

    def vector() -> list[float]:
        return [rng.gauss(0, 1) for _ in range(EMBEDDING_SIZE)]

    engine = create_async_engine(url)
    async with async_sessionmaker(engine)() as db:
        course = Course(title="Speed", description="", is_published=True)
        db.add(course)
        await db.flush()
        lesson = Lesson(course_id=course.id, position=1, title="Speed", is_published=True)
        db.add(lesson)
        await db.flush()
        ids = {"course_id": course.id, "lesson_id": lesson.id}
        material = Material(
            **ids, original_name="speed.md", kind=Kind.MARKDOWN, size_bytes=1, sha256=bytes(32),
            storage_key="speed", status=Status.READY,
        )  # fmt: skip
        db.add(material)
        await db.flush()
        for start in range(0, size, 500):
            rows = [
                {
                    **ids, "material_id": material.id, "ordinal": n, "heading_path": ["Speed"],
                    "text": " ".join(rng.choices(words, k=WORDS_IN_FRAGMENT)),
                    "embedding": vector(), "embedding_model": "random",
                }
                for n in range(start, min(start + 500, size))
            ]  # fmt: skip
            await db.execute(insert(Chunk), rows)
        await db.commit()
        await db.execute(text("ANALYZE chunks"))

        times = []
        for n in range(repeats + 3):
            question = Query(" ".join(rng.choices(words, k=8)), vector())
            started = time.perf_counter()
            await search(db, ids["course_id"], [question], model="random")
            # The first searches read the table from disk.
            if n >= 3:
                times.append((time.perf_counter() - started) * 1000)
    await engine.dispose()
    p95 = statistics.quantiles(times, n=20)[-1]
    return {"fragments": size, "p50_ms": round(statistics.median(times)), "p95_ms": round(p95)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sizes", type=int, nargs="*", default=[1_000, 10_000])
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args()
    for size in args.sizes:
        with PostgresContainer("pgvector/pgvector:1.0.0-pg18", driver="asyncpg") as container:
            url = container.get_connection_url()
            config = Config(BACKEND / "alembic.ini")
            config.set_main_option("sqlalchemy.url", url)
            command.upgrade(config, "head")
            print(json.dumps(asyncio.run(measure(url, size, args.repeats))))  # noqa: T201


if __name__ == "__main__":
    main()
