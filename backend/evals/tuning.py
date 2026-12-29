"""Chooses settings on the separate 15 questions: uv run python -m evals.tuning [--ask]

The main 60 questions are never used here, otherwise their result would be too good.
"""

import argparse
import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat import prompt as prompts
from app.core.config import Settings
from app.demo.course import HERE as DEMO
from app.materials.chunks import split
from app.materials.extract import extract
from app.materials.kinds import detect
from app.materials.models import Chunk, Material
from app.retrieval import search as retrieval
from evals.dataset import Question, load_questions
from evals.run import RESULTS, ask, find
from evals.stand import Stand, containers, open_stand, say

SIZES = (1500, 1000, 700, 400)
CANDIDATES = (10, 20, 40)
RANKS = {"ts_rank_cd": func.ts_rank_cd, "ts_rank": func.ts_rank}


async def resplit(db: AsyncSession, stand: Stand, size: int) -> int:
    """The same materials in fragments of another size."""
    await db.execute(delete(Chunk))
    count = 0
    for material in await db.scalars(select(Material)):
        path = DEMO / "materials" / material.original_name
        fragments = split(extract(path, detect(path, path.name) or ""), size)
        texts = ["\n".join([" / ".join(f.heading_path), f.text]).strip() for f in fragments]
        vectors = await stand.models.embedder.embed(texts)
        rows = [
            {
                "material_id": material.id,
                "lesson_id": material.lesson_id,
                "course_id": material.course_id,
                "ordinal": number,
                "text": fragment.text,
                "heading_path": fragment.heading_path,
                "embedding": vector,
                "embedding_model": stand.models.embedder.model,
            }
            for number, (fragment, vector) in enumerate(zip(fragments, vectors, strict=True), 1)
        ]
        await db.execute(insert(Chunk), rows)
        count += len(rows)
    await db.commit()
    return count


async def compare(stand: Stand, questions: list[Question]) -> list[dict[str, Any]]:
    model = stand.models.embedder.model
    vectors = await stand.models.embedder.embed([q.question for q in questions])
    pairs = list(zip(questions, vectors, strict=True))
    rows = []
    async with stand.sessions() as db:
        for size in SIZES:
            count = await resplit(db, stand, size)
            for candidates in CANDIDATES:
                for name, rank in RANKS.items():
                    places, characters = {}, []
                    with patch.multiple(retrieval, CANDIDATES=candidates, RANK=rank):
                        for question, vector in pairs:
                            query = retrieval.Query(question.question, vector)
                            found = await retrieval.search(
                                db, stand.course_id, [query], model=model, limit=20
                            )
                            characters.append(sum(len(f.text) for f in found.fragments[:5]))
                            if question.has_answer:
                                places[question.id] = _place(question, found.fragments)
                    row = {
                        "size": size, "fragments": count, "candidates": candidates, "rank": name,
                        "first": sum(place == 1 for place in places.values()),
                        "in_five": sum(0 < place <= 5 for place in places.values()),
                        "of": len(places), "places": places,
                        "characters": round(sum(characters) / len(characters)),
                    }  # fmt: skip
                    rows.append(row)
                    say(json.dumps(row))
    return rows


def _place(question: Question, fragments: list[retrieval.Fragment]) -> int:
    """0 if it is not in the list."""
    hits = [n for n, f in enumerate(fragments, 1) if question.is_answered_by(f.text)]
    return hits[0] if hits else 0


async def halves(stand: Stand, questions: list[Question]) -> dict[str, dict[str, int]]:
    """The place of the reference in the merged list and in each half of the search alone."""
    places = {}
    for question in questions:
        if question.has_answer:
            _, found = await find(stand, question)
            places[question.id] = {
                way: next(
                    (n for n, name in enumerate(found[way], 1)
                     if question.is_answered_by(stand.texts[name])), 0)
                for way in ("hybrid", "vectors", "words")
            }  # fmt: skip
            say(f"{question.id} {places[question.id]}")
    return places


async def similarities(stand: Stand, questions: list[Question]) -> dict[str, float]:
    found = {}
    for question in questions:
        [vector] = await stand.models.embedder.embed([question.question])
        async with stand.sessions() as db:
            close = await retrieval.by_meaning(
                db, stand.course_id, vector, model=stand.models.embedder.model
            )
        found[question.id] = round(close[0][1], 4)
    for question in sorted(questions, key=lambda q: found[q.id]):
        sign = "+" if question.has_answer else "-"
        say(f"{found[question.id]:.3f} {sign} {question.id} {question.question}")
    return found


async def tune(settings: Settings, questions: list[Question], *, asks: bool) -> dict[str, Any]:
    # Otherwise the threshold that is being chosen would hide the model from us.
    settings.min_similarity = 0
    async with open_stand(settings) as stand:
        result: dict[str, Any] = {"prompt": prompts.VERSION}
        result["similarity"] = await similarities(stand, questions)
        if not asks:
            result["halves"] = await halves(stand, questions)
            return result | {"search": await compare(stand, questions)}
        answers = result["answers"] = {}
        for question in questions:
            row = answers[question.id] = await ask(stand, question)
            say(f"{question.id} {row['status']} {row['reason']} {row['cited']}")
            say(f"    {question.question}\n    {row['text']!r}")
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ask", action="store_true", help="ask the model, to tune the prompt")
    args = parser.parse_args()
    logging.disable(logging.INFO)
    questions = load_questions("tuning")
    # Not inside of asyncio: the migrations start a loop of their own.
    with containers() as settings:
        result = asyncio.run(tune(settings, questions, asks=args.ask))
    kind = "prompt" if args.ask else "search"
    path = RESULTS / f"tuning-{kind}-{datetime.now(UTC):%Y-%m-%d-%H%M}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", "utf-8")
    say(f"Saved: {path}")


if __name__ == "__main__":
    main()
