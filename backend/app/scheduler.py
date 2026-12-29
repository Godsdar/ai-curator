"""Publishes events from the outbox and finds stuck tasks: python -m app.scheduler."""

import asyncio
import contextlib
import logging
import ssl
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from urllib.parse import urlsplit

import aio_pika
from prometheus_client import Gauge
from sqlalchemy import delete, func, select

import app.models  # noqa: F401  see the comment there
from app.applications.sending import send_forgotten
from app.chat.models import Handoff, HandoffStatus
from app.chat.service import recover_streaming
from app.core.config import MessagingSettings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging
from app.core.metrics import serve_metrics
from app.homework.drafting import recover_stuck_drafts
from app.homework.reminders import remind_of_deadlines
from app.llm.models import spent_today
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
MEASURE_SECONDS = 15.0

# Numbers about the whole school. They are here because there is exactly one scheduler.
LAST_ROUND = Gauge(
    "curator_scheduler_last_round_timestamp_seconds",
    "When the scheduler last did all its work without an error",
)
OUTBOX_EVENTS = Gauge("curator_outbox_events", "Events waiting to be published")
OUTBOX_AGE = Gauge("curator_outbox_oldest_seconds", "Age of the oldest event waiting")
HANDOFFS_OPEN = Gauge("curator_handoffs_open", "Questions waiting for a teacher")
COST_TODAY = Gauge("curator_llm_cost_today_usd", "Spent on the external model since midnight UTC")
COST_LIMIT = Gauge("curator_llm_cost_limit_usd", "After this sum the external model is off")
CERTIFICATE_ENDS = Gauge(
    "curator_certificate_ends_timestamp_seconds",
    "When the certificate of the site expires. Zero: a browser would not accept it even now",
    ["host"],
)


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
    """A step that fails does not hold up the others: reminders do not wait for files."""
    steps = (
        _repeat_files(sessions),
        _repeat_drafts(sessions),
        _close_answers(sessions),
        _repeat_applications(sessions, crm_connected=crm_connected),
        # Before the next one, so that a reminder goes out in the same minute.
        remind_of_deadlines(sessions),
        queue_due(sessions, queued=QUEUED_TOO_LONG),
        _forget_published(sessions),
    )
    errors = []
    for step in steps:
        try:
            await step
        except Exception as exc:
            errors.append(exc)
    if errors:
        raise errors[0]


async def _repeat_files(sessions: Sessions) -> None:
    failed, requeued = await recover_stuck(
        sessions, processing=PROCESSING_TOO_LONG, queued=QUEUED_TOO_LONG
    )
    if failed or requeued:
        logger.warning("stuck tasks found", extra={"failed": failed, "requeued": requeued})


async def _repeat_drafts(sessions: Sessions) -> None:
    failed, requeued = await recover_stuck_drafts(
        sessions, drafting=PROCESSING_TOO_LONG, waiting=QUEUED_TOO_LONG
    )
    if failed or requeued:
        logger.warning("stuck reviews found", extra={"failed": failed, "requeued": requeued})


async def _close_answers(sessions: Sessions) -> None:
    if interrupted := await recover_streaming(sessions):
        logger.warning("answers cut off", extra={"interrupted": interrupted})


async def _repeat_applications(sessions: Sessions, *, crm_connected: bool) -> None:
    if forgotten := await send_forgotten(
        sessions, waiting=QUEUED_TOO_LONG, crm_connected=crm_connected
    ):
        logger.info("applications are sent again", extra={"applications": forgotten})


async def _forget_published(sessions: Sessions) -> None:
    async with sessions() as db:
        await db.execute(
            delete(OutboxEvent).where(OutboxEvent.published_at < func.now() - KEEP_PUBLISHED)
        )
        await db.commit()


async def measure(sessions: Sessions) -> None:
    waiting = select(
        func.count(), func.extract("epoch", func.now() - func.min(OutboxEvent.created_at))
    ).where(OutboxEvent.published_at.is_(None))
    handoffs = select(func.count(Handoff.id)).where(Handoff.status == HandoffStatus.OPEN)
    async with sessions() as db:
        events, age = (await db.execute(waiting)).one()
        OUTBOX_EVENTS.set(events)
        OUTBOX_AGE.set(age or 0)
        HANDOFFS_OPEN.set(await db.scalar(handoffs) or 0)
        COST_TODAY.set(float(await spent_today(db)))


async def measure_certificate(host: str, port: int = 443) -> None:
    """Nobody else would notice a failed renewal: Let's Encrypt stopped sending warnings."""
    ends = 0.0
    try:
        async with asyncio.timeout(10):
            _, writer = await asyncio.open_connection(host, port, ssl=True)
        ends = ssl.cert_time_to_seconds(writer.get_extra_info("peercert")["notAfter"])
        writer.close()
    except OSError as exc:
        logger.warning("the site has no valid certificate", extra={"reason": type(exc).__name__})
    CERTIFICATE_ENDS.labels(host).set(ends)


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    serve_metrics(settings.metrics_port)
    COST_LIMIT.set(settings.daily_cost_limit_usd)
    sites = map(urlsplit, settings.allowed_origins)
    hosts = [site.hostname for site in sites if site.scheme == "https" and site.hostname]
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
        cleaned = measured = float("-inf")
        waiting = False
        while not stop.is_set():
            try:
                # Before publishing: when the broker is down, the number of events still grows.
                if time.monotonic() - measured > MEASURE_SECONDS:
                    await measure(sessions)
                    measured = time.monotonic()
                await publish_pending(sessions, lambda event: publish(channel, event))
                if time.monotonic() - cleaned > HOUSEKEEPING_SECONDS:
                    await housekeeping(sessions, crm_connected=settings.crm_connected)
                    for host in hosts:
                        await measure_certificate(host)
                    cleaned = time.monotonic()
                LAST_ROUND.set_to_current_time()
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
