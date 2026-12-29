"""One application, one deal, whatever happens to the connection with the CRM.

Everything here runs against mocks/bitrix.py, an IMITATION written from the documentation.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from itertools import product
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import worker
from app.applications.models import CourseApplication, CrmStatus
from app.applications.sending import mark_failed, send_application, send_forgotten
from app.core.config import IntegrationSettings
from app.core.logging import JsonFormatter
from app.courses.models import Course
from app.crm.base import CrmUnavailable
from app.crm.bitrix import Bitrix
from app.messaging.models import OutboxEvent
from app.messaging.topics import CREATE_DEAL
from app.users.models import Role
from mocks.bitrix import V3, Failure, FakeBitrix
from tests.conftest import Login, MakeUser
from tests.outside import FAST, queue_of, running, until

FIND_DEAL, FIND_CONTACT = "crm.deal.list", "crm.duplicate.findbycomm"
ADD_DEAL, ADD_CONTACT = "crm.deal.add", "crm.contact.add"
FAILURES = (Failure.SLOW, Failure.LIMIT, Failure.ERROR, Failure.LOST)


@dataclass
class Stand:
    fake: FakeBitrix
    crm: Bitrix
    app: FastAPI
    db: AsyncSession

    async def apply(self, name: str = "Анна Петрова", **changes: Any) -> uuid.UUID:
        course = await self.db.scalar(select(Course))
        if course is None:
            course = Course(title="PostgreSQL", is_published=True)
            self.db.add(course)
            await self.db.flush()
        values = {
            "email": "anna@demo.example",
            "phone": "+79001234567",
            "idempotency_key": uuid.uuid4(),
        }
        application = CourseApplication(course_id=course.id, full_name=name, **values | changes)
        self.db.add(application)
        await self.db.commit()
        return application.id

    async def send(self, application_id: uuid.UUID) -> None:
        await send_application(self.app.state.session_factory, self.crm, application_id)

    async def state(self, application_id: uuid.UUID) -> tuple[str, str | None, str | None]:
        row = await self.db.get_one(CourseApplication, application_id, populate_existing=True)
        await self.db.commit()
        return row.crm_status, row.crm_deal_id, row.crm_error


@pytest.fixture
async def stand(app: FastAPI, db: AsyncSession) -> AsyncIterator[Stand]:
    fake = FakeBitrix()
    # Slower than the adapter is ready to wait: the deal is created, the answer comes too late.
    fake.delay = 0.5
    async with running(fake.app) as url:
        timeout = httpx.Timeout(0.3, connect=3)
        crm = Bitrix(f"{url}/rest/1/imitation/", timeout=timeout, pause=0)
        yield Stand(fake, crm, app, db)
        await crm.close()


async def test_deal_and_contact_have_everything_a_manager_needs(stand: Stand) -> None:
    number = await stand.apply("Анна Мария Петрова")
    await stand.send(number)
    [contact], [deal] = stand.fake.contacts, stand.fake.deals
    assert contact == {
        "id": 101,
        "name": "Анна",
        "lastName": "Мария Петрова",
        "email": [{"valueTypeId": "WORK", "value": "anna@demo.example"}],
        "phone": [{"valueTypeId": "WORK", "value": "+79001234567"}],
        "originatorId": "ai-curator",
        "originId": str(number),
    }
    assert deal == {
        "id": 101,
        "title": "Заявка на курс: PostgreSQL",
        "contactsId": [101],
        "comments": "Имя: Анна Мария Петрова\nПочта: anna@demo.example\nТелефон: +79001234567",
        "originatorId": "ai-curator",
        "originId": str(number),
    }
    assert await stand.state(number) == ("sent", "101", None)


@pytest.mark.parametrize("keeps_keys", [True, False], ids=["with keys", "without keys"])
async def test_ten_repeats_with_any_failures_give_one_deal(stand: Stand, keeps_keys: bool) -> None:
    """The main promise. Every combination of three failures in a row while a deal is created.

    Without keys: the search by our own number alone has to be enough.
    """
    stand.fake.keeps_idempotency_keys = keeps_keys
    for failures in product(FAILURES, repeat=3):
        stand.fake.deals.clear()
        stand.fake.failures.clear()
        stand.fake.failures[ADD_DEAL].extend(failures)
        number = await stand.apply(email=f"{uuid.uuid4()}@demo.example")
        errors = 0
        for _ in range(10):
            try:
                await stand.send(number)
            except CrmUnavailable:
                errors += 1
        assert len(stand.fake.deals) == 1, failures
        assert await stand.state(number) == ("sent", "101", None), failures
        # The failures have really happened, up to the one after which the deal was already there.
        creates = [failure in {Failure.SLOW, Failure.LOST} for failure in failures]
        assert errors == (creates.index(True) + 1 if any(creates) else 3), failures


@pytest.mark.parametrize("method", [FIND_DEAL, FIND_CONTACT, ADD_CONTACT, ADD_DEAL])
@pytest.mark.parametrize("failure", FAILURES)
async def test_failure_of_any_step_gives_one_deal_and_one_contact(
    stand: Stand, method: str, failure: Failure
) -> None:
    stand.fake.failures[method].append(failure)
    number = await stand.apply()
    with pytest.raises(CrmUnavailable) as error:
        await stand.send(number)
    # The administrator sees that it is still waiting, and why.
    assert await stand.state(number) == ("waiting", None, error.value.code)
    for _ in range(9):
        await stand.send(number)
    assert (len(stand.fake.deals), len(stand.fake.contacts)) == (1, 1)
    assert await stand.state(number) == ("sent", "101", None)


async def test_two_workers_at_once_give_one_deal(stand: Stand) -> None:
    stand.fake.keeps_idempotency_keys = False
    number = await stand.apply()
    await asyncio.gather(*(stand.send(number) for _ in range(5)))
    assert len(stand.fake.deals) == 1
    # The others waited for the first and did not even ask the CRM.
    assert [method for method, _ in stand.fake.calls].count(FIND_DEAL) == 1


async def test_deal_that_the_search_does_not_see_is_not_created_again(
    stand: Stand, db: AsyncSession
) -> None:
    stand.fake.search_is_blind = True
    stand.fake.failures[ADD_DEAL].append(Failure.LOST)
    number = await stand.apply()
    with pytest.raises(CrmUnavailable):
        await stand.send(number)
    # Meanwhile the settings changed: the request differs, and the key does not fit it.
    await db.execute(
        text("INSERT INTO app_settings (key, value) VALUES ('crm', '{\"pipeline_id\": 9}')")
    )
    await db.commit()
    with pytest.raises(CrmUnavailable, match="not_found_yet"):
        await stand.send(number)
    await db.execute(text("DELETE FROM app_settings"))
    await db.commit()
    await stand.send(number)
    assert len(stand.fake.deals) == 1
    assert (await stand.state(number))[:2] == ("sent", "101")


@pytest.mark.parametrize(
    "known",
    [
        {"email": [{"value": "anna@demo.example"}]},
        {"phone": [{"value": "+79001234567"}]},
        {"phone": [{"value": "89001234567"}]},
        {"phone": [{"value": "79001234567"}]},
    ],
)
async def test_known_person_gets_a_deal_and_stays_unchanged(
    stand: Stand, known: dict[str, Any]
) -> None:
    contact = {"id": 55, "name": "Давний", **known}
    stand.fake.contacts += [dict(contact), {**contact, "id": 77}]
    await stand.send(await stand.apply("Мария Иванова"))
    assert stand.fake.contacts == [contact, {**contact, "id": 77}]
    [deal] = stand.fake.deals
    # Two contacts match: always the older one. What was typed now is in the comment.
    assert deal["contactsId"] == [55]
    assert "Мария Иванова" in deal["comments"]


V3_DENIED = f"{V3}ACCESSDENIEDEXCEPTION"


@pytest.mark.parametrize(
    ("status", "error", "code"),
    [
        (401, "INVALID_CREDENTIALS", "bad_webhook"),
        (401, {"code": V3_DENIED, "message": ""}, "bad_webhook"),
        (403, {"code": V3_DENIED, "message": ""}, "no_rights"),
        (401, "insufficient_scope", "no_rights"),
        (404, "ERROR_METHOD_NOT_FOUND", "no_rights"),
        (401, "ACCESS_DENIED", "no_rest"),
        (401, "OVERLOAD_LIMIT", "rejected"),
        # An empty code is documented: the key is there, so it is an error.
        (400, "", "rejected"),
        (400, {"code": "X", "validation": [{"field": "stageId"}]}, "bad_settings"),
        (400, {"code": "X", "validation": [{"field": "email[0].value"}]}, "bad_contact"),
        (400, {"code": "X", "validation": "strange"}, "rejected"),
    ],
)
async def test_permanent_error_stops_at_once_with_a_reason(
    stand: Stand, status: int, error: Any, code: str
) -> None:
    stand.fake.refusal = (status, {"error": error, "error_description": "text"})
    number = await stand.apply()
    # No exception: the queue must not repeat it.
    await stand.send(number)
    assert await stand.state(number) == ("failed", None, code)
    assert len(stand.fake.calls) == 1


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (503, {"error": "QUERY_LIMIT_EXCEEDED"}, "limit"),
        (429, {"error": "OPERATION_TIME_LIMIT"}, "limit"),
        (429, {"error": {"code": f"{V3}RATELIMITEXCEPTION"}}, "limit"),
        (500, {"error": "INTERNAL_SERVER_ERROR"}, "crm_error"),
        (500, {"error": {"code": "SOMETHING_NEW"}}, "crm_error"),
        (200, {"unexpected": True}, "bad_response"),
        (200, {"result": None}, "bad_response"),
        (200, {"result": {"items": [{}]}}, "bad_response"),
    ],
)
async def test_temporary_error_goes_back_to_the_queue(
    stand: Stand, status: int, body: dict[str, Any], code: str
) -> None:
    stand.fake.refusal = (status, body)
    number = await stand.apply()
    with pytest.raises(CrmUnavailable):
        await stand.send(number)
    assert await stand.state(number) == ("waiting", None, code)
    await mark_failed(stand.app.state.session_factory, number)
    # After the last attempt the reason is still there.
    assert await stand.state(number) == ("failed", None, code)


async def test_wrong_setting_is_fixed_by_the_administrator(
    stand: Stand, make_user: MakeUser, login: Login
) -> None:
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    path = "/api/admin/settings/crm"
    empty = {"pipeline_id": None, "stage_id": None, "responsible_id": None, "connected": False}
    assert (await admin.get(path)).json() == empty

    wrong = {"pipeline_id": 9, "stage_id": "NEW", "responsible_id": 7}
    assert (await admin.put(path, json=wrong)).json() == wrong | {"connected": False}
    number = await stand.apply()
    await stand.send(number)
    assert await stand.state(number) == ("failed", None, "bad_settings")

    right = wrong | {"stage_id": "C9:NEW"}
    assert (await admin.put(path, json=right)).status_code == 200
    assert (await admin.get(path)).json() == right | {"connected": False}
    assert (await admin.post(f"/api/admin/applications/{number}/retry")).status_code == 202
    await stand.send(number)
    [deal] = stand.fake.deals
    assert (deal["categoryId"], deal["stageId"], deal["assignedById"]) == (9, "C9:NEW", 7)

    for bad in ({"stage_id": "a b"}, {"pipeline_id": -1}, {"responsible_id": 2**31}, {"url": "x"}):
        assert (await admin.put(path, json=bad)).status_code == 422
    # Empty again means the defaults of the CRM.
    assert (await admin.put(path, json={})).json() == empty


async def test_text_from_a_public_form_stays_a_text(stand: Stand) -> None:
    await stand.send(await stand.apply("Анна [url=https://evil.example]акция[/url]"))
    assert "[" not in stand.fake.deals[0]["comments"]
    assert "evil.example" in stand.fake.deals[0]["comments"]


async def test_very_long_name_and_title_fit_the_limits(stand: Stand, db: AsyncSession) -> None:
    number = await stand.apply("А" * 100 + " " + "Б" * 99)
    await db.execute(update(Course).values(title="К" * 200))
    await db.commit()
    await stand.send(number)
    [contact] = stand.fake.contacts
    assert (len(contact["name"]), len(contact["lastName"])) == (50, 50)


async def test_applications_wait_for_the_crm_to_be_connected(stand: Stand) -> None:
    sessions = stand.app.state.session_factory
    number = await stand.apply()
    await send_application(sessions, None, number)
    assert await stand.state(number) == ("not_connected", None, None)

    async def again(*, crm_connected: bool) -> int:
        waiting = timedelta(minutes=20)
        return await send_forgotten(sessions, waiting=waiting, crm_connected=crm_connected)

    assert await again(crm_connected=False) == 0
    assert await again(crm_connected=True) == 1
    assert await again(crm_connected=True) == 0
    query = select(OutboxEvent.payload).where(OutboxEvent.topic == CREATE_DEAL)
    assert list(await stand.db.scalars(query)) == [{"application_id": str(number)}]
    await stand.send(number)
    assert (await stand.state(number))[0] == "sent"


async def test_lost_event_is_found_by_the_scheduler(stand: Stand, db: AsyncSession) -> None:
    sessions = stand.app.state.session_factory
    number = await stand.apply()
    hour_ago = func.now() - timedelta(hours=1)
    await db.execute(update(CourseApplication).values(status_changed_at=hour_ago))
    await db.commit()
    waiting = timedelta(minutes=20)
    # One that is being sent right now is left alone, and the scheduler does not wait for it.
    await db.scalar(select(CourseApplication).with_for_update())
    async with asyncio.timeout(2):
        assert await send_forgotten(sessions, waiting=waiting, crm_connected=True) == 0
    await db.rollback()
    assert await send_forgotten(sessions, waiting=waiting, crm_connected=True) == 1
    assert (await stand.state(number))[0] == CrmStatus.WAITING


async def test_through_the_real_queue(stand: Stand, rabbitmq_url: str) -> None:
    stand.fake.failures[ADD_DEAL].extend([Failure.LOST, Failure.LIMIT])
    sessions = stand.app.state.session_factory
    number = await stand.apply()
    async with sessions() as db:
        # Two copies of the event, as after a crash of the scheduler.
        db.add_all(
            OutboxEvent(topic=CREATE_DEAL, payload={"application_id": str(number)})
            for _ in range(2)
        )
        await db.commit()
    consumer = worker.application_consumer(sessions, stand.crm, FAST)

    async def is_sent() -> bool:
        return (await stand.state(number))[0] == "sent"

    async with queue_of(rabbitmq_url, sessions, CREATE_DEAL, consumer) as dead:
        await until(is_sent)
        assert await dead() == 0
    assert len(stand.fake.deals) == 1


async def test_all_attempts_used_up(stand: Stand, rabbitmq_url: str) -> None:
    stand.fake.refusal = (503, {"error": "QUERY_LIMIT_EXCEEDED"})
    sessions = stand.app.state.session_factory
    number = await stand.apply()
    async with sessions() as db:
        db.add(OutboxEvent(topic=CREATE_DEAL, payload={"application_id": str(number)}))
        await db.commit()
    consumer = worker.application_consumer(sessions, stand.crm, FAST)
    async with queue_of(rabbitmq_url, sessions, CREATE_DEAL, consumer) as dead:

        async def is_dead() -> bool:
            return await dead() == 1

        await until(is_dead)
    assert len(stand.fake.calls) == FAST.attempts
    assert await stand.state(number) == ("failed", None, "limit")


async def test_requests_keep_the_documented_pace(stand: Stand) -> None:
    crm = Bitrix(stand.crm._previous, pause=0.05)
    started = asyncio.get_running_loop().time()
    await asyncio.gather(*(crm.find_deal(str(n)) for n in range(5)))
    assert asyncio.get_running_loop().time() - started >= 0.2
    await crm.close()


async def test_address_of_the_webhook_never_gets_into_the_log(
    stand: Stand, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    broken = Bitrix("http://127.0.0.1:1/rest/1/very0secret0code/", pause=0)
    wrong = Bitrix(stand.crm._previous.replace("imitation", "very0secret0code"), pause=0)
    sessions = stand.app.state.session_factory
    number = await stand.apply()
    for crm in (broken, wrong):
        try:
            await send_application(sessions, crm, number)
        except CrmUnavailable:
            logging.getLogger("test").exception("as in the broker")
        await crm.close()
    monkeypatch.setenv("APP_BITRIX_WEBHOOK_URL", "https://portal.example/very0secret0code")
    with pytest.raises(ValueError, match="expected https") as error:
        IntegrationSettings()
    log = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "no answer" in log
    assert "the CRM has refused" in log
    for text_ in (log, str(error.value), repr(error.value)):
        assert "very0secret0code" not in text_
    # Personal data does not get there either.
    assert "anna@demo.example" not in log
