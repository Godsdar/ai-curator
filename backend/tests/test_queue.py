"""Uploading, publishing and processing through a real broker."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import aio_pika
import httpx
import pytest
from aio_pika.abc import AbstractRobustConnection
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import worker
from app.core.config import Settings
from app.materials import processing
from app.materials.models import Chunk
from app.materials.processing import process_material
from app.messaging.broker import Consumer, RetryPolicy, declare, publish
from app.messaging.models import OutboxEvent
from app.messaging.topics import ALL, PROCESS_MATERIAL
from app.scheduler import publish_pending
from tests.conftest import Login, MakeUser, metric
from tests.school import make_class, upload

FAST = RetryPolicy(attempts=3, min_delay_ms=100, max_delay_ms=200)
TEXT = "# Индексы\n\nИндекс ускоряет поиск строк.\n".encode()


class Stand:
    """What Compose starts, but inside the test."""

    def __init__(self, url: str, app: FastAPI, settings: Settings, teacher: httpx.AsyncClient):
        self.url, self.app, self.settings, self.teacher = url, app, settings, teacher
        self.sessions = app.state.session_factory
        self.material: dict[str, Any] = {}
        self.policy = FAST

    def handlers(self) -> dict[str, Consumer]:
        models = self.app.state.models
        return worker.consumers(self.sessions, self.settings, models, self.policy)

    async def connect(self) -> AbstractRobustConnection:
        return await aio_pika.connect_robust(self.url)

    async def publish_all(self) -> int:
        async with await self.connect() as connection:
            channel = await connection.channel()
            for topic in ALL:
                await declare(channel, topic, self.policy)
            return await publish_pending(self.sessions, lambda event: publish(channel, event))

    @asynccontextmanager
    async def worker(self) -> AsyncIterator[asyncio.Event]:
        stop = asyncio.Event()
        async with await self.connect() as connection:
            run = worker.run(connection, self.handlers(), self.policy, stop)
            task = asyncio.create_task(run)
            yield stop
            stop.set()
            await asyncio.wait_for(task, 10)

    async def status(self) -> tuple[str, str | None]:
        reply = (await self.teacher.get(f"/api/materials/{self.material['id']}")).json()
        return reply["status"], reply["error_code"]

    async def wait_for(self, expected: tuple[str, str | None]) -> None:
        async with asyncio.timeout(10):
            while await self.status() != expected:
                await asyncio.sleep(0.05)

    async def in_queue(self, name: str) -> int:
        async with await self.connect() as connection:
            queue = await (await connection.channel()).get_queue(name)
            return queue.declaration_result.message_count or 0

    async def wait_for_dead(self) -> None:
        async with asyncio.timeout(10):
            while await self.in_queue(f"{PROCESS_MATERIAL}.dead") != 1:
                await asyncio.sleep(0.05)
        assert await self.in_queue(PROCESS_MATERIAL) == 0


@pytest.fixture
async def stand(
    rabbitmq_url: str,
    app: FastAPI,
    settings: Settings,
    login: Login,
    make_user: MakeUser,
    db: AsyncSession,
) -> AsyncIterator[Stand]:
    mine = await make_class(db, make_user, "a")
    stand = Stand(rabbitmq_url, app, settings, await login(mine.teacher))
    reply = await upload(stand.teacher, mine.lesson, "a.md", TEXT)
    assert reply.status_code == 202
    stand.material = reply.json()
    yield stand
    async with await stand.connect() as connection:
        channel = await connection.channel()
        # The worker declares the queues of all topics, with the pauses of this test.
        for topic in ALL:
            await channel.queue_delete(topic)
            await channel.queue_delete(f"{topic}.dead")


def tasks(result: str, attempt: int) -> float:
    labels = {"topic": PROCESS_MATERIAL, "result": result, "attempt": str(attempt)}
    return metric("task_seconds_count", **labels)


def failing(times: int) -> tuple[Callable[..., Any], list[float]]:
    """Processing with temporary errors, as if the disk or the database went away."""
    calls: list[float] = []

    async def process(*args: Any, **options: Any) -> None:
        calls.append(time.monotonic())
        if len(calls) <= times:
            raise OSError("the disk is not available")
        await process_material(*args, **options)

    return process, calls


async def test_file_goes_through_the_queue(stand: Stand, db: AsyncSession) -> None:
    async with stand.worker():
        assert await stand.publish_all() == 1
        await stand.wait_for(("ready", None))
    assert await stand.publish_all() == 0
    assert await stand.in_queue(PROCESS_MATERIAL) == 0


async def test_temporary_error_is_retried(stand: Stand, monkeypatch: pytest.MonkeyPatch) -> None:
    process, calls = failing(times=2)
    monkeypatch.setattr(worker, "process_material", process)
    results = [("retry", 1), ("retry", 2), ("done", 3)]
    before = [tasks(*result) for result in results]
    async with stand.worker():
        await stand.publish_all()
        await stand.wait_for(("ready", None))
    assert len(calls) == 3
    # The pause grows. A little less is allowed for the way of the message.
    assert calls[1] - calls[0] > 0.09
    assert calls[2] - calls[1] > 0.18
    assert [tasks(*result) for result in results] == [count + 1 for count in before]


async def test_file_waiting_for_a_retry_is_shown_as_queued(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    async def broken(*_: Any) -> None:
        calls.append(1)
        raise OSError("the disk is not available")

    # A long pause, so that the status between two attempts can be seen.
    stand.policy = RetryPolicy(attempts=3, min_delay_ms=60_000, max_delay_ms=60_000)
    monkeypatch.setattr(processing, "extract_in_subprocess", broken)
    async with stand.worker():
        await stand.publish_all()
        async with asyncio.timeout(10):
            while not calls:
                await asyncio.sleep(0.02)
        await stand.wait_for(("queued", None))


async def test_exhausted_retries_end_in_the_dead_letter_queue(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    process, calls = failing(times=100)
    monkeypatch.setattr(worker, "process_material", process)
    before = tasks("gave_up", FAST.attempts)
    async with stand.worker():
        await stand.publish_all()
        await stand.wait_for(("failed", "retries_exhausted"))
        await stand.wait_for_dead()
    assert len(calls) == FAST.attempts
    assert tasks("gave_up", FAST.attempts) == before + 1

    # The teacher presses "retry" after the problem is gone.
    monkeypatch.undo()
    await stand.teacher.post(f"/api/materials/{stand.material['id']}/retry")
    async with stand.worker():
        await stand.publish_all()
        await stand.wait_for(("ready", None))


async def test_message_that_is_not_json_goes_aside_at_once(stand: Stand) -> None:
    before = tasks("not_json", 1)
    async with stand.worker(), await stand.connect() as connection:
        channel = await connection.channel()
        await declare(channel, PROCESS_MATERIAL, FAST)
        message = aio_pika.Message(b"\xff not json")
        await channel.default_exchange.publish(message, routing_key=PROCESS_MATERIAL)
        await stand.wait_for_dead()
        dead = await (await channel.get_queue(f"{PROCESS_MATERIAL}.dead")).get(no_ack=True)
        assert dead.headers["x-first-death-reason"] == "rejected"  # not "delivery_limit"
    assert tasks("not_json", 1) == before + 1


async def test_event_waits_while_the_broker_is_down(stand: Stand, db: AsyncSession) -> None:
    async def broken(_: OutboxEvent) -> None:
        raise ConnectionError

    with pytest.raises(ConnectionError):
        await publish_pending(stand.sessions, broken)
    waiting = select(func.count()).where(OutboxEvent.published_at.is_(None))
    assert await db.scalar(waiting) == 1
    assert await stand.publish_all() == 1
    assert await db.scalar(waiting) == 0


async def test_crash_between_publishing_and_marking_gives_one_result(
    stand: Stand, db: AsyncSession
) -> None:
    async with await stand.connect() as connection:
        channel = await connection.channel()
        await declare(channel, PROCESS_MATERIAL, FAST)
        async with stand.sessions() as session:
            event = await session.scalar(select(OutboxEvent))
            assert event is not None
            await publish(channel, event)
            # The scheduler dies here: the message is in the queue, the row is not marked.
    assert await stand.publish_all() == 1
    assert await stand.in_queue(PROCESS_MATERIAL) == 2
    async with stand.worker():
        await stand.wait_for(("ready", None))
        async with asyncio.timeout(10):
            while await stand.in_queue(PROCESS_MATERIAL):
                await asyncio.sleep(0.05)
    assert await db.scalar(select(func.count()).select_from(Chunk)) == 1


async def test_worker_that_dies_does_not_lose_the_task(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()

    async def hang(*_: Any, **__: Any) -> None:
        started.set()
        await asyncio.sleep(60)

    await stand.publish_all()
    with monkeypatch.context() as patch:
        patch.setattr(worker, "process_material", hang)
        connection = await stand.connect()
        run = worker.run(connection, stand.handlers(), FAST, asyncio.Event())
        task = asyncio.create_task(run)
        await asyncio.wait_for(started.wait(), 10)
        task.cancel()
        await connection.close()
    async with stand.worker():
        await stand.wait_for(("ready", None))


async def test_stopping_worker_finishes_the_current_file(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()

    async def slow(*args: Any, **options: Any) -> None:
        started.set()
        await asyncio.sleep(0.5)
        await process_material(*args, **options)

    monkeypatch.setattr(worker, "process_material", slow)
    await stand.publish_all()
    async with stand.worker() as stop:
        await asyncio.wait_for(started.wait(), 10)
        stop.set()
    assert await stand.status() == ("ready", None)
    assert await stand.in_queue(PROCESS_MATERIAL) == 0


async def test_request_id_follows_the_task(stand: Stand, db: AsyncSession) -> None:
    await stand.publish_all()
    async with await stand.connect() as connection:
        queue = await (await connection.channel()).get_queue(PROCESS_MATERIAL)
        message = await queue.get()
        assert message.headers["request_id"] == await db.scalar(select(OutboxEvent.request_id))
        assert json.loads(message.body) == {"material_id": stand.material["id"]}
        await message.ack()
