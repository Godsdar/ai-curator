"""Applications for a course: from the form of a guest to the list of an administrator."""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.applications.models import CourseApplication, CrmStatus
from app.courses.models import Course
from app.messaging.models import OutboxEvent
from app.messaging.topics import CREATE_DEAL
from app.users.models import Role
from tests.conftest import Login, MakeClient, MakeUser


@pytest.fixture
async def course(db: AsyncSession) -> Course:
    course = Course(title="PostgreSQL", description="Запросы и индексы", is_published=True)
    db.add_all([course, Course(title="Черновик", description="Секрет", is_published=False)])
    await db.commit()
    return course


@pytest.fixture
async def admin(make_user: MakeUser, login: Login) -> httpx.AsyncClient:
    await make_user(Role.ADMIN)
    return await login("admin@demo.example")


def form(course: Course, **changes: Any) -> dict[str, Any]:
    return {
        "course_id": str(course.id),
        "full_name": "Анна Петрова",
        "email": "anna@demo.example",
        "phone": "+7 900 123-45-67",
        "consent": True,
        "idempotency_key": str(uuid.uuid4()),
    } | changes


async def saved(db: AsyncSession) -> list[CourseApplication]:
    found = await db.scalars(
        select(CourseApplication)
        .order_by(CourseApplication.created_at)
        .execution_options(populate_existing=True)
    )
    return list(found)


async def events(db: AsyncSession) -> list[dict[str, Any]]:
    query = select(OutboxEvent.payload).where(OutboxEvent.topic == CREATE_DEAL)
    return list(await db.scalars(query))


async def test_guest_sees_only_published_courses(client: httpx.AsyncClient, course: Course) -> None:
    items = (await client.get("/api/applications/courses")).json()["items"]
    assert items == [
        {"id": str(course.id), "title": "PostgreSQL", "description": "Запросы и индексы"}
    ]


async def test_application_and_its_event_are_saved_together(
    client: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    reply = await client.post("/api/applications", json=form(course, email="Anna@Demo.example"))
    assert (reply.status_code, reply.content) == (204, b"")
    [application] = await saved(db)
    assert application.email == "anna@demo.example"
    assert application.phone == "+79001234567"
    assert application.crm_status == CrmStatus.WAITING
    # No name, phone or email: the queue does not need them.
    assert await events(db) == [{"application_id": str(application.id)}]


async def test_repeats_give_one_application_and_the_same_answer(
    client: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    first = form(course)
    # A double click, another tab with another key, another spelling of the email.
    repeats = [first, first, form(course), form(course), form(course, email="ANNA@demo.example")]
    replies = await asyncio.gather(
        *(client.post("/api/applications", json=body) for body in repeats * 2)
    )
    answers = {(r.status_code, r.content) for r in replies}
    assert answers == {(204, b"")}
    assert len(await saved(db)) == 1
    assert len(await events(db)) == 1


async def test_another_phone_in_a_repeat_is_not_lost(
    make_client: MakeClient,
    client: httpx.AsyncClient,
    course: Course,
    db: AsyncSession,
    make_user: MakeUser,
    login: Login,
) -> None:
    """A stranger may have sent the first form, with the email of this person."""
    await client.post("/api/applications", json=form(course, phone="+79000000000"))
    reply = await client.post("/api/applications", json=form(course))
    assert (reply.status_code, reply.content) == (204, b"")
    assert len(await events(db)) == 1
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    [item] = (await admin.get("/api/admin/applications")).json()["items"]
    assert (item["phone"], item["other_phone"]) == ("+79000000000", "+79001234567")


async def test_another_course_or_person_is_another_application(
    client: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    other = Course(title="Второй", is_published=True)
    db.add(other)
    await db.commit()
    for body in (form(course), form(other), form(course, email="boris@demo.example")):
        assert (await client.post("/api/applications", json=body)).status_code == 204
    assert len(await events(db)) == 3


async def test_key_of_another_form_is_refused(
    client: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    """Otherwise the page would say "accepted", and the second person would wait for a call."""
    first = form(course)
    await client.post("/api/applications", json=first)
    reply = await client.post("/api/applications", json=first | {"email": "boris@demo.example"})
    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "key_reused")
    assert len(await saved(db)) == 1


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"consent": False}, "consent"),
        ({"consent": None}, "consent"),
        ({"full_name": " 123 "}, "full_name"),
        ({"full_name": "А" * 201}, "full_name"),
        ({"full_name": "Анна\nПетрова"}, "full_name"),
        ({"email": "anna"}, "email"),
        ({"phone": ""}, "phone"),
        ({"phone": "123-45-67"}, "phone"),
        ({"phone": "+7 900 123-45-67 доб. 5"}, "phone"),
        ({"phone": "+" + "7" * 39}, "phone"),
        ({"phone": "9" * 10_000}, "phone"),
        ({"idempotency_key": "1"}, "idempotency_key"),
        ({"crm_status": "sent"}, "crm_status"),
    ],
)
async def test_wrong_fields_are_named_and_nothing_is_saved(
    client: httpx.AsyncClient,
    course: Course,
    db: AsyncSession,
    change: dict[str, Any],
    field: str,
) -> None:
    reply = await client.post("/api/applications", json=form(course, **change))
    assert reply.status_code == 422, reply.text
    assert [f["field"] for f in reply.json()["error"]["fields"]] == [field]
    assert await saved(db) == []


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("8 (900) 123-45-67", "+79001234567"),
        ("79001234567", "+79001234567"),
        ("+7 900 123–45–67", "+79001234567"),
        ("+49 30 1234567", "+49301234567"),
    ],
)
async def test_phone_is_stored_in_one_form(
    client: httpx.AsyncClient, course: Course, db: AsyncSession, typed: str, stored: str
) -> None:
    await client.post("/api/applications", json=form(course, phone=typed))
    assert [a.phone for a in await saved(db)] == [stored]


async def test_draft_and_missing_course_look_the_same(
    client: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    draft = await db.scalar(select(Course.id).where(~Course.is_published))
    replies = [
        await client.post("/api/applications", json=form(course, course_id=str(course_id)))
        for course_id in (draft, uuid.uuid4())
    ]
    assert [r.status_code for r in replies] == [404, 404]
    assert replies[0].json() == replies[1].json()
    assert replies[0].json()["error"]["fields"][0]["field"] == "course_id"
    assert await saved(db) == []


async def test_one_address_cannot_flood_the_school(
    make_client: MakeClient, app: FastAPI, course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app.state.settings, "applications_per_hour", 3)
    crowd = make_client(ip="203.0.113.77")
    codes = [
        (
            await crowd.post("/api/applications", json=form(course, email=f"p{n}@demo.example"))
        ).status_code
        for n in range(5)
    ]
    assert codes == [204, 204, 204, 429, 429]
    other = make_client(ip="203.0.113.78")
    assert (await other.post("/api/applications", json=form(course))).status_code == 204


async def test_many_addresses_cannot_flood_the_crm(
    make_client: MakeClient, app: FastAPI, course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app.state.settings, "applications_per_hour", 1)
    codes = [
        (
            await make_client(ip=f"203.0.113.{n}").post(
                "/api/applications", json=form(course, email=f"p{n}@demo.example")
            )
        ).status_code
        for n in range(12)
    ]
    assert codes == [204] * 10 + [429] * 2


async def test_after_a_month_the_same_person_may_apply_again(
    client: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    async def age(**values: Any) -> None:
        month_ago = func.now() - timedelta(days=31)
        await db.execute(update(CourseApplication).values(created_at=month_ago, **values))
        await db.commit()

    await client.post("/api/applications", json=form(course))
    # Not sent yet, so a new one would only make a second deal.
    await age()
    await client.post("/api/applications", json=form(course))
    assert len(await saved(db)) == 1

    await age(crm_status=CrmStatus.SENT, crm_deal_id="101")
    replies = await asyncio.gather(
        *(client.post("/api/applications", json=form(course)) for _ in range(5))
    )
    assert {r.status_code for r in replies} == {204}
    old, new = await saved(db)
    assert old.closed_at is not None
    assert (new.closed_at, new.crm_status) == (None, CrmStatus.WAITING)


async def test_application_is_accepted_while_the_same_one_is_being_sent(
    client: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    """The worker holds the row during a call to the CRM. The person must not wait for it."""
    await client.post("/api/applications", json=form(course))
    await db.scalar(select(CourseApplication).with_for_update())
    async with asyncio.timeout(2):
        assert (await client.post("/api/applications", json=form(course))).status_code == 204
    await db.rollback()


async def test_administrator_sees_the_state_and_retries(
    client: httpx.AsyncClient, admin: httpx.AsyncClient, course: Course, db: AsyncSession
) -> None:
    states: dict[str, dict[str, Any]] = {
        "waiting@demo.example": {},
        "sent@demo.example": {"crm_status": CrmStatus.SENT, "crm_deal_id": "101"},
        "failed@demo.example": {"crm_status": CrmStatus.FAILED, "crm_error": "bad_settings"},
        "off@demo.example": {"crm_status": CrmStatus.NOT_CONNECTED},
    }
    for email, values in states.items():
        await client.post("/api/applications", json=form(course, email=email))
        if values:
            await db.execute(
                update(CourseApplication).where(CourseApplication.email == email).values(values)
            )
            await db.commit()

    page = (await admin.get("/api/admin/applications")).json()
    assert [item["email"] for item in page["items"]] == list(reversed(states))
    assert (page["total"], page["failed"]) == (4, 1)
    assert page["items"][1]["course_title"] == "PostgreSQL"
    second = (await admin.get("/api/admin/applications?limit=1&offset=1")).json()
    assert [item["email"] for item in second["items"]] == ["failed@demo.example"]
    only = (await admin.get("/api/admin/applications?status=failed")).json()
    assert ([i["email"] for i in only["items"]], only["total"]) == (["failed@demo.example"], 1)

    ids = {item["email"].split("@")[0]: item["id"] for item in page["items"]}
    before = len(await events(db))
    codes = {}
    for name, number in ids.items():
        reply = await admin.post(f"/api/admin/applications/{number}/retry")
        codes[name] = reply.status_code
        if reply.is_success:
            assert (reply.json()["crm_status"], reply.json()["crm_error"]) == ("waiting", None)
    assert codes == {"waiting": 409, "sent": 409, "failed": 202, "off": 409}
    assert len(await events(db)) == before + 1
    # The second click finds it waiting already.
    again = await admin.post(f"/api/admin/applications/{ids['failed']}/retry")
    assert again.status_code == 409
    missing = await admin.post(f"/api/admin/applications/{uuid.uuid4()}/retry")
    assert missing.status_code == 404
