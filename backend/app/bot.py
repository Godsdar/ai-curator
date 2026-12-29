"""Receives /start and /stop in Telegram: python -m app.bot. Decision D54.

Long polling, not a webhook: the server needs no address that Telegram can reach.
"""

import asyncio
import contextlib
import logging
import re
from typing import Any

import app.models  # noqa: F401  see the comment there
from app.core.config import IntegrationSettings, Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import UNAVAILABLE
from app.core.logging import configure_logging
from app.core.metrics import serve_metrics
from app.materials.processing import Sessions
from app.telegram.client import Telegram, TelegramBusy, TelegramError
from app.telegram.links import Outcome, connect, disconnect_chat
from app.worker import stop_on_signal

logger = logging.getLogger(__name__)
LONGEST_PAUSE = 60

ANSWERS = {
    Outcome.CONNECTED: "Уведомления школы подключены. Здесь будут ответы преподавателей и"
    " напоминания о сроках.\n\nЕсли вы их не подключали, отправьте /stop",
    Outcome.BAD_TOKEN: "Эта ссылка больше не действует. Откройте сайт школы и нажмите"
    " «Подключить Telegram» ещё раз",
    Outcome.TAKEN: "Этот Telegram подключён к другому аккаунту школы. Чтобы сменить аккаунт,"
    " отправьте /stop и откройте ссылку ещё раз",
}
DISCONNECTED = "Уведомления отключены. Подключить их снова можно на сайте школы"
NOT_CONNECTED = "Уведомления не подключены, отключать нечего"
HELP = (
    "Я присылаю уведомления школы и не читаю сообщения. Подключить уведомления можно на сайте"
    " школы, отключить: /stop"
)


async def answer(sessions: Sessions, text: str, chat_id: int) -> str:
    command, _, argument = text.strip().partition(" ")
    async with sessions() as db:
        if command == "/start" and re.fullmatch(r"[A-Za-z0-9_-]{20,64}", argument.strip()):
            return ANSWERS[await connect(db, argument.strip(), chat_id)]
        if command == "/stop":
            return DISCONNECTED if await disconnect_chat(db, chat_id) else NOT_CONNECTED
    return HELP


async def handle(sessions: Sessions, telegram: Telegram, update: dict[str, Any]) -> None:
    message = update.get("message") or {}
    chat, text = message.get("chat") or {}, message.get("text")
    # In a group everyone would read the answers of a teacher to one student.
    if chat.get("type") != "private" or not text:
        return
    reply = await answer(sessions, text, chat["id"])
    try:
        await telegram.send(chat["id"], reply)
    except TelegramError as exc:
        # The change itself is saved, and the site shows it too.
        logger.warning("the reply was not sent", extra={"reason": exc.code})


async def poll(sessions: Sessions, telegram: Telegram) -> None:
    offset: int | None = None
    failures = 0
    while True:
        try:
            for update in await telegram.updates(offset):
                try:
                    await handle(sessions, telegram, update)
                except UNAVAILABLE:
                    # The database is down. The offset stays, so the message comes again.
                    raise
                except Exception:
                    # One message that breaks the code must not stop all the others.
                    logger.exception("the message was skipped")
                offset = update["update_id"] + 1
        except (TelegramError, *UNAVAILABLE) as exc:
            failures += 1
            pause = min(2**failures, LONGEST_PAUSE)
            if isinstance(exc, TelegramBusy):
                pause = exc.seconds
            # One line for the whole outage.
            if failures == 1:
                reason = exc.code if isinstance(exc, TelegramError) else type(exc).__name__
                logger.error("messages are not received", extra={"reason": reason})
            await asyncio.sleep(pause)
        else:
            if failures:
                logger.info("messages are received again")
            failures = 0


async def check_name(telegram: Telegram, settings: Settings) -> None:
    """With a wrong name the addresses on the site would lead to someone else's bot."""
    try:
        name = await telegram.name()
    except TelegramError as exc:
        logger.error("the bot does not answer", extra={"reason": exc.code})
        return
    # t.me does not care about capital letters.
    if name.lower() != (settings.telegram_bot_name or "").lower():
        logger.error("TELEGRAM_BOT_NAME is wrong", extra={"right_name": name})


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    serve_metrics(settings.metrics_port)
    stop = stop_on_signal()
    integrations = IntegrationSettings()
    if integrations.telegram_bot_token is None:
        # Not an error: a school may live without Telegram. Compose must not restart us forever.
        logger.info("there is no TELEGRAM_BOT_TOKEN, nothing to do")
        await stop.wait()
        return
    engine = create_engine(str(settings.database_url))
    telegram = Telegram(
        integrations.telegram_bot_token.get_secret_value(),
        api_url=str(integrations.telegram_api_url),
    )
    await check_name(telegram, settings)
    logger.info("waiting for messages")
    polling = asyncio.create_task(poll(create_session_factory(engine), telegram))
    await asyncio.wait({polling, asyncio.create_task(stop.wait())}, return_when="FIRST_COMPLETED")
    # Whatever was not finished comes again after the start: it has not been confirmed.
    polling.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await polling
    await telegram.close()
    await engine.dispose()
    logger.info("stopped")


if __name__ == "__main__":
    asyncio.run(main())
