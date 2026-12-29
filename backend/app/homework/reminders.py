"""Reminds students of a deadline a day before it. Runs in the scheduler. Decisions D13 and D66."""

from datetime import timedelta

from sqlalchemy import NotNullable, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.courses.models import Course, Lesson, enrollments
from app.homework.models import Assignment, Submission
from app.notifications.models import Kind, Notification
from app.notifications.service import notify
from app.telegram.models import TelegramLink
from app.users.models import Role, User

BEFORE = timedelta(hours=24)


async def remind_of_deadlines(sessions: async_sessionmaker[AsyncSession]) -> int:
    """For those who have submitted nothing. Made when it is time and not in advance: by then
    the work may be submitted, the deadline moved or the assignment hidden. Only for connected
    chats: whoever connects one later the same day still gets the reminder."""
    submitted = exists().where(
        Submission.assignment_id == Assignment.id, Submission.student_id == User.id
    )
    query = (
        select(
            User.id,
            Assignment.id,
            Assignment.title,
            NotNullable(Assignment.due_at),
            Lesson.id,
            Course.title,
        )
        .select_from(Assignment)
        .join(Lesson, Lesson.id == Assignment.lesson_id)
        .join(Course, Course.id == Lesson.course_id)
        .join(enrollments, enrollments.c.course_id == Course.id)
        .join(User, User.id == enrollments.c.user_id)
        .join(TelegramLink, TelegramLink.user_id == User.id)
        .where(
            Assignment.due_at.between(func.now(), func.now() + BEFORE),
            Assignment.is_published,
            Lesson.is_published,
            Course.is_published,
            User.is_active,
            User.role == Role.STUDENT,
            ~submitted,
        )
    )
    async with sessions() as db:
        due = {}
        for student_id, assignment_id, title, due_at, lesson_id, course in await db.execute(query):
            until = due_at.isoformat()
            # The time is in the key: a moved deadline deserves a new reminder.
            due[f"deadline:{assignment_id}:{student_id}:{until}"] = (
                student_id,
                {
                    "course": course,
                    "assignment": title,
                    "due_at": until,
                    "path": f"/lessons/{lesson_id}",
                },
            )
        # This runs every minute of the whole day, and almost always everyone knows already.
        known = await db.scalars(
            select(Notification.dedupe_key).where(Notification.dedupe_key.in_(due))
        )
        new = due.keys() - set(known)
        for key in new:
            student_id, payload = due[key]
            await notify(db, student_id, Kind.DEADLINE_REMINDER, dedupe_key=key, payload=payload)
        await db.commit()
    return len(new)
