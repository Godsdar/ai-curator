"""notify() is the only thing that the rest of the code needs from here."""

import uuid
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.notifications.models import Kind, Notification
from app.notifications.texts import FIELDS, shorten


async def notify(
    db: AsyncSession,
    user_id: uuid.UUID,
    kind: Kind,
    *,
    dedupe_key: str,
    payload: dict[str, str],
    at: datetime | None = None,
) -> None:
    """Saved by the caller's commit. The same dedupe_key a second time does nothing."""
    if payload.keys() != FIELDS[kind]:
        # Here the mistake is visible to its author. In the worker it would only be a line in a log.
        raise ValueError(f"{kind} needs exactly {sorted(FIELDS[kind])}")
    await db.execute(
        insert(Notification)
        .values(
            user_id=user_id,
            kind=kind,
            dedupe_key=dedupe_key,
            # A preview is enough for a message, so no more is copied into the queue of messages.
            payload={name: shorten(value) for name, value in payload.items()},
            scheduled_at=at or func.now(),
        )
        .on_conflict_do_nothing(index_elements=[Notification.dedupe_key])
    )
