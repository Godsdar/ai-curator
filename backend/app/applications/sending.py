"""Turns an application into a deal in the CRM. Runs in the worker."""

import logging
import uuid
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.applications.models import CourseApplication, CrmStatus
from app.applications.service import ask_to_send
from app.courses.models import Course
from app.crm import settings
from app.crm.base import Contact, Crm, CrmRejected, CrmUnavailable, Deal

logger = logging.getLogger(__name__)
Sessions = async_sessionmaker[AsyncSession]


async def send_application(sessions: Sessions, crm: Crm | None, application_id: uuid.UUID) -> None:
    """Safe to run any number of times: one application gives one deal. Decision D12.

    The row stays locked until the CRM has answered. That holds a database connection during
    a slow call, which is not done anywhere in the API. Here it is one connection for the whole
    queue, and the lock disappears by itself if the worker dies.
    """
    async with sessions() as db:
        application = await db.scalar(
            select(CourseApplication)
            .where(CourseApplication.id == application_id)
            .with_for_update()
        )
        extra = {"application_id": application_id}
        if application is None or application.crm_status != CrmStatus.WAITING:
            # A second copy of an event that has been handled already.
            logger.info("nothing to send", extra=extra)
            return
        if crm is None:
            _set_status(application, CrmStatus.NOT_CONNECTED)
            await db.commit()
            return
        try:
            application.crm_deal_id = await _deal_for(db, crm, application)
        except CrmRejected as exc:
            logger.error("the deal was not created", extra=extra | {"error": exc.code})
            _set_status(application, CrmStatus.FAILED, exc.code)
        except CrmUnavailable as exc:
            # Still waiting, but the administrator sees why it takes so long.
            _set_status(application, CrmStatus.WAITING, exc.code)
            await db.commit()
            raise
        else:
            _set_status(application, CrmStatus.SENT)
            logger.info("the deal is in the CRM", extra=extra)
        await db.commit()


async def _deal_for(db: AsyncSession, crm: Crm, application: CourseApplication) -> str:
    origin_id = str(application.id)
    # Always the first step: an earlier attempt may have created the deal and lost the answer.
    if found := await crm.find_deal(origin_id):
        return found
    course = await db.get_one(Course, application.course_id)
    where = await settings.load(db)
    person = Contact(application.full_name, application.email, application.phone)
    # Nothing is changed in a contact that exists: anyone can type someone else's email here.
    contact_id = await crm.find_contact(person) or await crm.create_contact(
        person, origin_id=origin_id
    )
    return await crm.create_deal(
        Deal(
            origin_id=origin_id,
            title=f"Заявка на курс: {course.title}",
            contact_id=contact_id,
            comment=f"Имя: {person.full_name}\nПочта: {person.email}\nТелефон: {person.phone}",
            pipeline_id=where.pipeline_id,
            stage_id=where.stage_id,
            responsible_id=where.responsible_id,
        )
    )


async def mark_failed(sessions: Sessions, application_id: uuid.UUID) -> None:
    """All attempts are used up. The reason of the last one stays."""
    async with sessions() as db:
        application = await db.scalar(
            select(CourseApplication)
            .where(CourseApplication.id == application_id)
            .with_for_update()
        )
        if application is not None and application.crm_status == CrmStatus.WAITING:
            error = application.crm_error or "retries_exhausted"
            _set_status(application, CrmStatus.FAILED, error)
            await db.commit()


async def send_forgotten(sessions: Sessions, *, waiting: timedelta, crm_connected: bool) -> int:
    """New events for applications that were accepted before the CRM was connected, and for those
    whose event was lost, for the same reasons as with materials. Decision D29."""
    forgotten = and_(
        CourseApplication.crm_status == CrmStatus.WAITING,
        CourseApplication.status_changed_at < func.now() - waiting,
    )
    if crm_connected:
        forgotten = or_(forgotten, CourseApplication.crm_status == CrmStatus.NOT_CONNECTED)
    async with sessions() as db:
        found = await db.scalars(
            select(CourseApplication)
            .where(forgotten)
            # A locked row is being sent right now.
            .with_for_update(skip_locked=True)
        )
        count = 0
        for application in found:
            _set_status(application, CrmStatus.WAITING, application.crm_error)
            ask_to_send(db, application.id)
            count += 1
        await db.commit()
    return count


def _set_status(
    application: CourseApplication, status: CrmStatus, error: str | None = None
) -> None:
    application.crm_status, application.crm_error = status, error
    application.status_changed_at = func.now()
