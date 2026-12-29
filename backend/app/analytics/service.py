"""Numbers for a teacher, counted from the working tables. There is no separate storage.

A school has up to 500 students, so counting on every request takes milliseconds.
"""

from datetime import timedelta

from sqlalchemy import extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.analytics.schemas import CourseAnalytics, LessonStats, QuestionStats
from app.chat.models import (
    Author,
    ChatMessage,
    Citation,
    Handoff,
    HandoffStatus,
    MessageStatus,
    Reason,
    Thread,
)
from app.courses.models import Course, Lesson, LessonProgress, enrollments


async def analyse(db: AsyncSession, course: Course, days: int) -> CourseAnalytics:
    students = select(func.count()).where(enrollments.c.course_id == course.id)
    return CourseAnalytics(
        course_title=course.title,
        days=days,
        students=await db.scalar(students) or 0,
        questions=await _questions(db, course, days),
        lessons=await _lessons(db, course, days),
    )


async def _questions(db: AsyncSession, course: Course, days: int) -> QuestionStats:
    since = func.now() - timedelta(days=days)
    question, answer = aliased(ChatMessage), aliased(ChatMessage)
    asked = (
        select(Handoff.reason, answer.status, func.count())
        .select_from(question)
        .join(Thread, Thread.id == question.thread_id)
        .outerjoin(
            answer, (answer.reply_to_id == question.id) & (answer.author == Author.ASSISTANT)
        )
        .outerjoin(Handoff, Handoff.question_id == question.id)
        .where(
            Thread.course_id == course.id,
            question.author == Author.STUDENT,
            question.created_at >= since,
        )
    )
    handed_over: dict[Reason, int] = {}
    by_curator = unanswered = 0
    for reason, status, count in await db.execute(asked.group_by(Handoff.reason, answer.status)):
        if reason is not None:
            handed_over[reason] = handed_over.get(reason, 0) + count
        elif status == MessageStatus.COMPLETE:
            by_curator += count
        else:
            unanswered += count

    people = asked.with_only_columns(func.count(Thread.student_id.distinct()))
    waiting = select(func.count()).where(
        Handoff.course_id == course.id, Handoff.status == HandoffStatus.OPEN
    )
    minutes = extract("epoch", Handoff.closed_at - Handoff.created_at) / 60
    median = select(func.percentile_cont(0.5).within_group(minutes)).where(
        Handoff.course_id == course.id,
        Handoff.status == HandoffStatus.ANSWERED,
        Handoff.created_at >= since,
    )
    teacher_minutes = await db.scalar(median)
    return QuestionStats(
        total=by_curator + unanswered + sum(handed_over.values()),
        students=await db.scalar(people) or 0,
        by_curator=by_curator,
        handed_over=handed_over,
        unanswered=unanswered,
        waiting=await db.scalar(waiting) or 0,
        teacher_median_minutes=None if teacher_minutes is None else round(teacher_minutes),
    )


async def _lessons(db: AsyncSession, course: Course, days: int) -> list[LessonStats]:
    completed = (
        select(func.count())
        .select_from(LessonProgress)
        # Only those who are still in the course.
        .join(
            enrollments,
            (enrollments.c.user_id == LessonProgress.user_id)
            & (enrollments.c.course_id == course.id),
        )
        .where(LessonProgress.lesson_id == Lesson.id)
        .correlate(Lesson)
        .scalar_subquery()
    )
    cited = (
        select(func.count(Citation.message_id.distinct()))
        .join(ChatMessage, ChatMessage.id == Citation.message_id)
        .where(
            Citation.lesson_id == Lesson.id,
            ChatMessage.created_at >= func.now() - timedelta(days=days),
        )
        .correlate(Lesson)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(Lesson.id, Lesson.position, Lesson.title, completed, cited)
        .where(Lesson.course_id == course.id, Lesson.is_published)
        .order_by(Lesson.position)
    )
    return [
        LessonStats(id=id_, position=position, title=title, completed=done, cited=links)
        for id_, position, title, done, links in rows
    ]
