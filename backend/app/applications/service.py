"""Accepting applications and showing them to an administrator."""

import uuid
from datetime import timedelta

from sqlalchemy import and_, func, not_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.applications.models import CourseApplication, CrmStatus
from app.applications.schemas import ApplicationIn, ApplicationOut
from app.core.errors import AppError, not_found
from app.courses.access import open_courses
from app.courses.models import Course
from app.messaging.outbox import add_event
from app.messaging.topics import CREATE_DEAL

# A person who applied in spring and comes back in autumn is a new deal, not a double click.
OPEN_FOR = timedelta(days=30)


async def list_open_courses(db: AsyncSession) -> list[Course]:
    return list(await db.scalars(open_courses().order_by(Course.title, Course.id)))


async def apply(db: AsyncSession, data: ApplicationIn) -> None:
    """A repeat makes no new deal and looks the same: a stranger must not learn from the answer
    whether this email has applied before. Another phone is kept for the administrator. D52."""
    if await db.scalar(open_courses().where(Course.id == data.course_id)) is None:
        message = "На этот курс сейчас не записывают. Выберите другой"
        raise AppError(404, "course_closed", message, field="course_id")
    same = and_(
        CourseApplication.course_id == data.course_id, CourseApplication.email == data.email
    )
    await db.execute(
        update(CourseApplication)
        .where(
            same,
            CourseApplication.closed_at.is_(None),
            CourseApplication.crm_status == CrmStatus.SENT,
            CourseApplication.created_at < func.now() - OPEN_FOR,
        )
        .values(closed_at=func.now())
    )
    created = await db.scalar(
        insert(CourseApplication)
        .values(data.model_dump(exclude={"consent"}))
        .on_conflict_do_nothing()
        .returning(CourseApplication.id)
    )
    if created:
        ask_to_send(db, created)
    elif await db.scalar(
        select(CourseApplication.id).where(
            CourseApplication.idempotency_key == data.idempotency_key, not_(same)
        )
    ):
        # The key belongs to another form. Saying "accepted" would lose this one.
        raise AppError(409, "key_reused", "Обновите страницу и отправьте заявку ещё раз")
    else:
        await db.execute(
            update(CourseApplication)
            .where(
                same, CourseApplication.closed_at.is_(None), CourseApplication.phone != data.phone
            )
            .values(other_phone=data.phone)
        )
    await db.commit()


def ask_to_send(db: AsyncSession, application_id: uuid.UUID) -> None:
    # Only the number: names and phones do not travel through the queue.
    add_event(db, CREATE_DEAL, {"application_id": str(application_id)})


async def list_applications(
    db: AsyncSession, *, status: CrmStatus | None, limit: int, offset: int
) -> tuple[list[ApplicationOut], int, int]:
    query = select(CourseApplication, Course.title).join(Course)
    if status is not None:
        query = query.where(CourseApplication.crm_status == status)
    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    failed = select(func.count()).where(CourseApplication.crm_status == CrmStatus.FAILED)
    page = query.order_by(CourseApplication.created_at.desc(), CourseApplication.id)
    rows = await db.execute(page.limit(limit).offset(offset))
    items = [_out(application, title) for application, title in rows]
    return items, total, await db.scalar(failed) or 0


async def retry(db: AsyncSession, application_id: uuid.UUID) -> ApplicationOut:
    application = await db.scalar(
        update(CourseApplication)
        .where(
            CourseApplication.id == application_id,
            # The scheduler sends the others by itself.
            CourseApplication.crm_status == CrmStatus.FAILED,
        )
        .values(crm_status=CrmStatus.WAITING, crm_error=None, status_changed_at=func.now())
        .returning(CourseApplication)
    )
    if application is None:
        if await db.get(CourseApplication, application_id) is None:
            raise not_found()
        raise AppError(409, "not_failed", "Эта заявка уже отправлена или ждёт отправки")
    ask_to_send(db, application.id)
    title = await db.scalar(select(Course.title).where(Course.id == application.course_id))
    await db.commit()
    return _out(application, title or "")


def _out(application: CourseApplication, course_title: str) -> ApplicationOut:
    out = ApplicationOut.model_validate(application)
    return out.model_copy(update={"course_title": course_title})
