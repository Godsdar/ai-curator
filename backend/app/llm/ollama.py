"""The local model and the vectors: Ollama. Nothing leaves the school's own machine."""

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from app.llm.base import LLMRejected, LLMUnavailable, Prompt, Usage

# Five fragments, a short history and the answer. The default of Ollama silently cuts long prompts.
CONTEXT = 16_384
# By default a model leaves the memory after five quiet minutes, and the next student waits
# 4-10 seconds more while it loads. Decision D47.
KEEP_LOADED = "30m"


class Ollama:
    name = "ollama"

    def __init__(self, http: httpx.AsyncClient, model: str) -> None:
        self._http = http
        self.model = model

    async def stream(self, prompt: Prompt, usage: Usage) -> AsyncIterator[str]:
        async for part in self._chat(prompt, usage):
            yield part

    async def json(self, prompt: Prompt, schema: dict[str, Any], usage: Usage) -> str:
        return "".join([part async for part in self._chat(prompt, usage, format=schema)])

    async def _chat(self, prompt: Prompt, usage: Usage, **more: Any) -> AsyncIterator[str]:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
            "stream": True,
            "think": False,
            "keep_alive": KEEP_LOADED,
            "options": {"temperature": 0, "num_ctx": CONTEXT, "num_predict": prompt.max_tokens},
            **more,
        }
        try:
            async with self._http.stream("POST", "/api/chat", json=body) as response:
                if response.status_code == 400:
                    # Longer than the memory of the model: another attempt would not help.
                    raise LLMRejected("http_400")
                if response.status_code != 200:
                    raise LLMUnavailable(f"http_{response.status_code}")
                reason = None
                async for line in response.aiter_lines():
                    event = json.loads(line)
                    if "error" in event:
                        raise LLMUnavailable("ollama_error")
                    if text := event["message"]["content"]:
                        yield text
                    if event["done"]:
                        reason = event.get("done_reason")
                        usage.input_tokens = event.get("prompt_eval_count", 0)
                        usage.output_tokens = event.get("eval_count", 0)
        except httpx.HTTPError as exc:
            raise LLMUnavailable("no_connection") from exc
        except (ValueError, KeyError) as exc:
            raise LLMUnavailable("bad_response") from exc
        if reason != "stop":
            raise LLMRejected("max_tokens" if reason == "length" else "cut_off")


class OllamaEmbedder:
    """Vectors always come from one local model, whichever model writes the answers. D7."""

    # Small on purpose: a student's question waits until the current batch ends. Decision D67.
    BATCH = 4

    def __init__(self, http: httpx.AsyncClient, model: str) -> None:
        self._http = http
        self.model = model

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.BATCH):
            batch = list(texts[start : start + self.BATCH])
            try:
                body = {"model": self.model, "input": batch, "keep_alive": KEEP_LOADED}
                reply = await self._http.post("/api/embed", json=body)
                reply.raise_for_status()
                found: list[list[float]] = reply.json()["embeddings"]
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                raise LLMUnavailable("no_vectors") from exc
            if len(found) != len(batch):
                raise LLMUnavailable("no_vectors")
            vectors += found
        return vectors
