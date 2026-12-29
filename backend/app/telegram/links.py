"""Connecting a Telegram chat to an account. Decision D54."""

import hashlib
import secrets
import uuid
from datetime import timedelta
from enum import Enum, auto

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.telegram.models import TelegramLink, TelegramLinkToken
from app.users.models import User

TOKEN_TTL = timedelta(minutes=15)


class Outcome(Enum):
    CONNECTED = auto()
    # Expired, used or never existed. The person is not told which one.
    BAD_TOKEN = auto()
    # This chat belongs to another account.
    TAKEN = auto()


def _hash(token: str) -> bytes:
    # The same reasoning as for sessions: the token is random, so a fast hash is enough.
    return hashlib.sha256(token.encode()).digest()


async def create_token(db: AsyncSession, user: User) -> str:
    """Only the latest address works, so forgotten ones do not pile up."""
    await _forget_tokens(db, user.id)
    # 43 characters of base64url. Telegram accepts up to 64 of exactly this alphabet.
    token = secrets.token_urlsafe(32)
    db.add(
        TelegramLinkToken(
            token_hash=_hash(token), user_id=user.id, expires_at=func.now() + TOKEN_TTL
        )
    )
    await db.commit()
    return token


async def connect(db: AsyncSession, token: str, chat_id: int) -> Outcome:
    """Safe to repeat: after a crash Telegram delivers the same message again."""
    found = await db.scalar(
        select(TelegramLinkToken)
        .where(
            TelegramLinkToken.token_hash == _hash(token), TelegramLinkToken.expires_at > func.now()
        )
        .with_for_update()
    )
    if found is None:
        return Outcome.BAD_TOKEN
    owner = await db.scalar(select(TelegramLink.user_id).where(TelegramLink.chat_id == chat_id))
    if owner == found.user_id:
        found.used_at = found.used_at or func.now()
        await db.commit()
        return Outcome.CONNECTED
    if found.used_at is not None:
        return Outcome.BAD_TOKEN
    if owner is not None:
        # The token stays valid: after /stop the same address works.
        return Outcome.TAKEN
    found.used_at = func.now()
    await db.execute(
        insert(TelegramLink)
        .values(user_id=found.user_id, chat_id=chat_id)
        # The person asked for a new address from their own account, so the new chat wins.
        .on_conflict_do_update(
            index_elements=[TelegramLink.user_id],
            set_={"chat_id": chat_id, "linked_at": func.now()},
        )
    )
    await db.commit()
    return Outcome.CONNECTED


async def disconnect_chat(db: AsyncSession, chat_id: int) -> bool:
    removed = await db.scalar(
        delete(TelegramLink).where(TelegramLink.chat_id == chat_id).returning(TelegramLink.user_id)
    )
    await db.commit()
    return removed is not None


async def disconnect_user(db: AsyncSession, user_id: uuid.UUID) -> None:
    """The caller commits."""
    await db.execute(delete(TelegramLink).where(TelegramLink.user_id == user_id))
    # An address opened in another window must not connect the account again.
    await _forget_tokens(db, user_id)


async def is_connected(db: AsyncSession, user: User) -> bool:
    return await db.get(TelegramLink, user.id) is not None


async def _forget_tokens(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(delete(TelegramLinkToken).where(TelegramLinkToken.user_id == user_id))
