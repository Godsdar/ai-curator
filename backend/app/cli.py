"""Administrator commands: python -m app.cli create-admin | seed-demo."""

import argparse
import asyncio
import getpass
import os
import sys
from collections.abc import Awaitable, Callable

from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401  see the comment there
from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import AppError
from app.demo.course import seed_course
from app.materials.storage import FileStorage
from app.users.models import Role, User
from app.users.schemas import UserCreate
from app.users.service import create_user

# Fictional people. The .example domain is reserved for examples and receives no mail.
DEMO_USERS = (
    ("admin@demo.example", "Демо Администратор", Role.ADMIN),
    ("teacher@demo.example", "Демо Преподаватель", Role.TEACHER),
    ("student@demo.example", "Демо Ученик", Role.STUDENT),
    ("student2@demo.example", "Демо Ученик Второй", Role.STUDENT),
)


async def seed_demo(db: AsyncSession, password: str) -> int:
    """Creates the missing demo users. Running it again changes nothing."""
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
    commands.add_parser("seed-demo", help="create demo users (not for production)")
    admin = commands.add_parser("create-admin", help="create an administrator")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    args = parser.parse_args()
    settings = get_settings()

    if args.command == "seed-demo":
        if settings.env == "prod":
            sys.exit("Demo data is not created in production")
        password = os.environ.get("DEMO_PASSWORD", "")
        if not password:
            sys.exit("The DEMO_PASSWORD variable is not set")

        async def action(db: AsyncSession) -> None:
            print(f"Demo users created: {await seed_demo(db, password)}")
            storage = FileStorage(settings.storage_dir)
            created = await seed_course(db, storage, limit=settings.max_upload_bytes)
            print("Demo course created" if created else "The demo course already exists")
    else:
        # Ask for the password: arguments are visible in shell history and the process list.
        password = getpass.getpass("Password (at least 12 characters): ")
        if getpass.getpass("Repeat the password: ") != password:
            sys.exit("The passwords do not match")

        async def action(db: AsyncSession) -> None:
            await create_admin(db, args.email, args.name, password)
            print("Administrator created")

    try:
        asyncio.run(_run(settings, action))
    except ValidationError as exc:
        sys.exit("; ".join(f"{e['loc'][0]}: {e['msg']}" for e in exc.errors()))
    except AppError as exc:
        sys.exit(exc.message)


if __name__ == "__main__":
    main()
