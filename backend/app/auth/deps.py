"""Who is making the request and what they are allowed to do."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request

from app.auth.sessions import find_user_by_token
from app.core.db import Db
from app.core.errors import forbidden, not_authenticated
from app.users.models import Role, User

SESSION_COOKIE = "session"


async def get_current_user(request: Request, db: Db) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    user = await find_user_by_token(db, token) if token else None
    if user is None:
        raise not_authenticated()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(*roles: Role) -> Callable[[User], Awaitable[User]]:
    async def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise forbidden()
        return user

    return check


AdminUser = Annotated[User, Depends(require_role(Role.ADMIN))]
StaffUser = Annotated[User, Depends(require_role(Role.TEACHER, Role.ADMIN))]
StudentUser = Annotated[User, Depends(require_role(Role.STUDENT))]
