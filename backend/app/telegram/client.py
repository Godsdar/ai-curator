"""Telegram Bot API over plain HTTP. The four methods we need do not justify a library."""

import logging
import math
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)
# How long getUpdates waits for a message before it returns an empty list.
POLL_SECONDS = 50
LONGEST_PAUSE = 24 * 3600


class TelegramError(Exception):
    """The code goes to the logs. Telegram's own text is not needed there."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class TelegramUnavailable(TelegramError):
    """Network, overload, a wrong token. Another attempt may help."""


class TelegramBusy(TelegramUnavailable):
    """Too many requests: Telegram itself says how long to wait."""

    def __init__(self, seconds: int) -> None:
        super().__init__("too_many_requests")
        self.seconds = seconds


class TelegramBlocked(TelegramError):
    """The person has blocked the bot or deleted the account."""


class TelegramRejected(TelegramError):
    """The same message will be refused again."""


class Telegram:
    def __init__(self, token: str, *, api_url: str, timeout: float = 10) -> None:
        self._http = httpx.AsyncClient(base_url=f"{api_url.rstrip('/')}/bot{token}/")
        self._timeout = timeout
        self._quiet_until = 0.0

    async def close(self) -> None:
        await self._http.aclose()

    async def name(self) -> str:
        return str((await self._call("getMe"))["username"])

    async def updates(
        self, offset: int | None, *, wait: int = POLL_SECONDS
    ) -> list[dict[str, Any]]:
        """A higher offset also confirms everything before it."""
        params = {"offset": offset, "timeout": wait, "allowed_updates": ["message"]}
        found: list[dict[str, Any]] = await self._call("getUpdates", params, wait=wait)
        return found

    async def send(self, chat_id: int, text: str) -> None:
        # No parse_mode: a plain text needs no escaping and cannot carry hidden links.
        await self._call(
            "sendMessage",
            {"chat_id": chat_id, "text": text, "link_preview_options": {"is_disabled": True}},
        )

    async def _call(
        self, method: str, params: dict[str, Any] | None = None, *, wait: float = 0
    ) -> Any:
        left = self._quiet_until - time.monotonic()
        if left > 0:
            # Asking again before the time is up only makes the pause longer.
            raise TelegramBusy(math.ceil(left))
        try:
            timeout = httpx.Timeout(self._timeout + wait, connect=3)
            reply = await self._http.post(method, json=params or {}, timeout=timeout)
            answer = reply.json()
        except httpx.HTTPError as exc:
            # "from None": the address contains the token and must not reach the log.
            logger.warning("no answer", extra={"method": method, "reason": type(exc).__name__})
            raise TelegramUnavailable("no_connection") from None
        except ValueError:
            raise TelegramUnavailable("bad_response") from None
        if not isinstance(answer, dict):
            raise TelegramUnavailable("bad_response")
        if answer.get("ok"):
            return answer["result"]
        raise self._explain(method, answer)

    def _explain(self, method: str, answer: dict[str, Any]) -> TelegramError:
        """The documentation promises retry_after. The meaning of 400, 401, 403 and 409 is known
        only from practice: the page lists no codes."""
        code = answer.get("error_code")
        logger.warning("Telegram has refused", extra={"method": method, "error_code": code})
        if code == 429:
            seconds = (answer.get("parameters") or {}).get("retry_after", 30)
            seconds = min(max(1, int(seconds)), LONGEST_PAUSE)
            self._quiet_until = time.monotonic() + seconds
            return TelegramBusy(seconds)
        if code == 403:
            return TelegramBlocked("blocked")
        if code == 400:
            return TelegramRejected("rejected")
        if code in {401, 404}:
            return TelegramUnavailable("bad_token")
        # 409: another process or a webhook receives the messages of this bot.
        return TelegramUnavailable(f"error_{code}")
