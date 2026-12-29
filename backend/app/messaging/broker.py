"""RabbitMQ: queues, publishing and handling with retries. Decision D3."""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aio_pika import DeliveryMode, Message
from aio_pika.abc import AbstractChannel, AbstractIncomingMessage, AbstractQueue
from aio_pika.exceptions import AMQPError
from prometheus_client import Histogram

from app.core.logging import request_id_var
from app.messaging.models import OutboxEvent

logger = logging.getLogger(__name__)
DEAD_KEPT_FOR_MS = 14 * 24 * 60 * 60 * 1000

# The results: done, retry, gave_up, not_json. The attempt never exceeds the limit of the queue.
TASK_SECONDS = Histogram(
    "curator_task_seconds",
    "Time of one attempt to handle a task from a queue",
    ["topic", "result", "attempt"],
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300),
)

Payload = dict[str, Any]


@dataclass(frozen=True)
class RetryPolicy:
    """The pause grows evenly: 30 seconds, a minute, a minute and a half, two minutes."""

    attempts: int = 5
    min_delay_ms: int = 30_000
    max_delay_ms: int = 300_000


async def declare(channel: AbstractChannel, topic: str, policy: RetryPolicy) -> AbstractQueue:
    dead = f"{topic}.dead"
    await channel.declare_queue(
        dead,
        durable=True,
        arguments={"x-queue-type": "quorum", "x-message-ttl": DEAD_KEPT_FOR_MS},
    )
    return await channel.declare_queue(
        topic,
        durable=True,
        arguments={
            "x-queue-type": "quorum",
            # The limit counts repeats, so the first delivery comes on top of it.
            "x-delivery-limit": policy.attempts - 1,
            "x-delayed-retry-type": "failed",
            "x-delayed-retry-min": policy.min_delay_ms,
            "x-delayed-retry-max": policy.max_delay_ms,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": dead,
            # The message leaves this queue only after the other one has confirmed it.
            "x-dead-letter-strategy": "at-least-once",
            "x-overflow": "reject-publish",
        },
    )


async def publish(channel: AbstractChannel, event: OutboxEvent) -> None:
    """Returns only after the broker has confirmed that the message is stored in a queue."""
    await channel.default_exchange.publish(
        Message(
            json.dumps(event.payload).encode(),
            content_type="application/json",
            delivery_mode=DeliveryMode.PERSISTENT,
            message_id=str(event.id),
            headers={"request_id": event.request_id} if event.request_id else {},
        ),
        routing_key=event.topic,
        timeout=5,
    )


class Consumer:
    def __init__(
        self,
        handle: Callable[[Payload], Awaitable[None]],
        *,
        before_retry: Callable[[Payload], Awaitable[None]],
        give_up: Callable[[Payload], Awaitable[None]],
        attempts: int,
    ) -> None:
        self._handle = handle
        self._before_retry = before_retry
        self._give_up = give_up
        self._attempts = attempts
        self._busy = asyncio.Lock()

    async def finish(self) -> None:
        """Waits for the message in progress."""
        async with self._busy:
            pass

    async def __call__(self, message: AbstractIncomingMessage) -> None:
        async with self._busy:
            request_id = message.headers.get("request_id")
            # Without a request (demo data, recovery) the message id links the attempts.
            request_id_var.set(str(request_id or message.message_id or uuid.uuid4().hex))
            try:
                await self._process(message)
            except AMQPError as exc:
                # The connection broke before the answer. The broker will deliver the message
                # again, which is why handlers must be safe to repeat.
                logger.warning("no answer to the broker", extra={"reason": type(exc).__name__})

    async def _process(self, message: AbstractIncomingMessage) -> None:
        attempt = int(str(message.headers.get("x-delivery-count") or 0)) + 1
        extra = {"queue": message.routing_key, "message_id": message.message_id, "attempt": attempt}
        started = time.perf_counter()

        def count(result: str) -> None:
            seconds = time.perf_counter() - started
            TASK_SECONDS.labels(message.routing_key, result, attempt).observe(seconds)

        try:
            payload: Payload = json.loads(message.body)
        except ValueError:
            count("not_json")
            logger.error("not JSON, sent to the dead-letter queue", extra=extra)
            await message.reject(requeue=False)
            return

        try:
            await self._handle(payload)
        except Exception:
            is_last = attempt >= self._attempts
            count("gave_up" if is_last else "retry")
            logger.exception("the attempt has failed", extra=extra)
            await self._note(self._give_up if is_last else self._before_retry, payload)
            # reject, not nack: only reject counts towards the limit. With nack a broken
            # message would come back thousands of times a second.
            await message.reject(requeue=True)
            return
        count("done")
        await message.ack()

    @staticmethod
    async def _note(callback: Callable[[Payload], Awaitable[None]], payload: Payload) -> None:
        """Updates the status. If that fails too, the database is probably down: the scheduler
        will find the task later."""
        try:
            await callback(payload)
        except Exception as exc:
            logger.warning("the status was not updated", extra={"reason": type(exc).__name__})
