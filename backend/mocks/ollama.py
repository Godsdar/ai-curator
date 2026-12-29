"""IMITATION of Ollama. It does not think: it compares words and repeats the materials.

Lets the tests and CI run the whole path of a question without a seven-gigabyte model.
Its answers say nothing about the quality of a real one.

    uvicorn mocks.ollama:app --port 11434
"""

import asyncio
import json
import math
import re
import zlib
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

SIZE = 1024
Reply = Callable[[str], str]


def stems(text: str) -> set[str]:
    """The first five letters are almost a stem: "индекс" and "индексами" become equal."""
    return {word[:5] for word in re.findall(r"\w{3,}", text.lower().replace("ё", "е"))}


def embed(text: str) -> list[float]:
    """Texts with common words get close vectors."""
    vector = [0.0] * SIZE
    for stem in stems(text):
        code = zlib.crc32(stem.encode())
        vector[code % SIZE] += 1 if code & 1 << 20 else -1
    length = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / length for x in vector]


def repeat_the_best_fragment(prompt: str) -> str:
    """The first sentence of the fragment that shares most words with the question."""
    question = stems(prompt.rpartition("<вопрос>")[2])
    fragments = re.findall(r'<фрагмент номер="(\d+)"[^>]*>\n(.*?)\n</фрагмент>', prompt, re.DOTALL)
    scored = [(len(question & stems(text)), -int(number), text) for number, text in fragments]
    score, number, text = max(scored, default=(0, 0, ""))
    if not score:
        return "НЕТ_ОТВЕТА"
    return re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0].rstrip(".") + f" [{-number}]."


def review_the_work(prompt: str) -> str:
    """A draft of a review: the more words of a criterion are in the work, the higher the score."""
    work = prompt.partition("<работа>\n")[2].rpartition("\n</работа>")[0]
    first_sentence = re.split(r"(?<=[.!?])\s", work.strip(), maxsplit=1)[0]
    draft: dict[str, Any] = {"commands_in_work": False}
    criteria = re.findall(
        r'<критерий номер="(\d+)" максимум="(\d+)" название="([^"]*)">(.*?)</критерий>',
        prompt,
        re.DOTALL,
    )
    for number, max_score, title, description in criteria:
        expected = stems(f"{title} {description}")
        found = expected & stems(work)
        score = round(int(max_score) * len(found) / max(1, len(expected)))
        draft[f"criterion_{number}"] = {
            "quote": first_sentence[:200] if found else "",
            "comment": f"Имитация проверки: совпало слов {len(found)} из {len(expected)}.",
            "score": score,
        }
    return json.dumps(draft, ensure_ascii=False)


def answer_by_default(prompt: str) -> str:
    is_review = "<критерии>" in prompt
    return review_the_work(prompt) if is_review else repeat_the_best_fragment(prompt)


class FakeOllama:
    def __init__(self, *, pause: float = 0) -> None:
        """The pause between words is for the stack: it shows whether anything on the way
        collects the answer into one piece."""
        self.pause = pause
        # What a test expects from the model. By default it repeats the materials or reviews a work.
        self.reply: Reply = answer_by_default
        self.is_down = False
        self.prompts: list[str] = []
        # The JSON schema of every request, None for an ordinary answer.
        self.schemas: list[Any] = []
        self.embedded: list[str] = []
        self.app = FastAPI(title="Imitation of Ollama", docs_url=None, redoc_url=None)
        self.app.post("/api/embed")(self._embed)
        self.app.post("/api/chat")(self._chat)
        self.app.get("/api/tags")(self._tags)

    async def _tags(self) -> dict[str, Any]:
        return {"models": []}

    async def _embed(self, request: Request) -> Response:
        if self.is_down:
            return JSONResponse({"error": "imitation of a failure"}, 503)
        body = await request.json()
        texts: Sequence[str] = body["input"]
        self.embedded += texts
        return JSONResponse({"model": body["model"], "embeddings": [embed(t) for t in texts]})

    async def _chat(self, request: Request) -> Response:
        if self.is_down:
            return JSONResponse({"error": "imitation of a failure"}, 503)
        body = await request.json()
        prompt: str = body["messages"][-1]["content"]
        self.prompts.append(prompt)
        self.schemas.append(body.get("format"))
        return StreamingResponse(
            self._lines(self.reply(prompt), len(prompt) // 4), media_type="application/x-ndjson"
        )

    async def _lines(self, answer: str, prompt_tokens: int) -> AsyncIterator[str]:
        parts = re.findall(r"\s*\S+|\s+$", answer)
        for part in parts:
            await asyncio.sleep(self.pause)
            yield self._line(part)
        yield self._line(
            "",
            done=True,
            done_reason="stop",
            prompt_eval_count=prompt_tokens,
            eval_count=len(parts),
        )

    @staticmethod
    def _line(text: str, *, done: bool = False, **more: Any) -> str:
        message = {"role": "assistant", "content": text}
        return json.dumps({"message": message, "done": done, **more}, ensure_ascii=False) + "\n"


app = FakeOllama(pause=0.05).app
