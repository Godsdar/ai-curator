"""No input may cause a 500 response, and errors must not reveal what was entered."""

import json

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.users.models import Role
from tests.conftest import Login, MakeUser

NEW = {
    "email": "new@demo.example",
    "full_name": "Новый Ученик",
    "role": "student",
    "password": "длинный-пароль-42",
}
NUL, HALF = "\u0000", "\ud800"


async def send(client: httpx.AsyncClient, method: str, url: str, body: object) -> httpx.Response:
    # json.dumps escapes half of a surrogate pair, httpx would refuse to encode it.
    return await client.request(
        method, url, content=json.dumps(body), headers={"Content-Type": "application/json"}
    )


@pytest.mark.parametrize(
    "body",
    [
        {"email": f"a{NUL}b@demo.example", "password": "x"},
        {"email": f"a{HALF}@demo.example", "password": "x"},
        {"email": "a@demo.example", "password": HALF},
        {"email": "a@demo.example", "password": "x", HALF: 1},
    ],
)
async def test_sign_in_survives_strange_characters(
    client: httpx.AsyncClient, body: dict[str, object]
) -> None:
    response = await send(client, "POST", "/api/auth/login", body)
    assert response.status_code == 422, response.text


async def test_administrator_input_is_checked(login: Login, make_user: MakeUser) -> None:
    user = await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    bad: list[dict[str, object]] = [
        {"full_name": f"a{NUL}b"},
        {"full_name": f"a{HALF}b"},
        {"full_name": "\u200b"},
        {"full_name": "a\nb"},
        {"password": f"длинный-пароль{HALF}"},
    ]
    for change in bad:
        created = await send(admin, "POST", "/api/admin/users", NEW | change)
        updated = await send(admin, "PATCH", f"/api/admin/users/{user.id}", change)
        for response in (created, updated):
            assert response.status_code == 422, change
            assert response.json()["error"]["fields"][0]["field"] == next(iter(change))
    assert (await admin.get(f"/api/admin/users?offset={2**63}")).status_code == 422


async def test_field_errors_are_in_russian_and_name_the_field(
    login: Login, make_user: MakeUser
) -> None:
    user = await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")

    async def errors(method: str, url: str, body: object) -> dict[str, str]:
        response = await send(admin, method, url, body)
        assert response.status_code == 422
        return {f["field"]: f["message"] for f in response.json()["error"]["fields"]}

    body = {"email": "нет", "full_name": " ", "password": "короткий", "extra": 1}
    assert await errors("POST", "/api/admin/users", body) == {
        "email": "Проверьте адрес почты",
        "full_name": "Не короче 1 символа",
        "role": "Обязательное поле",
        "password": "Не короче 12 символов",
        "extra": "Лишнее поле",
    }
    url = f"/api/admin/users/{user.id}"
    assert await errors("PATCH", url, {"full_name": None}) == {
        "full_name": "Значение не может быть пустым"
    }


async def test_unknown_address_and_method_use_the_common_error_shape(
    client: httpx.AsyncClient,
) -> None:
    missing = await client.get("/api/nothing")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "not_found")
    wrong = await client.put("/api/auth/me")
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (405, "method_not_allowed")


async def test_database_errors_do_not_contain_parameters(db: AsyncSession) -> None:
    query = text("SELECT 1 / (length(CAST(:secret AS text)) - 6)")
    with pytest.raises(DBAPIError) as failure:
        await db.execute(query, {"secret": "секрет"})
    assert "секрет" not in str(failure.value)
