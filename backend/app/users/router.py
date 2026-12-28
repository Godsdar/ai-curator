import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.auth.deps import AdminUser
from app.core.db import Db
from app.users import service
from app.users.models import Role
from app.users.schemas import UserCreate, UserOut, UserPage, UserUpdate

router = APIRouter(prefix="/api/admin/users", tags=["Users"])


@router.get("")
async def list_users(
    _: AdminUser,
    db: Db,
    role: Role | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> UserPage:
    users, total = await service.list_users(db, role=role, limit=limit, offset=offset)
    return UserPage(items=[UserOut.model_validate(u) for u in users], total=total)


@router.post("", status_code=201)
async def create_user(_: AdminUser, db: Db, data: UserCreate) -> UserOut:
    user = await service.create_user(db, data)
    await db.commit()
    return UserOut.model_validate(user)


@router.patch("/{user_id}")
async def update_user(admin: AdminUser, db: Db, user_id: uuid.UUID, data: UserUpdate) -> UserOut:
    user = await service.update_user(db, actor_id=admin.id, user_id=user_id, data=data)
    await db.commit()
    return UserOut.model_validate(user)
