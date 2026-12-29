"""Notifications: saved together with their cause, sent once, never to the wrong person."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import worker
from app.messaging.models import OutboxEvent
from app.messaging.topics import SEND_NOTIFICATION
from app.notifications.models import Kind, Notification
from app.notifications.sending import put_off, queue_due, send_notification
from app.notifications.service import notify
from app.notifications.texts import message_text, shorten
from app.telegram.client import Telegram, TelegramUnavailable
from app.telegram.models import TelegramLink
from app.users.models import Role, User
from mocks.telegram import TOKEN, FakeTelegram
from tests.conftest import Login, MakeUser
from tests.outside import FAST, queue_of, running, until
from tests.school import make_class

CHAT = 7_000_000_001
SITE = "https://school.example"
REVIEW = {"course": "PostgreSQL", "assignment": "Индексы", "path": "/courses/1"}


@dataclass
class Stand:
    fake: FakeTelegram
    telegram: Telegram
    app: FastAPI
    db: AsyncSession
    student: User

    async def notify(
        self,
        key: str = "review:1",
        *,
        payload: dict[str, str] = REVIEW,
        at: datetime | None = None,
    ) -> None:
        kind = Kind.REVIEW_PUBLISHED
        async with self.app.state.session_factory() as db:
            await notify(db, self.student.id, kind, dedupe_key=key, payload=payload, at=at)
            await db.commit()

    async def queue(self) -> int:
        return await queue_due(self.app.state.session_factory, queued=timedelta(minutes=20))

    async def send(self, telegram: Telegram | None = None) -> None:
        """What the worker does with each event."""
        for payload in await self.db.scalars(select(OutboxEvent.payload)):
            await self.send_one(uuid.UUID(payload["notification_id"]), telegram or self.telegram)

    async def send_one(self, notification_id: uuid.UUID, telegram: Telegram | None) -> None:
        sessions = self.app.state.session_factory
        await send_notification(sessions, telegram, notification_id, site_url=SITE)

    async def states(self) -> list[tuple[str, str | None]]:
        query = select(Notification).order_by(Notification.dedupe_key)
        rows = await self.db.scalars(query.execution_options(populate_existing=True))
        found = [(str(n.status), n.reason) for n in rows]
        await self.db.commit()
        return found


@pytest.fixture
async def stand(app: FastAPI, db: AsyncSession, make_user: MakeUser) -> AsyncIterator[Stand]:
    student = await make_user(Role.STUDENT)
    db.add(TelegramLink(user_id=student.id, chat_id=CHAT))
    await db.commit()
    fake = FakeTelegram()
    async with running(fake.app) as url:
        telegram = Telegram(TOKEN, api_url=url)
        yield Stand(fake, telegram, app, db, student)
        await telegram.close()


async def test_teachers_answer_reaches_the_student(
    stand: Stand, db: AsyncSession, make_user: MakeUser, login: Login
) -> None:
    mine = await make_class(db, make_user, "a")
    db.add(TelegramLink(user_id=mine.student_id, chat_id=42))
    await db.commit()
    teacher = await login(mine.teacher)
    path = f"/api/handoffs/{mine.ids['handoff_id']}/answer"
    long = "Начните с <b>EXPLAIN</b>. " + "Очень подробно. " * 100
    assert (await teacher.post(path, json={"text": long})).status_code == 204
    # The second click is refused and adds nothing.
    assert (await teacher.post(path, json={"text": long})).status_code == 409
    assert await stand.queue() == 1
    await stand.send()
    [(chat_id, text)] = stand.fake.sent
    assert chat_id == 42
    assert text.startswith("Преподаватель ответил на ваш вопрос.\nКурс: Курс a\n\nВопрос: Вопрос a")
    # Markup is shown as it is, and only a preview leaves the school.
    assert "Ответ: Начните с <b>EXPLAIN</b>. Очень" in text
    # The link opens the very conversation with the answer.
    conversation = f"/courses/{mine.course.id}/chat?thread={mine.ids['thread_id']}"
    assert text.endswith(f"…\n\nОткрыть на сайте: {SITE}{conversation}")
    assert len(text) < 450
    assert await stand.states() == [("sent", None)]

    # An answer to another question is another message.
    other = await make_class(db, make_user, "b")
    db.add(TelegramLink(user_id=other.student_id, chat_id=43))
    await db.commit()
    teacher = await login(other.teacher)
    path = f"/api/handoffs/{other.ids['handoff_id']}/answer"
    assert (await teacher.post(path, json={"text": "Да"})).status_code == 204
    assert await stand.queue() == 1
    await stand.send()
    assert [chat_id for chat_id, _ in stand.fake.sent] == [42, 43]


async def test_same_key_twice_is_one_message(stand: Stand) -> None:
    await asyncio.gather(*(stand.notify() for _ in range(5)))
    await stand.queue()
    await stand.send()
    await stand.notify()
    assert await stand.queue() == 0
    assert len(stand.fake.sent) == 1


async def test_notification_lives_and_dies_with_the_change_it_is_about(
    stand: Stand, db: AsyncSession
) -> None:
    await notify(db, stand.student.id, Kind.REVIEW_PUBLISHED, dedupe_key="review:1", payload=REVIEW)
    await db.rollback()
    assert await stand.states() == []


async def test_wrong_payload_is_noticed_by_its_author(stand: Stand) -> None:
    for payload in ({}, REVIEW | {"score": "5"}):
        with pytest.raises(ValueError, match="needs exactly"):
            await stand.notify(payload=payload)


async def test_only_due_ones_are_sent(stand: Stand) -> None:
    now = datetime.now(UTC)
    await stand.notify("a", at=now + timedelta(hours=1))
    await stand.notify("b", at=now - timedelta(seconds=1))
    assert await stand.queue() == 1
    assert await stand.states() == [("scheduled", None), ("queued", None)]


async def test_repeated_event_does_not_send_twice(stand: Stand, rabbitmq_url: str) -> None:
    await stand.notify()
    await stand.queue()
    sessions = stand.app.state.session_factory
    async with sessions() as db:
        payload = await db.scalar(select(OutboxEvent.payload))
        db.add_all(OutboxEvent(topic=SEND_NOTIFICATION, payload=payload) for _ in range(3))
        await db.commit()
    # Several workers at once, then the real queue with the same events.
    [notification_id] = await stand.db.scalars(select(Notification.id))
    sending = (stand.send_one(notification_id, stand.telegram) for _ in range(3))
    await asyncio.gather(*sending)
    settings = stand.app.state.settings
    consumer = worker.notification_consumer(sessions, stand.telegram, settings, FAST)
    async with queue_of(rabbitmq_url, sessions, SEND_NOTIFICATION, consumer) as dead:
        await asyncio.sleep(0.3)
        assert await dead() == 0
    assert len(stand.fake.sent) == 1


async def test_failure_is_retried_by_the_queue(stand: Stand, rabbitmq_url: str) -> None:
    stand.fake.failures.append(500)
    await stand.notify()
    await stand.queue()
    sessions, settings = stand.app.state.session_factory, stand.app.state.settings
    consumer = worker.notification_consumer(sessions, stand.telegram, settings, FAST)

    async def is_sent() -> bool:
        return await stand.states() == [("sent", None)]

    async with queue_of(rabbitmq_url, sessions, SEND_NOTIFICATION, consumer):
        await until(is_sent)

    stand.fake.failures.extend([500] * FAST.attempts)
    await stand.notify("review:2")
    await stand.queue()

    async def is_put_off() -> bool:
        return (await stand.states())[1] == ("scheduled", "retries_exhausted")

    async with queue_of(rabbitmq_url, sessions, SEND_NOTIFICATION, consumer):
        await until(is_put_off)
    assert len(stand.fake.sent) == 1
    # Telegram is back half an hour later, and the student still gets the message.
    assert await stand.queue() == 0
    await stand.db.execute(update(Notification).values(scheduled_at=func.now()))
    await stand.db.commit()
    assert await stand.queue() == 1

    async def are_sent() -> bool:
        return await stand.states() == [("sent", None)] * 2

    async with queue_of(rabbitmq_url, sessions, SEND_NOTIFICATION, consumer):
        await until(are_sent)


async def test_after_a_day_a_message_is_given_up(stand: Stand, db: AsyncSession) -> None:
    for key, age in (("a", timedelta(hours=23)), ("b", timedelta(hours=25))):
        await stand.notify(key)
        await db.execute(
            update(Notification)
            .where(Notification.dedupe_key == key)
            .values(created_at=func.now() - age)
        )
    await db.commit()
    await stand.queue()
    for notification_id in await db.scalars(select(Notification.id)):
        await put_off(stand.app.state.session_factory, notification_id)
    states = [("scheduled", "retries_exhausted"), ("failed", "retries_exhausted")]
    assert await stand.states() == states


async def test_lost_answer_is_the_one_case_with_a_second_message(stand: Stand) -> None:
    """Not a wish but a fact to know about: the Bot API has no key against repeats. D55."""
    stand.fake.failures.append("lost")
    await stand.notify()
    await stand.queue()
    with pytest.raises(TelegramUnavailable):
        await stand.send()
    assert await stand.states() == [("queued", None)]
    await stand.send()
    assert len(stand.fake.sent) == 2


async def test_pause_asked_by_telegram_is_respected(stand: Stand, db: AsyncSession) -> None:
    stand.fake.failures.append(429)
    stand.fake.retry_after = 1
    for key in ("a", "b"):
        await stand.notify(key)
    await stand.queue()
    await stand.send()
    # The second one did not even try: the pause is for the whole bot.
    assert stand.fake.requests == ["sendMessage"]
    assert await stand.states() == [("scheduled", "too_many_requests")] * 2
    assert await stand.queue() == 0
    left = await db.scalar(select(func.max(Notification.scheduled_at) - func.now()))
    assert left is not None
    assert timedelta(0) < left <= timedelta(seconds=1)
    await db.commit()
    await asyncio.sleep(1.1)
    assert await stand.queue() == 2
    await stand.send()
    assert await stand.states() == [("sent", None)] * 2
    assert len(stand.fake.sent) == 2


async def test_blocked_bot_is_disconnected(stand: Stand, db: AsyncSession) -> None:
    stand.fake.blocked_by.add(CHAT)
    for key in ("a", "b"):
        await stand.notify(key)
    await stand.queue()
    await stand.send()
    assert await stand.states() == [("skipped", "blocked"), ("skipped", "not_connected")]
    assert await db.scalar(select(func.count()).select_from(TelegramLink)) == 0
    assert stand.fake.requests == ["sendMessage"]


async def test_refused_message_is_not_repeated(stand: Stand) -> None:
    stand.fake.failures.append(400)
    await stand.notify()
    await stand.queue()
    await stand.send()
    assert await stand.states() == [("failed", "rejected")]


async def test_nobody_to_send_to(stand: Stand, db: AsyncSession) -> None:
    await stand.notify("a")
    await stand.queue()
    [notification_id] = await db.scalars(select(Notification.id))
    await stand.send_one(notification_id, None)
    await db.execute(update(User).values(is_active=False))
    await db.commit()
    await stand.notify("b")
    await stand.queue()
    await stand.send()
    await db.execute(delete(TelegramLink))
    await db.execute(update(User).values(is_active=True))
    await db.commit()
    await stand.notify("c")
    await stand.queue()
    await stand.send()
    assert await stand.states() == [("skipped", "not_connected")] * 3
    # Not kept for later: a pile of old messages on the first day would only confuse.
    assert await stand.queue() == 0
    assert stand.fake.sent == []


async def test_lost_event_is_repeated(stand: Stand, db: AsyncSession) -> None:
    await stand.notify()
    assert await stand.queue() == 1
    hour_ago = func.now() - timedelta(hours=1)
    await db.execute(update(Notification).values(status_changed_at=hour_ago))
    await db.commit()
    # The one being sent right now is left alone.
    await db.scalar(select(Notification).with_for_update())
    async with asyncio.timeout(2):
        assert await stand.queue() == 0
    await db.rollback()
    assert await stand.queue() == 1


NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("due_at", "left"),
    [
        # Another time zone, the same moment as 12:59 UTC.
        ("2026-12-29T15:59:00+03:00", "меньше часа"),
        ("2026-12-30T11:59:00+00:00", "23 ч"),
        ("2026-12-31T11:59:00+00:00", "47 ч"),
        ("2027-01-01T12:00:00+00:00", "3 дн"),
    ],
)
def test_reminder_says_how_much_time_is_left(due_at: str, left: str) -> None:
    text = message_text(Kind.DEADLINE_REMINDER, REVIEW | {"due_at": due_at}, site_url=SITE, now=NOW)
    assert text is not None
    assert text.startswith(f"До срока сдачи работы «Индексы» осталось {left}.\nКурс: PostgreSQL")
    assert text.endswith(f"Сдать на сайте: {SITE}/courses/1")


async def test_reminder_after_the_deadline_is_not_sent(stand: Stand, db: AsyncSession) -> None:
    due_at = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    await notify(
        db,
        stand.student.id,
        Kind.DEADLINE_REMINDER,
        dedupe_key="deadline:1",
        payload=REVIEW | {"due_at": due_at},
    )
    await db.commit()
    await stand.queue()
    await stand.send()
    assert await stand.states() == [("skipped", "too_late")]


def test_review_text() -> None:
    text = message_text(Kind.REVIEW_PUBLISHED, REVIEW, site_url=SITE, now=NOW)
    assert text == (
        "Работа «Индексы» проверена.\nКурс: PostgreSQL\n\n"
        f"Оценка и комментарии на сайте: {SITE}/courses/1"
    )


def test_preview_is_one_short_line() -> None:
    assert shorten("а\n\n б\tв") == "а б в"
    assert shorten("а" * 200) == "а" * 200
    assert shorten("а" * 201) == "а" * 199 + "…"
    # Even the longest values fit into one message of Telegram.
    longest = dict.fromkeys(("course", "question", "answer", "path"), "я" * 200)
    text = message_text(Kind.TEACHER_ANSWER, longest, site_url=SITE, now=NOW)
    assert text is not None
    assert len(text) < 4096
