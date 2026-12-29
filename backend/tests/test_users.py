import asyncio
import uuid

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import DEMO_USERS, seed_demo
from app.telegram.links import create_token
from app.telegram.models import TelegramLink, TelegramLinkToken
from app.users.models import Role, User
from tests.conftest import PASSWORD, Login, MakeUser

NEW = {
    "email": "New@Demo.example",
    "full_name": "  Новый Ученик ",
    "role": "student",
    "password": "длинный-пароль-42",
}


async def test_admin_creates_user_who_can_sign_in(
    login: Login, make_user: MakeUser, client: httpx.AsyncClient
) -> None:
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    created = await admin.post("/api/admin/users", json=NEW)
    assert created.status_code == 201
    assert created.json()["email"] == "new@demo.example"
    assert created.json()["full_name"] == "Новый Ученик"
    assert "password" not in created.text

    signed_in = await client.post(
        "/api/auth/login", json={"email": NEW["email"], "password": NEW["password"]}
    )
    assert signed_in.status_code == 200


async def test_email_is_unique_even_for_parallel_requests(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    responses = await asyncio.gather(*(admin.post("/api/admin/users", json=NEW) for _ in range(5)))
    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409, 409]
    refused = next(r for r in responses if r.status_code == 409)
    assert refused.json()["error"]["fields"][0]["field"] == "email"
    count = select(func.count()).select_from(User).where(User.email == "new@demo.example")
    assert await db.scalar(count) == 1


async def test_validation_error_does_not_repeat_password(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    response = await admin.post("/api/admin/users", json=NEW | {"password": "короткий"})
    assert response.status_code == 422
    assert response.json()["error"]["fields"][0]["field"] == "password"
    assert "короткий" not in response.text


async def test_block_and_password_change_end_sessions(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.ADMIN)
    student = await make_user(Role.STUDENT)
    admin = await login("admin@demo.example")
    url = f"/api/admin/users/{student.id}"

    victim = await login("student@demo.example")
    assert (await admin.patch(url, json={"password": "другой-пароль-777"})).status_code == 200
    assert (await victim.get("/api/auth/me")).status_code == 401
    assert (await admin.patch(url, json={"password": PASSWORD})).status_code == 200

    victim = await login("student@demo.example")
    assert (await admin.patch(url, json={"is_active": False})).status_code == 200
    assert (await victim.get("/api/auth/me")).status_code == 401
    # Unblocking does not bring the old sign-in back to life.
    assert (await admin.patch(url, json={"is_active": True})).status_code == 200
    assert (await victim.get("/api/auth/me")).status_code == 401


@pytest.mark.parametrize(
    ("change", "stays"),
    [({"password": "другой-пароль-777"}, 0), ({"is_active": False}, 0), ({"full_name": "Имя"}, 1)],
)
async def test_telegram_of_a_stranger_does_not_survive_a_new_password(
    db: AsyncSession, login: Login, make_user: MakeUser, change: dict[str, object], stays: int
) -> None:
    """Whoever knew the password could have connected a chat and read the teacher's answers."""
    await make_user(Role.ADMIN)
    student, other = await make_user(Role.STUDENT), await make_user(Role.STUDENT, "o@demo.example")
    db.add_all(TelegramLink(user_id=u.id, chat_id=n) for n, u in enumerate((student, other)))
    await db.commit()
    await create_token(db, student)
    admin = await login("admin@demo.example")
    assert (await admin.patch(f"/api/admin/users/{student.id}", json=change)).status_code == 200
    for table in (TelegramLink, TelegramLinkToken):
        mine = select(func.count()).where(table.user_id == student.id)
        assert await db.scalar(mine) == stays
    assert await db.scalar(select(TelegramLink.user_id)) is not None


async def test_blocked_user_cannot_sign_in(
    login: Login, make_user: MakeUser, client: httpx.AsyncClient
) -> None:
    await make_user(Role.ADMIN)
    student = await make_user(Role.STUDENT)
    admin = await login("admin@demo.example")
    await admin.patch(f"/api/admin/users/{student.id}", json={"is_active": False})
    body = {"email": "student@demo.example", "password": PASSWORD}
    assert (await client.post("/api/auth/login", json=body)).status_code == 401


async def test_role_change_applies_to_open_session(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.ADMIN)
    teacher = await make_user(Role.TEACHER)
    admin = await login("admin@demo.example")
    client = await login("teacher@demo.example")
    assert (await client.get("/api/admin/users")).status_code == 403
    await admin.patch(f"/api/admin/users/{teacher.id}", json={"role": "admin"})
    assert (await client.get("/api/admin/users")).status_code == 200


async def test_last_admin_stays(login: Login, make_user: MakeUser) -> None:
    root = await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    for change in ({"role": "student"}, {"is_active": False}):
        response = await admin.patch(f"/api/admin/users/{root.id}", json=change)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "last_admin"


async def test_two_admins_cannot_demote_each_other_at_once(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    first = await make_user(Role.ADMIN, "first@demo.example")
    second = await make_user(Role.ADMIN, "second@demo.example")
    a, b = await login("first@demo.example"), await login("second@demo.example")
    responses = await asyncio.gather(
        a.patch(f"/api/admin/users/{second.id}", json={"role": "student"}),
        b.patch(f"/api/admin/users/{first.id}", json={"role": "student"}),
    )
    assert sorted(r.status_code for r in responses) == [200, 403]
    admins = select(func.count()).select_from(User).where(User.role == Role.ADMIN)
    assert await db.scalar(admins) == 1


async def test_update_rejects_unknown_user_null_and_extra_field(
    login: Login, make_user: MakeUser
) -> None:
    user = await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    unknown = await admin.patch(f"/api/admin/users/{uuid.uuid4()}", json={"full_name": "Кто-то"})
    assert unknown.status_code == 404
    for body in ({"role": None}, {"is_demo": True}):
        response = await admin.patch(f"/api/admin/users/{user.id}", json=body)
        assert response.status_code == 422, body


async def test_list_filters_and_pages(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.ADMIN)
    for n in range(3):
        await make_user(Role.STUDENT, f"s{n}@demo.example")
    admin = await login("admin@demo.example")
    page = (await admin.get("/api/admin/users?role=student&limit=2")).json()
    assert page["total"] == 3
    assert len(page["items"]) == 2
    assert {u["role"] for u in page["items"]} == {"student"}

    seen: list[str] = []
    for offset in (0, 2):
        page = (await admin.get(f"/api/admin/users?limit=2&offset={offset}")).json()
        seen += [u["id"] for u in page["items"]]
    assert len(set(seen)) == 4


@pytest.mark.parametrize(
    "change", ["UPDATE users SET email = upper(email)", "UPDATE users SET role = 'boss'"]
)
async def test_database_rejects_bad_values(
    change: str, make_user: MakeUser, db: AsyncSession
) -> None:
    """The last line of defence, for code that forgets to validate."""
    await make_user(Role.STUDENT)
    with pytest.raises(IntegrityError):
        await db.execute(text(change))
    await db.rollback()


async def test_demo_seed_is_repeatable_and_marked(db: AsyncSession) -> None:
    assert await seed_demo(db, PASSWORD) == len(DEMO_USERS)
    assert await seed_demo(db, PASSWORD) == 0
    assert set(await db.scalars(select(User.is_demo))) == {True}
