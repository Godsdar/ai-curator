from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.auth.deps import StudentUser
from app.core.db import Db
from app.core.errors import not_found
from app.telegram import links

router = APIRouter(prefix="/api/me/telegram", tags=["Telegram"])


class TelegramState(BaseModel):
    # False when the school has no bot. The page then shows nothing about Telegram.
    available: bool
    connected: bool


class TelegramAddress(BaseModel):
    url: str
    expires_in: int


@router.get("")
async def get_state(user: StudentUser, db: Db, request: Request) -> TelegramState:
    return TelegramState(
        available=_bot(request) is not None, connected=await links.is_connected(db, user)
    )


@router.post("/link")
async def create_link(user: StudentUser, db: Db, request: Request) -> TelegramAddress:
    bot = _bot(request)
    if bot is None:
        raise not_found()
    token = await links.create_token(db, user)
    return TelegramAddress(
        url=f"https://t.me/{bot}?start={token}",
        expires_in=int(links.TOKEN_TTL.total_seconds()),
    )


@router.delete("", status_code=204)
async def disconnect(user: StudentUser, db: Db) -> None:
    await links.disconnect_user(db, user.id)
    await db.commit()


def _bot(request: Request) -> str | None:
    name: str | None = request.app.state.settings.telegram_bot_name
    return name
