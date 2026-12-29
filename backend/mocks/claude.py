"""IMITATION of the Claude API: the streaming part of POST /v1/messages.

Keeps every request body, so a test can check what exactly would have left the school.
"""

import json
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse


class FakeClaude:
    def __init__(self) -> None:
        self.reply: Callable[[str], str] = lambda _: "Ответ [1]."
        self.stop_reason = "end_turn"
        # An HTTP status instead of an answer.
        self.error: int | None = None
        self.requests: list[dict[str, Any]] = []
        self.app = FastAPI(title="Imitation of the Claude API", docs_url=None, redoc_url=None)
        self.app.post("/v1/messages")(self._messages)

    async def _messages(self, request: Request) -> Response:
        body = await request.json()
        self.requests.append(body)
        if self.error:
            error = {"type": "api_error", "message": "imitation of a failure"}
            return JSONResponse({"type": "error", "error": error}, self.error)
        answer = self.reply(body["messages"][-1]["content"])
        return StreamingResponse(
            self._events(body["model"], answer), media_type="text/event-stream"
        )

    async def _events(self, model: str, answer: str) -> AsyncIterator[str]:
        message: dict[str, Any] = {
            "id": "msg_imitation",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 1},
        }
        yield _event("message_start", message=message)
        yield _event("content_block_start", index=0, content_block={"type": "text", "text": ""})
        # Small pieces: placeholders and links get cut in the middle, as in reality.
        for start in range(0, len(answer), 4):
            delta = {"type": "text_delta", "text": answer[start : start + 4]}
            yield _event("content_block_delta", index=0, delta=delta)
        yield _event("content_block_stop", index=0)
        end = {"stop_reason": self.stop_reason, "stop_sequence": None}
        yield _event("message_delta", delta=end, usage={"output_tokens": 200})
        yield _event("message_stop")


def _event(name: str, **data: Any) -> str:
    return f"event: {name}\ndata: {json.dumps({'type': name, **data}, ensure_ascii=False)}\n\n"
