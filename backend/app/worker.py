"""Handles tasks from the queues: python -m app.worker."""

import asyncio
import logging
import signal
import uuid

import aio_pika
from aio_pika.abc import AbstractRobustConnection

import app.models  # noqa: F401  see the comment there
from app.applications.sending import mark_failed as application_failed
from app.applications.sending import send_application
from app.core.config import IntegrationSettings, MessagingSettings, Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging
from app.core.metrics import serve_metrics
from app.core.process import hide_from_children
from app.crm.base import Crm
from app.crm.bitrix import Bitrix
from app.homework import drafting
from app.llm.models import Models
from app.materials.processing import Sessions, mark_failed, mark_waiting, process_material
from app.materials.storage import FileStorage
from app.messaging.broker import Consumer, Payload, RetryPolicy, declare
from app.messaging.topics import (
    CREATE_DEAL,
    PROCESS_MATERIAL,
    REVIEW_HOMEWORK,
    SEND_NOTIFICATION,
)
from app.notifications.sending import mark_failed as notification_failed
from app.notifications.sending import send_notification
from app.telegram.client import Telegram

logger = logging.getLogger(__name__)


def consumers(
    sessions: Sessions,
    settings: Settings,
    models: Models,
    policy: RetryPolicy,
    *,
    crm: Crm | None = None,
    telegram: Telegram | None = None,
) -> dict[str, Consumer]:
    """A handler for every topic. The CRM and Telegram may be missing: the school decides."""
    return {
        PROCESS_MATERIAL: material_consumer(sessions, settings, models, policy),
        REVIEW_HOMEWORK: homework_consumer(sessions, models, policy),
        CREATE_DEAL: application_consumer(sessions, crm, policy),
        SEND_NOTIFICATION: notification_consumer(sessions, telegram, settings, policy),
    }


def material_consumer(
    sessions: Sessions, settings: Settings, models: Models, policy: RetryPolicy
) -> Consumer:
    storage = FileStorage(settings.storage_dir)

    async def handle(payload: Payload) -> None:
        await process_material(
            sessions,
            storage,
            models.embedder,
            _id(payload),
            seconds=settings.material_timeout_seconds,
        )

    async def before_retry(payload: Payload) -> None:
        await mark_waiting(sessions, _id(payload))

    async def give_up(payload: Payload) -> None:
        await mark_failed(sessions, _id(payload), "retries_exhausted")

    return Consumer(handle, before_retry=before_retry, give_up=give_up, attempts=policy.attempts)


def application_consumer(sessions: Sessions, crm: Crm | None, policy: RetryPolicy) -> Consumer:
    async def handle(payload: Payload) -> None:
        await send_application(sessions, crm, _id(payload, "application_id"))

    async def give_up(payload: Payload) -> None:
        await application_failed(sessions, _id(payload, "application_id"))

    return Consumer(handle, before_retry=nothing, give_up=give_up, attempts=policy.attempts)


def notification_consumer(
    sessions: Sessions, telegram: Telegram | None, settings: Settings, policy: RetryPolicy
) -> Consumer:
    async def handle(payload: Payload) -> None:
        notification_id = _id(payload, "notification_id")
        await send_notification(sessions, telegram, notification_id, site_url=settings.site_url)

    async def give_up(payload: Payload) -> None:
        await notification_failed(sessions, _id(payload, "notification_id"))

    return Consumer(handle, before_retry=nothing, give_up=give_up, attempts=policy.attempts)


async def nothing(_: Payload) -> None:
    """These two keep the right status between attempts by themselves."""


def _id(payload: Payload, name: str = "material_id") -> uuid.UUID:
    return uuid.UUID(payload[name])


def homework_consumer(sessions: Sessions, models: Models, policy: RetryPolicy) -> Consumer:
    async def handle(payload: Payload) -> None:
        await drafting.draft_review(sessions, models, _id(payload, "submission_id"))

    async def before_retry(payload: Payload) -> None:
        await drafting.mark_waiting(sessions, _id(payload, "submission_id"))

    async def give_up(payload: Payload) -> None:
        await drafting.mark_failed(sessions, _id(payload, "submission_id"), "retries_exhausted")

    return Consumer(handle, before_retry=before_retry, give_up=give_up, attempts=policy.attempts)


async def run(
    connection: AbstractRobustConnection,
    handlers: dict[str, Consumer],
    policy: RetryPolicy,
    stop: asyncio.Event,
) -> None:
    subscriptions = []
    for topic, consumer in handlers.items():
        # A channel for each topic: an hour of reading files must not hold up everything else.
        channel = await connection.channel()
        # One task at a time. For more, start more workers.
        await channel.set_qos(prefetch_count=1)
        queue = await declare(channel, topic, policy)
        subscriptions.append((queue, await queue.consume(consumer)))
    logger.info("waiting for tasks", extra={"topics": list(handlers)})
    await stop.wait()
    # Take nothing new and finish the current tasks, otherwise their attempts would be wasted.
    for queue, tag in subscriptions:
        await queue.cancel(tag)
    await asyncio.gather(*(consumer.finish() for consumer in handlers.values()))
    logger.info("stopped")


async def main() -> None:
    hide_from_children()
    settings = get_settings()
    configure_logging(settings.log_level)
    serve_metrics(settings.metrics_port)
    stop = stop_on_signal()
    engine = create_engine(str(settings.database_url))
    sessions, policy = create_session_factory(engine), RetryPolicy()
    models = Models(settings, sessions)
    outside = IntegrationSettings()
    webhook, token = outside.bitrix_webhook_url, outside.telegram_bot_token
    crm = Bitrix(webhook.get_secret_value()) if webhook else None
    telegram = (
        Telegram(token.get_secret_value(), api_url=str(outside.telegram_api_url)) if token else None
    )
    # Reconnects by itself. If the broker is down at startup, Compose restarts the process.
    url = str(MessagingSettings().rabbitmq_url)
    async with await aio_pika.connect_robust(
        url, client_properties={"connection_name": "worker"}
    ) as c:
        handlers = consumers(sessions, settings, models, policy, crm=crm, telegram=telegram)
        await run(c, handlers, policy, stop)
    await models.close()
    if crm:
        await crm.close()
    if telegram:
        await telegram.close()
    await engine.dispose()


def stop_on_signal() -> asyncio.Event:
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    return stop


if __name__ == "__main__":
    asyncio.run(main())
