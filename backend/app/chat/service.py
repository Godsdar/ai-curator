"""Threads, messages and questions waiting for a teacher."""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import Select, false, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.chat.answering import Question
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
from app.chat.prompt import Exchange
from app.chat.schemas import CitationOut, HandoffOut, MessageOut, QuestionIn, ThreadOut
from app.core.errors import AppError, not_found
from app.courses.access import courses_of
from app.courses.models import Course, Lesson
from app.courses.service import get_course
from app.notifications.models import Kind
from app.notifications.service import notify
from app.users.models import Role, User

# What the model remembers of a conversation.
HISTORY = 2
# Longer than any answer. After this the server has certainly died in the middle.
STREAMING_TOO_LONG = timedelta(minutes=10)
PAGE = 100


def threads_of(user: User) -> Select[Thread]:
    """Only the student's own, and only while they are enrolled."""
    own = courses_of(user).with_only_columns(Course.id)
    return select(Thread).where(Thread.student_id == user.id, Thread.course_id.in_(own))


def handoffs_of(user: User) -> Select[Handoff]:
    if user.role not in {Role.TEACHER, Role.ADMIN}:
        return select(Handoff).where(false())
    own = courses_of(user).with_only_columns(Course.id)
    return select(Handoff).where(Handoff.course_id.in_(own))


async def create_thread(db: AsyncSession, user: User, course_id: uuid.UUID) -> Thread:
    course = await get_course(db, user, course_id)
    thread = Thread(course_id=course.id, student_id=user.id)
    db.add(thread)
    await db.commit()
    return thread


async def get_thread(db: AsyncSession, user: User, thread_id: uuid.UUID) -> Thread:
    thread: Thread | None = await db.scalar(threads_of(user).where(Thread.id == thread_id))
    if thread is None:
        raise not_found()
    return thread


async def list_threads(db: AsyncSession, user: User, course_id: uuid.UUID) -> list[ThreadOut]:
    course = await get_course(db, user, course_id)
    title = (
        select(func.left(ChatMessage.content, 200))
        .where(ChatMessage.thread_id == Thread.id, ChatMessage.author == Author.STUDENT)
        .order_by(ChatMessage.created_at)
        .limit(1)
        .scalar_subquery()
    )
    rows = await db.execute(
        threads_of(user)
        .add_columns(title)
        # A page that was opened and left leaves an empty thread behind. Nobody needs to see it.
        .where(Thread.course_id == course.id, title.is_not(None))
        .order_by(Thread.created_at.desc())
        .limit(PAGE)
    )
    return [
        ThreadOut.model_validate(thread).model_copy(update={"title": first})
        for thread, first in rows
    ]


async def list_messages(db: AsyncSession, thread: Thread) -> list[MessageOut]:
    handoff = select(Handoff.status).where(Handoff.question_id == ChatMessage.id)
    messages = await db.execute(
        select(ChatMessage, handoff.scalar_subquery())
        .where(ChatMessage.thread_id == thread.id)
        .order_by(ChatMessage.created_at, ChatMessage.id)
    )
    rows = messages.all()
    citations = await citations_of(db, [message.id for message, _ in rows])
    return [
        MessageOut.model_validate(message).model_copy(
            update={"citations": citations[message.id], "handoff": status}
        )
        for message, status in rows
    ]


async def citations_of(
    db: AsyncSession, message_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[CitationOut]]:
    rows = await db.execute(
        select(Citation, Lesson.title)
        .join(Lesson, Lesson.id == Citation.lesson_id)
        .where(Citation.message_id.in_(message_ids))
        .order_by(Citation.marker)
    )
    found: defaultdict[uuid.UUID, list[CitationOut]] = defaultdict(list)
    for citation, title in rows:
        found[citation.message_id].append(
            CitationOut(
                marker=citation.marker,
                lesson_id=citation.lesson_id,
                lesson_title=title,
                quote=citation.quote,
                heading_path=citation.heading_path,
                page_from=citation.page_from,
                page_to=citation.page_to,
            )
        )
    return found


async def ask(db: AsyncSession, user: User, thread: Thread, data: QuestionIn) -> Question:
    """Saves the question and an empty answer. Both exist before the model starts."""
    # One question at a time in a conversation: the second waits here and sees the first.
    await db.execute(select(Thread.id).where(Thread.id == thread.id).with_for_update())
    of_thread = select(ChatMessage).where(ChatMessage.thread_id == thread.id)
    if await db.scalar(
        select(of_thread.where(ChatMessage.client_message_id == data.client_message_id).exists())
    ):
        raise AppError(409, "already_sent", "Этот вопрос уже отправлен")
    if await db.scalar(
        select(
            of_thread.where(
                ChatMessage.status == MessageStatus.STREAMING,
                ChatMessage.created_at > func.now() - STREAMING_TOO_LONG,
            ).exists()
        )
    ):
        raise AppError(409, "still_answering", "Дождитесь ответа на предыдущий вопрос")

    history = await _history(db, thread)
    question = ChatMessage(
        thread_id=thread.id,
        author=Author.STUDENT,
        content=data.text,
        client_message_id=data.client_message_id,
    )
    db.add(question)
    await db.flush()
    answer = ChatMessage(
        thread_id=thread.id,
        author=Author.ASSISTANT,
        status=MessageStatus.STREAMING,
        reply_to_id=question.id,
    )
    db.add(answer)
    await db.commit()
    return Question(
        id=question.id,
        answer_id=answer.id,
        course_id=thread.course_id,
        student_id=user.id,
        text=data.text,
        history=history,
    )


async def _history(db: AsyncSession, thread: Thread) -> list[Exchange]:
    """Answers with links only. What was refused or cut off would confuse the model."""
    question = aliased(ChatMessage)
    rows = await db.execute(
        select(question.content, ChatMessage.content)
        .join(question, question.id == ChatMessage.reply_to_id)
        .where(
            ChatMessage.thread_id == thread.id,
            ChatMessage.author == Author.ASSISTANT,
            ChatMessage.status == MessageStatus.COMPLETE,
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(HISTORY)
    )
    return [Exchange(asked, answered) for asked, answered in reversed(rows.all())]


async def ask_teacher(db: AsyncSession, user: User, question_id: uuid.UUID) -> None:
    """The student is not happy with the answer. A second click changes nothing."""
    threads = threads_of(user).with_only_columns(Thread.id)
    row = (
        await db.execute(
            select(ChatMessage.id, Thread.course_id)
            .join(Thread, Thread.id == ChatMessage.thread_id)
            .where(
                ChatMessage.id == question_id,
                ChatMessage.author == Author.STUDENT,
                ChatMessage.thread_id.in_(threads),
            )
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    await db.execute(
        insert(Handoff)
        .values(
            question_id=row.id,
            course_id=row.course_id,
            student_id=user.id,
            reason=Reason.STUDENT_ASKED,
        )
        .on_conflict_do_nothing()
    )
    await db.commit()


async def list_handoffs(
    db: AsyncSession, user: User, status: HandoffStatus
) -> tuple[list[HandoffOut], int]:
    question, curator, teacher = (aliased(ChatMessage) for _ in range(3))
    rows = await db.execute(
        handoffs_of(user)
        .add_columns(
            question.content, curator.content, teacher.content, Course.title, User.full_name
        )
        .join(question, question.id == Handoff.question_id)
        .join(Course, Course.id == Handoff.course_id)
        .join(User, User.id == Handoff.student_id)
        .outerjoin(teacher, teacher.id == Handoff.answer_id)
        .outerjoin(
            curator,
            (curator.reply_to_id == question.id)
            & (curator.author == Author.ASSISTANT)
            # A refusal says nothing new to the teacher.
            & (curator.status == MessageStatus.COMPLETE),
        )
        .where(Handoff.status == status)
        # Who has waited longer comes first. For finished ones the latest is more useful.
        .order_by(
            Handoff.created_at
            if status == HandoffStatus.OPEN
            else Handoff.closed_at.desc().nulls_last(),
            Handoff.id,
        )
        .limit(PAGE)
    )
    items = [
        HandoffOut(
            id=handoff.id,
            status=handoff.status,
            reason=handoff.reason,
            created_at=handoff.created_at,
            course_id=handoff.course_id,
            course_title=course,
            student_name=student,
            question=asked,
            curator_answer=answered,
            teacher_answer=replied,
        )
        for handoff, asked, answered, replied, course, student in rows
    ]
    waiting = handoffs_of(user).where(Handoff.status == HandoffStatus.OPEN)
    return items, await db.scalar(select(func.count()).select_from(waiting.subquery())) or 0


async def answer_handoff(db: AsyncSession, user: User, handoff_id: uuid.UUID, text: str) -> Handoff:
    handoff = await _open_handoff(db, user, handoff_id)
    thread_id = select(ChatMessage.thread_id).where(ChatMessage.id == handoff.question_id)
    answer = ChatMessage(
        thread_id=await db.scalar(thread_id),
        author=Author.TEACHER,
        content=text,
        reply_to_id=handoff.question_id,
    )
    db.add(answer)
    await db.flush()
    handoff.answer_id = answer.id
    course = await db.get_one(Course, handoff.course_id)
    question = await db.get_one(ChatMessage, handoff.question_id)
    await notify(
        db,
        handoff.student_id,
        Kind.TEACHER_ANSWER,
        dedupe_key=f"{Kind.TEACHER_ANSWER}:{handoff.id}",
        payload={
            "course": course.title,
            "question": question.content,
            "answer": text,
            "path": f"/courses/{course.id}/chat?thread={question.thread_id}",
        },
    )
    _close(handoff, user, HandoffStatus.ANSWERED)
    await db.commit()
    return handoff


async def close_handoff(db: AsyncSession, user: User, handoff_id: uuid.UUID) -> None:
    """For questions that need no answer."""
    _close(await _open_handoff(db, user, handoff_id), user, HandoffStatus.CLOSED)
    await db.commit()


async def _open_handoff(db: AsyncSession, user: User, handoff_id: uuid.UUID) -> Handoff:
    # The lock keeps two teachers from answering the same question.
    query = handoffs_of(user).where(Handoff.id == handoff_id).with_for_update()
    handoff: Handoff | None = await db.scalar(query)
    if handoff is None:
        raise not_found()
    if handoff.status != HandoffStatus.OPEN:
        raise AppError(409, "already_closed", "На этот вопрос уже ответили")
    return handoff


def _close(handoff: Handoff, user: User, status: HandoffStatus) -> None:
    handoff.status, handoff.closed_by, handoff.closed_at = status, user.id, func.now()


async def recover_streaming(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Answers that were being written when the server stopped."""
    async with sessions() as db:
        found = await db.scalars(
            update(ChatMessage)
            .where(
                ChatMessage.status == MessageStatus.STREAMING,
                ChatMessage.created_at < func.now() - STREAMING_TOO_LONG,
            )
            .values(status=MessageStatus.INTERRUPTED)
            .returning(ChatMessage.id)
        )
        count = len(found.all())
        await db.commit()
    return count
