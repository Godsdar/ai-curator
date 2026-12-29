"""Connecting Telegram: the page, the one-time address, the bot.

The bot talks to mocks/telegram.py, an IMITATION of the Bot API.
"""

import asyncio
import logging
import os
import re
import signal
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app import bot
from app.core.logging import JsonFormatter
from app.telegram.client import Telegram
from app.telegram.links import Outcome, connect
from app.telegram.models import TelegramLink, TelegramLinkToken
from app.users.models import Role
from mocks.telegram import NAME, TOKEN, FakeTelegram
from tests.conftest import BACKEND, Login, MakeUser
from tests.outside import running, until

PATH = "/api/me/telegram"
CHAT, OTHER_CHAT = 7_000_000_001, 7_000_000_002


@pytest.fixture
def with_bot(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.state.settings, "telegram_bot_name", NAME)


@pytest.fixture
async def student(with_bot: None, make_user: MakeUser, login: Login) -> httpx.AsyncClient:
    await make_user(Role.STUDENT)
    return await login("student@demo.example")


@dataclass
class Messenger:
    fake: FakeTelegram

    async def write(self, text: str | None, chat_id: int = CHAT, *, kind: str = "private") -> str:
        """Sends a message to the bot and waits for its answer. Empty if there is none."""
        before = len(self.fake.sent)
        await self.fake.write(chat_id, text, kind=kind)
        last = self.fake._last_id

        async def handled() -> bool:
            return max((offset or 0 for offset in self.fake.offsets), default=0) > last

        await until(handled)
        return self.fake.sent[-1][1] if len(self.fake.sent) > before else ""


@pytest.fixture
async def messenger(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Messenger]:
    """The bot itself, polling a real HTTP server."""
    monkeypatch.setattr(bot, "LONGEST_PAUSE", 0.05)
    fake = FakeTelegram()
    async with running(fake.app) as url:
        telegram = Telegram(TOKEN, api_url=url)
        task = asyncio.create_task(bot.poll(app.state.session_factory, telegram))
        yield Messenger(fake)
        assert not task.done(), "the bot has stopped"
        task.cancel()
        await telegram.close()


async def address(student: httpx.AsyncClient) -> str:
    reply = await student.post(f"{PATH}/link")
    assert reply.status_code == 200
    assert reply.json()["expires_in"] == 900
    url: str = reply.json()["url"]
    return url


async def token(student: httpx.AsyncClient) -> str:
    return parse_qs(urlsplit(await address(student)).query)["start"][0]


async def connected(client: httpx.AsyncClient) -> bool:
    is_connected: bool = (await client.get(PATH)).json()["connected"]
    return is_connected


async def test_without_a_bot_the_feature_does_not_exist(make_user: MakeUser, login: Login) -> None:
    await make_user(Role.STUDENT)
    student = await login("student@demo.example")
    assert (await student.get(PATH)).json() == {"available": False, "connected": False}
    assert (await student.post(f"{PATH}/link")).status_code == 404


async def test_address_is_accepted_by_telegram_and_only_a_hash_is_stored(
    student: httpx.AsyncClient, db: AsyncSession
) -> None:
    url = urlsplit(await address(student))
    assert (url.scheme, url.netloc, url.path) == ("https", "t.me", f"/{NAME}")
    [value] = parse_qs(url.query)["start"]
    # The documentation: A-Z, a-z, 0-9, _ and -, up to 64 characters.
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", value)
    [stored] = await db.scalars(select(TelegramLinkToken))
    assert value.encode() not in stored.token_hash
    assert len(stored.token_hash) == 32


async def test_student_connects_and_disconnects(
    student: httpx.AsyncClient, messenger: Messenger, db: AsyncSession
) -> None:
    assert not await connected(student)
    reply = await messenger.write(f"/start {await token(student)}")
    assert "Уведомления школы подключены" in reply
    assert await connected(student)
    assert await db.scalar(select(TelegramLink.chat_id)) == CHAT

    assert "отключены" in await messenger.write("/stop")
    assert not await connected(student)
    assert "отключать нечего" in await messenger.write("/stop")

    await messenger.write(f"/start {await token(student)}")
    unused = await token(student)
    assert (await student.delete(PATH)).status_code == 204
    assert not await connected(student)
    # An address opened in another window does not connect the account again.
    assert "больше не действует" in await messenger.write(f"/start {unused}")
    assert (await student.delete(PATH)).status_code == 204


async def test_token_works_once(student: httpx.AsyncClient, messenger: Messenger) -> None:
    value = await token(student)
    await messenger.write(f"/start {value}")
    assert "больше не действует" in await messenger.write(f"/start {value}", OTHER_CHAT)
    # The same message delivered again by Telegram is not an error for the person.
    assert "подключены" in await messenger.write(f"/start {value}")
    await messenger.write("/stop")
    assert "больше не действует" in await messenger.write(f"/start {value}")
    assert not await connected(student)


async def test_old_and_replaced_tokens_do_not_work(
    student: httpx.AsyncClient, messenger: Messenger, db: AsyncSession
) -> None:
    replaced, old = await token(student), await token(student)
    assert "больше не действует" in await messenger.write(f"/start {replaced}")
    await db.execute(update(TelegramLinkToken).values(expires_at=func.now() - timedelta(seconds=1)))
    await db.commit()
    assert "больше не действует" in await messenger.write(f"/start {old}")
    assert "больше не действует" in await messenger.write(f"/start {'A' * 43}")
    assert not await connected(student)


async def test_one_chat_belongs_to_one_account(
    student: httpx.AsyncClient, messenger: Messenger, make_user: MakeUser, login: Login
) -> None:
    await make_user(Role.STUDENT, "second@demo.example")
    second = await login("second@demo.example")
    await messenger.write(f"/start {await token(student)}")
    value = await token(second)
    assert "к другому аккаунту" in await messenger.write(f"/start {value}")
    assert await connected(student)
    assert not await connected(second)
    # The person follows the advice from the answer, and the same address works.
    await messenger.write("/stop")
    assert "подключены" in await messenger.write(f"/start {value}")
    assert await connected(second)
    assert not await connected(student)


async def test_new_phone_replaces_the_old_chat(
    student: httpx.AsyncClient, messenger: Messenger, db: AsyncSession
) -> None:
    await messenger.write(f"/start {await token(student)}")
    await messenger.write(f"/start {await token(student)}", OTHER_CHAT)
    assert list(await db.scalars(select(TelegramLink.chat_id))) == [OTHER_CHAT]


@pytest.mark.parametrize(
    "text", ["привет", "/start", "/start коротко", "/start " + "x" * 4000, "/help", " "]
)
async def test_other_messages_get_a_hint(messenger: Messenger, text: str) -> None:
    assert "не читаю сообщения" in await messenger.write(text)


async def test_group_and_sticker_get_no_answer(
    student: httpx.AsyncClient, messenger: Messenger
) -> None:
    # In a group every member would read what a teacher answers to one student.
    assert await messenger.write(f"/start {await token(student)}", kind="group") == ""
    assert await messenger.write(None) == ""
    assert not await connected(student)


async def test_message_that_breaks_the_code_does_not_stop_the_bot(
    student: httpx.AsyncClient, messenger: Messenger, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise KeyError("a mistake in the code")

    with monkeypatch.context() as patch:
        patch.setattr(bot, "connect", broken)
        assert await messenger.write(f"/start {await token(student)}") == ""
    assert "подключены" in await messenger.write(f"/start {await token(student)}")


async def test_message_is_not_lost_while_the_database_is_down(
    student: httpx.AsyncClient, messenger: Messenger, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = 0

    async def down(*args: Any) -> Outcome:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise OperationalError("SELECT", {}, OSError("the database is down"))
        return await connect(*args)

    monkeypatch.setattr(bot, "connect", down)
    assert "подключены" in await messenger.write(f"/start {await token(student)}")
    assert attempts == 3


async def test_reply_that_cannot_be_sent_does_not_undo_the_connection(
    student: httpx.AsyncClient, messenger: Messenger
) -> None:
    messenger.fake.failures.append(500)
    assert await messenger.write(f"/start {await token(student)}") == ""
    assert await connected(student)


async def test_wrong_token_is_one_line_in_the_log_without_the_token(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(bot, "LONGEST_PAUSE", 0.01)
    caplog.set_level(logging.DEBUG)
    fake = FakeTelegram()
    async with running(fake.app) as url:
        telegram = Telegram("1:very-secret", api_url=url)
        await bot.check_name(telegram, app.state.settings)
        task = asyncio.create_task(bot.poll(app.state.session_factory, telegram))

        async def tried() -> bool:
            return len(fake.requests) > 5

        await until(tried)
        task.cancel()
        await telegram.close()
    log = [JsonFormatter().format(record) for record in caplog.records]
    assert sum("messages are not received" in line for line in log) == 1
    assert "bad_token" in "".join(log)
    assert "very-secret" not in "".join(log)


async def test_wrong_name_is_reported(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    """Otherwise the site would send students to a stranger's bot."""
    async with running(FakeTelegram().app) as url:
        telegram = Telegram(TOKEN, api_url=url)
        for name, lines in (("another_bot", 1), (NAME.upper(), 0)):
            caplog.clear()
            settings = app.state.settings.model_copy(update={"telegram_bot_name": name})
            await bot.check_name(telegram, settings)
            assert sum("TELEGRAM_BOT_NAME" in r.getMessage() for r in caplog.records) == lines
        await telegram.close()


async def process(**more: str) -> asyncio.subprocess.Process:
    env = {
        "PATH": os.environ["PATH"],
        "PYTHONUNBUFFERED": "1",
        "APP_REDIS_URL": "redis://127.0.0.1:1/0",
        "APP_ALLOWED_ORIGINS": '["https://school.example"]',
        "APP_STORAGE_DIR": "/nowhere",
    }
    return await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "app.bot"),
        cwd=BACKEND,
        env=env | more,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )


@pytest.mark.parametrize("has_token", [False, True])
async def test_process_waits_quietly_and_stops_cleanly(database_url: str, has_token: bool) -> None:
    fake = FakeTelegram()
    async with running(fake.app) as url:
        more = {"APP_DATABASE_URL": database_url, "APP_TELEGRAM_BOT_TOKEN": ""}
        if has_token:
            # Compose passes the name as empty when it is not set.
            more |= {"APP_TELEGRAM_BOT_TOKEN": TOKEN, "APP_TELEGRAM_API_URL": url}
        bot_process = await process(**more)
        assert bot_process.stdout is not None
        lines: list[str] = []
        async with asyncio.timeout(15):
            while not any(end in "".join(lines) for end in ("nothing to do", "waiting for")):
                lines.append((await bot_process.stdout.readline()).decode())
        await asyncio.sleep(0.3)
        assert bot_process.returncode is None
        bot_process.send_signal(signal.SIGTERM)
        async with asyncio.timeout(5):
            rest = (await bot_process.stdout.read()).decode()
            assert await bot_process.wait() == 0
        assert "Traceback" not in "".join(lines) + rest
        assert bool(fake.requests) == has_token
