from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select

from app.auth.deps import SESSION_COOKIE, CurrentUser
from app.auth.passwords import verify_password
from app.auth.ratelimit import LoginLimiter
from app.auth.sessions import create_session, revoke_session
from app.core.config import Settings
from app.core.db import Db
from app.core.errors import AppError
from app.users.models import User
from app.users.schemas import UserOut

router = APIRouter(prefix="/api/auth", tags=["Sign-in"])


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A plain string: a malformed address must get the same answer as a wrong password.
    email: Annotated[str, Field(max_length=254)]
    password: Annotated[SecretStr, Field(max_length=128)]


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_limiter(request: Request) -> LoginLimiter:
    return LoginLimiter(request.app.state.redis, request.app.state.settings)


AppSettings = Annotated[Settings, Depends(get_app_settings)]
Limiter = Annotated[LoginLimiter, Depends(get_limiter)]


@router.post("/login")
async def login(
    request: Request,
    response: Response,
    db: Db,
    settings: AppSettings,
    limiter: Limiter,
    data: LoginIn,
) -> UserOut:
    email = data.email.strip().lower()
    ip = request.client.host if request.client else "unknown"
    await limiter.register_attempt(email, ip)

    user = await db.scalar(select(User).where(User.email == email))
    valid = await verify_password(
        user.password_hash if user else None, data.password.get_secret_value()
    )
    if user is None or not valid or not user.is_active:
        # The reason is not specified: otherwise anyone could learn which addresses exist.
        raise AppError(401, "bad_credentials", "Неверная почта или пароль")

    ttl = timedelta(hours=settings.session_ttl_hours)
    token = await create_session(db, user.id, ttl)
    await db.commit()
    await limiter.forget_success(email, ip)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(ttl.total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/api",
    )
    return UserOut.model_validate(user)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: Db, settings: AppSettings) -> None:
    if token := request.cookies.get(SESSION_COOKIE):
        await revoke_session(db, token)
        await db.commit()
    response.delete_cookie(
        SESSION_COOKIE, path="/api", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )


@router.get("/me")
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
