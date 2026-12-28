"""Creating, finding and revoking sessions."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import Session
from app.users.models import User


def _hash(token: str) -> bytes:
    # SHA-256 is enough: the token is random (256 bits), so guessing it from the hash is hopeless.
    return hashlib.sha256(token.encode()).digest()


async def create_session(db: AsyncSession, user_id: uuid.UUID, ttl: timedelta) -> str:
    token = secrets.token_urlsafe(32)
    db.add(Session(user_id=user_id, token_hash=_hash(token), expires_at=datetime.now(UTC) + ttl))
    await db.flush()
    return token


async def find_user_by_token(db: AsyncSession, token: str) -> User | None:
    user: User | None = await db.scalar(
        select(User)
        .join(Session, Session.user_id == User.id)
        .where(
            Session.token_hash == _hash(token),
            Session.revoked_at.is_(None),
            Session.expires_at > func.now(),
            User.is_active,
        )
    )
    return user


async def revoke_session(db: AsyncSession, token: str) -> None:
    await db.execute(
        update(Session)
        .where(Session.token_hash == _hash(token), Session.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )


async def revoke_all_sessions(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(
        update(Session)
        .where(Session.user_id == user_id, Session.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )
