"""Events waiting to be published."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import request_id_var
from app.messaging.models import OutboxEvent


def add_event(db: AsyncSession, topic: str, payload: dict[str, Any]) -> None:
    """Saved by the caller's commit: either both the data and the event appear, or neither."""
    db.add(OutboxEvent(topic=topic, payload=payload, request_id=request_id_var.get()))
