"""Управление пользователями."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password
from app.auth.sessions import revoke_all_sessions
from app.core.errors import AppError, not_found
from app.users.models import Role, User
from app.users.schemas import UserCreate, UserUpdate


async def list_users(
    db: AsyncSession, *, role: Role | None, limit: int, offset: int
) -> tuple[list[User], int]:
    query = select(User)
    if role is not None:
        query = query.where(User.role == role)
    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    page = query.order_by(User.created_at.desc(), User.id).limit(limit).offset(offset)
    return list(await db.scalars(page)), total


async def create_user(db: AsyncSession, data: UserCreate, *, is_demo: bool = False) -> User:
    user = User(
        email=data.email,
        full_name=data.full_name,
        role=data.role,
        password_hash=await hash_password(data.password.get_secret_value()),
        is_active=True,
        is_demo=is_demo,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        # Полагаемся на индекс, а не на предварительный SELECT: между ними могла пройти
        # вторая такая же вставка.
        await db.rollback()
        if "uq_users_email_lower" in str(exc.orig):
            raise AppError(409, "email_taken", "Этот адрес уже занят") from exc
        raise
    await db.refresh(user)
    return user


async def update_user(
    db: AsyncSession, *, actor_id: uuid.UUID, user_id: uuid.UUID, data: UserUpdate
) -> User:
    changes = data.model_dump(exclude_unset=True, exclude={"password"})

    loses_admin = changes.get("role", Role.ADMIN) != Role.ADMIN or changes.get("is_active") is False
    if loses_admin:
        # Блокируем строки всех администраторов в одном порядке. Иначе двое могли бы
        # одновременно разжаловать друг друга, и в школе не осталось бы ни одного.
        admins = list(
            await db.scalars(
                select(User.id)
                .where(User.role == Role.ADMIN, User.is_active)
                .order_by(User.id)
                .with_for_update()
            )
        )
        if actor_id not in admins:
            # Пока ждали блокировку, другой администратор лишил прав нас самих.
            raise AppError(403, "forbidden", "Недостаточно прав")
        if user_id in admins and len(admins) == 1:
            raise AppError(409, "last_admin", "Нельзя убрать последнего администратора")

    user = await db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise not_found()

    for name, value in changes.items():
        setattr(user, name, value)
    if data.password is not None:
        user.password_hash = await hash_password(data.password.get_secret_value())

    # Старые входы не должны пережить смену пароля или блокировку.
    if data.password is not None or changes.get("is_active") is False:
        await revoke_all_sessions(db, user.id)
    await db.flush()
    return user
