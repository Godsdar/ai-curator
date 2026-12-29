"""Takes notifications whose time has come and sends them to Telegram. Decision D55."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.messaging.outbox import add_event
from app.messaging.topics import SEND_NOTIFICATION
from app.notifications.models import Notification, Status
from app.notifications.texts import message_text
from app.telegram.client import Telegram, TelegramBlocked, TelegramBusy, TelegramRejected
from app.telegram.models import TelegramLink
from app.users.models import User

logger = logging.getLogger(__name__)
Sessions = async_sessionmaker[AsyncSession]
# After all attempts of the queue. Telegram may be unreachable for hours.
PAUSE = timedelta(minutes=30)
GIVE_UP_AFTER = timedelta(days=1)


async def queue_due(sessions: Sessions, *, queued: timedelta) -> int:
    """Runs in the scheduler. Also repeats events that were lost, see decision D29."""
    due = or_(
        and_(Notification.status == Status.SCHEDULED, Notification.scheduled_at <= func.now()),
        and_(
            Notification.status == Status.QUEUED,
            Notification.status_changed_at < func.now() - queued,
        ),
    )
    async with sessions() as db:
        # A locked row is being sent right now.
        found = await db.scalars(
            select(Notification)
            .where(due)
            .order_by(Notification.scheduled_at)
            .with_for_update(skip_locked=True)
        )
        count = 0
        for notification in found:
            _set_status(notification, Status.QUEUED)
            add_event(db, SEND_NOTIFICATION, {"notification_id": str(notification.id)})
            count += 1
        await db.commit()
    return count


async def send_notification(
    sessions: Sessions, telegram: Telegram | None, notification_id: uuid.UUID, *, site_url: str
) -> None:
    """The row stays locked until Telegram has answered, so a second copy of the event waits and
    then finds the message sent. One window is left: if the worker dies, or the answer is lost,
    after Telegram has taken the message and before the commit, the student gets it twice.
    The Bot API has no key against that, and a repeat is better than silence.
    """
    async with sessions() as db:
        notification = await db.scalar(
            select(Notification).where(Notification.id == notification_id).with_for_update()
        )
        if notification is None or notification.status != Status.QUEUED:
            logger.info("nothing to send", extra={"notification_id": notification_id})
            return
        chat_id = await db.scalar(
            select(TelegramLink.chat_id)
            .join(User, User.id == TelegramLink.user_id)
            .where(TelegramLink.user_id == notification.user_id, User.is_active)
        )
        text = message_text(
            notification.kind, notification.payload, site_url=site_url, now=datetime.now(UTC)
        )
        if telegram is None or chat_id is None:
            _set_status(notification, Status.SKIPPED, "not_connected")
        elif text is None:
            _set_status(notification, Status.SKIPPED, "too_late")
        else:
            try:
                await telegram.send(chat_id, text)
            except TelegramBusy as exc:
                # Back to the scheduler: a pause may be longer than all attempts of the queue.
                _set_status(notification, Status.SCHEDULED, exc.code)
                notification.scheduled_at = func.now() + timedelta(seconds=exc.seconds)
            except TelegramBlocked as exc:
                await db.execute(
                    delete(TelegramLink).where(
                        TelegramLink.user_id == notification.user_id,
                        # The person may have connected another chat in the meantime.
                        TelegramLink.chat_id == chat_id,
                    )
                )
                _set_status(notification, Status.SKIPPED, exc.code)
            except TelegramRejected as exc:
                _set_status(notification, Status.FAILED, exc.code)
            else:
                _set_status(notification, Status.SENT)
        await db.commit()


async def put_off(sessions: Sessions, notification_id: uuid.UUID) -> None:
    """All attempts of the queue took five minutes. The student should still hear of the answer
    when Telegram is back, but not days later."""
    async with sessions() as db:
        notification = await db.scalar(
            select(Notification).where(Notification.id == notification_id).with_for_update()
        )
        if notification is not None and notification.status == Status.QUEUED:
            if datetime.now(UTC) - notification.created_at < GIVE_UP_AFTER:
                _set_status(notification, Status.SCHEDULED, "retries_exhausted")
                notification.scheduled_at = func.now() + PAUSE
            else:
                _set_status(notification, Status.FAILED, "retries_exhausted")
            await db.commit()


def _set_status(notification: Notification, status: Status, reason: str | None = None) -> None:
    notification.status, notification.reason = status, reason
    notification.status_changed_at = func.now()
