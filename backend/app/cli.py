"""Команды администратора: python -m app.cli create-admin | seed-demo."""

import argparse
import asyncio
import getpass
import os
import sys
from collections.abc import Awaitable, Callable

from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import AppError
from app.users.models import Role, User
from app.users.schemas import UserCreate
from app.users.service import create_user

# Вымышленные люди. Домен .example зарезервирован для примеров, писем туда не доставить.
DEMO_USERS = (
    ("admin@demo.example", "Демо Администратор", Role.ADMIN),
    ("teacher@demo.example", "Демо Преподаватель", Role.TEACHER),
    ("student@demo.example", "Демо Ученик", Role.STUDENT),
    ("student2@demo.example", "Демо Ученик Второй", Role.STUDENT),
)


async def seed_demo(db: AsyncSession, password: str) -> int:
    """Создаёт недостающих демопользователей. Повторный запуск ничего не меняет."""
    created = 0
    for email, name, role in DEMO_USERS:
        if await db.scalar(select(User.id).where(User.email == email)):
            continue
        data = UserCreate(email=email, full_name=name, role=role, password=SecretStr(password))
        await create_user(db, data, is_demo=True)
        created += 1
    await db.commit()
    return created


async def create_admin(db: AsyncSession, email: str, name: str, password: str) -> None:
    data = UserCreate(email=email, full_name=name, role=Role.ADMIN, password=SecretStr(password))
    await create_user(db, data)
    await db.commit()


async def _run(settings: Settings, action: Callable[[AsyncSession], Awaitable[None]]) -> None:
    engine = create_engine(str(settings.database_url))
    try:
        async with create_session_factory(engine)() as db:
            await action(db)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed-demo", help="создать демопользователей (не для production)")
    admin = commands.add_parser("create-admin", help="создать администратора")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    args = parser.parse_args()
    settings = get_settings()

    if args.command == "seed-demo":
        if settings.env == "prod":
            sys.exit("В production демоданные не создаются")
        password = os.environ.get("DEMO_PASSWORD", "")
        if not password:
            sys.exit("Не задана переменная DEMO_PASSWORD")

        async def action(db: AsyncSession) -> None:
            print(f"Создано демопользователей: {await seed_demo(db, password)}")
    else:
        # Пароль спрашиваем, а не берём аргументом: аргументы видны в истории и списке процессов.
        password = getpass.getpass("Пароль (не короче 12 символов): ")

        async def action(db: AsyncSession) -> None:
            await create_admin(db, args.email, args.name, password)
            print("Администратор создан")

    try:
        asyncio.run(_run(settings, action))
    except ValidationError as exc:
        sys.exit("; ".join(f"{e['loc'][0]}: {e['msg']}" for e in exc.errors()))
    except AppError as exc:
        sys.exit(exc.message)


if __name__ == "__main__":
    main()
