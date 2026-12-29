"""Runs the imitations of outside systems and the queue for the tests about them."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import aio_pika
import uvicorn
from fastapi import FastAPI

from app import worker
from app.materials.processing import Sessions
from app.messaging.broker import Consumer, RetryPolicy, declare, publish
from app.scheduler import publish_pending

FAST = RetryPolicy(attempts=3, min_delay_ms=50, max_delay_ms=100)


@asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[str]:
    """A real server on a free port: only there timeouts and broken connections are real."""
    config = uvicorn.Config(
        app, port=0, log_config=None, lifespan="off", timeout_graceful_shutdown=1
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task


@asynccontextmanager
async def queue_of(
    url: str, sessions: Sessions, topic: str, consumer: Consumer
) -> AsyncIterator[Callable[[], Awaitable[int]]]:
    """The way of one topic from the outbox to its handler. Gives the number of dead messages."""
    stop = asyncio.Event()
    async with await aio_pika.connect_robust(url) as connection:
        channel = await connection.channel()
        await declare(channel, topic, FAST)
        task = asyncio.create_task(worker.run(connection, {topic: consumer}, FAST, stop))
        await publish_pending(sessions, lambda event: publish(channel, event))

        async def dead() -> int:
            # A new channel every time: the old one remembers its first answer.
            async with await connection.channel() as fresh:
                queue = await fresh.get_queue(f"{topic}.dead")
                return queue.declaration_result.message_count or 0

        yield dead
        stop.set()
        await asyncio.wait_for(task, 10)
        for name in (topic, f"{topic}.dead"):
            await channel.queue_delete(name)


async def until(condition: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(10):
        while not await condition():
            await asyncio.sleep(0.02)
