"""Permission table: every route × every role.

A new route missing from the table fails the test, so nobody forgets to decide who may use it.
"""

import re
import uuid
from collections.abc import Iterable, Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.routing import Route

from app.core.db import Base
from app.users.models import Role
from tests.conftest import Login, MakeClient, MakeUser
from tests.school import Class, criterion_id, make_class

GUEST = "guest"
ANYONE: set[str] = {GUEST, *Role}
SIGNED_IN: set[str] = set(Role)
ADMIN: set[str] = {Role.ADMIN}
STUDENT: set[str] = {Role.STUDENT}
STAFF: set[str] = {Role.TEACHER, Role.ADMIN}

ACCESS: dict[tuple[str, str], set[str]] = {
    ("GET", "/api/health/live"): ANYONE,
    ("GET", "/api/health/ready"): ANYONE,
    ("POST", "/api/auth/login"): ANYONE,
    ("POST", "/api/auth/logout"): ANYONE,
    ("GET", "/api/auth/me"): SIGNED_IN,
    ("GET", "/api/admin/users"): ADMIN,
    ("POST", "/api/admin/users"): ADMIN,
    ("PATCH", "/api/admin/users/{user_id}"): ADMIN,
    ("GET", "/api/courses"): SIGNED_IN,
    ("POST", "/api/courses"): ADMIN,
    ("GET", "/api/courses/{course_id}"): SIGNED_IN,
    ("PATCH", "/api/courses/{course_id}"): ADMIN,
    ("GET", "/api/courses/{course_id}/people"): ADMIN,
    ("PUT", "/api/courses/{course_id}/teachers/{user_id}"): ADMIN,
    ("DELETE", "/api/courses/{course_id}/teachers/{user_id}"): ADMIN,
    ("POST", "/api/courses/{course_id}/students"): ADMIN,
    ("PUT", "/api/courses/{course_id}/students/{user_id}"): ADMIN,
    ("DELETE", "/api/courses/{course_id}/students/{user_id}"): ADMIN,
    ("POST", "/api/courses/{course_id}/lessons"): STAFF,
    ("GET", "/api/lessons/{lesson_id}"): SIGNED_IN,
    ("PATCH", "/api/lessons/{lesson_id}"): STAFF,
    ("PUT", "/api/lessons/{lesson_id}/progress"): STUDENT,
    ("POST", "/api/lessons/{lesson_id}/materials"): STAFF,
    ("GET", "/api/lessons/{lesson_id}/materials"): STAFF,
    ("GET", "/api/materials/{material_id}"): STAFF,
    ("POST", "/api/materials/{material_id}/retry"): STAFF,
    ("DELETE", "/api/materials/{material_id}"): STAFF,
    ("GET", "/api/courses/{course_id}/threads"): STUDENT,
    ("POST", "/api/courses/{course_id}/threads"): STUDENT,
    ("GET", "/api/threads/{thread_id}"): STUDENT,
    ("POST", "/api/threads/{thread_id}/messages"): STUDENT,
    ("POST", "/api/messages/{question_id}/handoff"): STUDENT,
    ("GET", "/api/handoffs"): STAFF,
    ("POST", "/api/handoffs/{handoff_id}/answer"): STAFF,
    ("POST", "/api/handoffs/{handoff_id}/close"): STAFF,
    ("GET", "/api/lessons/{lesson_id}/assignments"): SIGNED_IN,
    ("POST", "/api/lessons/{lesson_id}/assignments"): STAFF,
    ("PATCH", "/api/assignments/{assignment_id}"): STAFF,
    ("GET", "/api/assignments/{assignment_id}"): STUDENT,
    ("POST", "/api/assignments/{assignment_id}/submissions"): STUDENT,
    ("GET", "/api/me/submissions"): STUDENT,
    ("GET", "/api/me/submissions/{submission_id}"): STUDENT,
    ("GET", "/api/reviews/queue"): STAFF,
    ("GET", "/api/reviews/{submission_id}"): STAFF,
    ("POST", "/api/reviews/{submission_id}/publish"): STAFF,
    ("GET", "/api/admin/settings/llm"): ADMIN,
    ("PUT", "/api/admin/settings/llm"): ADMIN,
    ("POST", "/api/admin/settings/llm/check"): ADMIN,
    ("GET", "/api/applications/courses"): ANYONE,
    ("POST", "/api/applications"): ANYONE,
    ("GET", "/api/admin/applications"): ADMIN,
    ("POST", "/api/admin/applications/{application_id}/retry"): ADMIN,
    ("GET", "/api/admin/settings/crm"): ADMIN,
    ("PUT", "/api/admin/settings/crm"): ADMIN,
    ("GET", "/api/me/telegram"): STUDENT,
    ("DELETE", "/api/me/telegram"): STUDENT,
    ("POST", "/api/me/telegram/link"): STUDENT,
    ("GET", "/api/courses/{course_id}/analytics"): STAFF,
}


def walk(routes: Iterable[Any]) -> Iterator[Route]:
    """All routes of the application, including the ones inside connected routers."""
    for route in routes:
        router = getattr(route, "original_router", None)
        if router is not None:
            yield from walk(router.routes)
        else:
            yield route


def test_every_route_is_in_the_table(running_app: FastAPI) -> None:
    schema = running_app.openapi()["paths"]
    documented = {(method.upper(), path) for path, item in schema.items() for method in item}
    assert documented == set(ACCESS)

    # A route hidden from the API docs must not slip past the table either.
    service = {"/api/docs", "/docs/oauth2-redirect", "/api/openapi.json"}
    paths = {route.path for route in walk(running_app.routes)} - service
    assert paths == {path for _, path in ACCESS}


@pytest.mark.parametrize("who", sorted(ANYONE))
@pytest.mark.parametrize(("method", "path"), sorted(ACCESS))
async def test_access(
    who: str,
    method: str,
    path: str,
    login: Login,
    make_client: MakeClient,
    make_user: MakeUser,
) -> None:
    if who == GUEST:
        client = make_client()
    else:
        await make_user(Role(who))
        client = await login(f"{who}@demo.example")

    ids = {name: uuid.uuid4() for name in re.findall(r"{(\w+)}", path)}
    response = await client.request(method, path.format(**ids), json={})

    if who in ACCESS[method, path]:
        assert response.status_code not in {401, 403}, response.text
    else:
        # The refusal must come before field validation: an empty body must not make it a 422.
        assert response.status_code == (401 if who == GUEST else 403), response.text


# A valid body for every route with someone's object in the address. The role alone is not
# enough there, so the second table checks the object.
OWN_ONLY: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", "/api/courses/{course_id}"): {},
    ("POST", "/api/courses/{course_id}/lessons"): {"json": {"title": "Чужой урок"}},
    ("GET", "/api/lessons/{lesson_id}"): {},
    ("PATCH", "/api/lessons/{lesson_id}"): {"json": {"title": "Взломан"}},
    ("PUT", "/api/lessons/{lesson_id}/progress"): {"json": {"completed": True}},
    ("POST", "/api/lessons/{lesson_id}/materials"): {
        "content": b"# Text",
        "headers": {"Content-Disposition": "attachment; filename*=UTF-8''a.md"},
    },
    ("GET", "/api/lessons/{lesson_id}/materials"): {},
    ("GET", "/api/materials/{material_id}"): {},
    ("POST", "/api/materials/{material_id}/retry"): {},
    ("DELETE", "/api/materials/{material_id}"): {},
    ("GET", "/api/courses/{course_id}/threads"): {},
    ("POST", "/api/courses/{course_id}/threads"): {},
    ("GET", "/api/threads/{thread_id}"): {},
    ("POST", "/api/threads/{thread_id}/messages"): {
        "json": {"text": "Чужая беседа?", "client_message_id": str(uuid.uuid4())}
    },
    ("POST", "/api/messages/{question_id}/handoff"): {},
    ("POST", "/api/handoffs/{handoff_id}/answer"): {"json": {"text": "Чужой ответ"}},
    ("POST", "/api/handoffs/{handoff_id}/close"): {},
    ("GET", "/api/lessons/{lesson_id}/assignments"): {},
    ("POST", "/api/lessons/{lesson_id}/assignments"): {
        "json": {
            "title": "Чужое задание",
            "instructions_md": "Текст",
            "criteria": [{"title": "Смысл", "description": "Верно", "max_score": 5}],
        }
    },
    ("PATCH", "/api/assignments/{assignment_id}"): {"json": {"title": "Взломано"}},
    ("GET", "/api/assignments/{assignment_id}"): {},
    ("POST", "/api/assignments/{assignment_id}/submissions"): {"json": {"text": "Чужая работа"}},
    ("GET", "/api/me/submissions/{submission_id}"): {},
    ("GET", "/api/reviews/{submission_id}"): {},
    ("POST", "/api/reviews/{submission_id}/publish"): {
        "json": {
            "draft_id": None,
            "items": [{"criterion_id": str(criterion_id("a")), "score": 5}],
        }
    },
    ("GET", "/api/courses/{course_id}/analytics"): {},
}


def test_every_route_with_an_object_is_in_the_second_table() -> None:
    # Administrators see everything, so their own routes have no "someone else's".
    assert set(OWN_ONLY) == {
        route for route, who in ACCESS.items() if "{" in route[1] and who != ADMIN
    }


@pytest.mark.parametrize("role", [Role.TEACHER, Role.STUDENT])
@pytest.mark.parametrize(("method", "path"), sorted(OWN_ONLY))
async def test_another_course_does_not_exist_for_outsiders(
    role: Role, method: str, path: str, login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    if role not in ACCESS[method, path]:
        pytest.skip("this role is refused earlier, see test_access")
    mine, other = await make_class(db, make_user, "a"), await make_class(db, make_user, "b")
    client = await login(mine.teacher if role == Role.TEACHER else mine.student)

    async def send(target: Class) -> httpx.Response:
        return await client.request(method, path.format(**target.ids), **OWN_ONLY[method, path])

    async def everything() -> list[Any]:
        """All rows of all tables, in one comparable value."""
        tables = sorted(Base.metadata.tables)
        rows = [
            (await db.scalars(select(func.to_jsonb(literal_column(name))).select_from(text(name))))
            for name in tables
        ]
        await db.commit()
        return [sorted(map(str, found)) for found in rows]

    before = await everything()
    refused = await send(other)
    assert refused.status_code == 404, refused.text
    assert refused.json()["error"]["code"] == "not_found"
    # A 404 could also come after the change has been saved.
    assert await everything() == before
    # The same request to the person's own course works, so the 404 is about ownership.
    assert (await send(mine)).is_success
