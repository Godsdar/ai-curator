"""Publishes events from the outbox and finds stuck tasks: python -m app.scheduler."""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta

import aio_pika
from sqlalchemy import delete, func, select

import app.models  # noqa: F401  see the comment there
from app.applications.sending import send_forgotten
from app.chat.service import recover_streaming
from app.core.config import MessagingSettings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging
from app.homework.drafting import recover_stuck_drafts
from app.homework.reminders import remind_of_deadlines
from app.materials.processing import Sessions, recover_stuck
from app.messaging import topics
from app.messaging.broker import RetryPolicy, declare, publish
from app.messaging.models import OutboxEvent
from app.notifications.sending import queue_due
from app.worker import stop_on_signal

logger = logging.getLogger(__name__)
POLL_SECONDS = 1.0
HOUSEKEEPING_SECONDS = 60.0
# Longer than all attempts with their pauses, so a live task is never taken for a dead one.
PROCESSING_TOO_LONG = timedelta(minutes=30)
QUEUED_TOO_LONG = timedelta(minutes=20)
KEEP_PUBLISHED = timedelta(days=7)


async def publish_pending(
    sessions: Sessions, send: Callable[[OutboxEvent], Awaitable[None]], *, limit: int = 100
) -> int:
    """Marks an event after the broker has confirmed it. A crash in between means a repeat."""
    sent = 0
    async with sessions() as db:
        events = await db.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.published_at.is_(None))
            .order_by(OutboxEvent.created_at)
            .limit(limit)
            # A second scheduler started by mistake takes other rows.
            .with_for_update(skip_locked=True)
        )
        try:
            for event in events:
                await send(event)
                event.published_at = func.now()
                sent += 1
        finally:
            # If the broker fails in the middle, the ones already sent stay marked.
            await db.commit()
    return sent


async def housekeeping(sessions: Sessions, *, crm_connected: bool = False) -> None:
    failed, requeued = await recover_stuck(
        sessions, processing=PROCESSING_TOO_LONG, queued=QUEUED_TOO_LONG
    )
    if failed or requeued:
        logger.warning("stuck tasks found", extra={"failed": failed, "requeued": requeued})
    failed, requeued = await recover_stuck_drafts(
        sessions, drafting=PROCESSING_TOO_LONG, waiting=QUEUED_TOO_LONG
    )
    if failed or requeued:
        logger.warning("stuck reviews found", extra={"failed": failed, "requeued": requeued})
    if interrupted := await recover_streaming(sessions):
        logger.warning("answers cut off", extra={"interrupted": interrupted})
    if forgotten := await send_forgotten(
        sessions, waiting=QUEUED_TOO_LONG, crm_connected=crm_connected
    ):
        logger.info("applications are sent again", extra={"applications": forgotten})
    # Before the next line, so that a reminder goes out in the same minute.
    await remind_of_deadlines(sessions)
    await queue_due(sessions, queued=QUEUED_TOO_LONG)
    async with sessions() as db:
        await db.execute(
            delete(OutboxEvent).where(OutboxEvent.published_at < func.now() - KEEP_PUBLISHED)
        )
        await db.commit()


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    stop = stop_on_signal()
    engine = create_engine(str(settings.database_url))
    sessions = create_session_factory(engine)
    url = str(MessagingSettings().rabbitmq_url)
    async with await aio_pika.connect_robust(
        url, client_properties={"connection_name": "scheduler"}
    ) as connection:
        channel = await connection.channel()
        for topic in topics.ALL:
            await declare(channel, topic, RetryPolicy())
        logger.info("publishing events")
        cleaned = float("-inf")
        waiting = False
        while not stop.is_set():
            try:
                await publish_pending(sessions, lambda event: publish(channel, event))
                if time.monotonic() - cleaned > HOUSEKEEPING_SECONDS:
                    await housekeeping(sessions, crm_connected=settings.crm_connected)
                    cleaned = time.monotonic()
                if waiting:
                    logger.info("events are published again")
                waiting = False
            except Exception as exc:
                # The database or the broker is down. Events stay in the table until it is back.
                # One line for the whole outage, not one a second.
                if not waiting:
                    logger.error("events are waiting", extra={"reason": type(exc).__name__})
                waiting = True
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), POLL_SECONDS)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
