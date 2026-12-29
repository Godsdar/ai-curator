"""IMITATION of the Telegram Bot API: getMe, getUpdates with long polling, sendMessage.

Nothing is sent anywhere. A developer plays the student through two addresses of its own:

    uvicorn mocks.telegram:app --port 8001
    curl localhost:8001/imitation -H 'Content-Type: application/json' \\
         -d '{"chat_id": 1, "text": "/start <token>"}'
    curl localhost:8001/imitation
"""

import asyncio
from collections import deque
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

TOKEN = "1:imitation"  # noqa: S105
NAME = "imitation_bot"


class FakeTelegram:
    def __init__(self) -> None:
        # Messages of the bot: who got what.
        self.sent: list[tuple[int, str]] = []
        self.blocked_by: set[int] = set()
        # Errors for the next requests to sendMessage: 429, 400, 500, or "lost" when the message
        # is delivered and the answer is not.
        self.failures: deque[int | str] = deque()
        self.retry_after = 3
        self.requests: list[str] = []
        self.offsets: list[int | None] = []
        self._updates: list[dict[str, Any]] = []
        self._last_id = 100
        self._news = asyncio.Condition()
        self.app = FastAPI(title="Imitation of Telegram", docs_url=None, redoc_url=None)
        self.app.post("/bot{token}/{method}")(self._method)
        self.app.get("/imitation")(self._show)
        self.app.post("/imitation")(self._write)

    async def write(self, chat_id: int, text: str | None, *, kind: str = "private") -> None:
        """A person writes to the bot. Without a text it is a sticker or a photo."""
        self._last_id += 1
        message: dict[str, Any] = {
            "message_id": self._last_id,
            "from": {"id": chat_id, "is_bot": False, "first_name": "Imitation"},
            "chat": {"id": chat_id, "type": kind},
            "date": 0,
        }
        if text is not None:
            message["text"] = text
        async with self._news:
            self._updates.append({"update_id": self._last_id, "message": message})
            self._news.notify_all()

    async def _show(self) -> dict[str, Any]:
        return {"sent": [{"chat_id": chat_id, "text": text} for chat_id, text in self.sent]}

    async def _write(self, request: Request) -> dict[str, bool]:
        body = await request.json()
        await self.write(body["chat_id"], body["text"])
        return {"ok": True}

    async def _method(self, token: str, method: str, request: Request) -> Response:
        self.requests.append(method)
        if token != TOKEN:
            return _refuse(401, "Unauthorized")
        body = await request.json()
        match method:
            case "getMe":
                return _result({"id": 1, "is_bot": True, "first_name": NAME, "username": NAME})
            case "getUpdates":
                return _result(await self._get_updates(body))
            case "sendMessage":
                return self._send(body)
        return _refuse(404, "Not Found")

    async def _get_updates(self, body: dict[str, Any]) -> list[dict[str, Any]]:
        offset = body.get("offset")
        self.offsets.append(offset)
        async with self._news:
            if offset is not None:
                self._updates = [u for u in self._updates if u["update_id"] >= offset]
            try:
                async with asyncio.timeout(body.get("timeout", 0)):
                    await self._news.wait_for(lambda: self._updates)
            except TimeoutError:
                return []
            return list(self._updates)

    def _send(self, body: dict[str, Any]) -> Response:
        failure = self.failures.popleft() if self.failures else None
        if failure == 429:
            more = {"parameters": {"retry_after": self.retry_after}}
            return _refuse(429, f"Too Many Requests: retry after {self.retry_after}", more)
        if isinstance(failure, int):
            return _refuse(failure, "imitation of a failure")
        if body["chat_id"] in self.blocked_by:
            return _refuse(403, "Forbidden: bot was blocked by the user")
        if not 1 <= len(body["text"]) <= 4096:
            return _refuse(400, "Bad Request: message is too long")
        self.sent.append((body["chat_id"], body["text"]))
        if failure == "lost":
            # Promises more bytes than it sends, so the server has to cut the connection.
            return Response(b"", headers={"Content-Length": "1000"})
        return _result({"message_id": len(self.sent)})


def _result(result: Any) -> Response:
    return JSONResponse({"ok": True, "result": result})


def _refuse(code: int, text: str, more: dict[str, Any] | None = None) -> Response:
    return JSONResponse(
        {"ok": False, "error_code": code, "description": text, **(more or {})}, code
    )


app = FakeTelegram().app
