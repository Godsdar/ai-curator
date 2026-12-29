"""Numbers for the teacher: each question is counted once, other courses not at all."""

from datetime import timedelta

import httpx
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.schemas import HomeworkStats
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
from app.courses.models import LessonProgress, enrollments
from app.homework.models import (
    CriterionRow,
    Review,
    ReviewDraft,
    ReviewDraftItem,
    ReviewItem,
    Submission,
    WorkStatus,
)
from tests.conftest import Login, MakeUser
from tests.school import Class, criterion_id, make_class


async def ask(
    db: AsyncSession,
    school: Class,
    status: MessageStatus,
    reason: Reason | None = None,
    *,
    days_ago: int = 0,
    answered_after: int | None = None,
) -> None:
    """One question with an answer of the curator, and what the teacher did with it."""
    asked = func.now() - timedelta(days=days_ago)
    question = ChatMessage(
        thread_id=school.ids["thread_id"], author=Author.STUDENT, content="?", created_at=asked
    )
    db.add(question)
    await db.flush()
    answer = ChatMessage(
        thread_id=school.ids["thread_id"],
        author=Author.ASSISTANT,
        status=status,
        reply_to_id=question.id,
        created_at=asked,
    )
    db.add(answer)
    await db.flush()
    if status == MessageStatus.COMPLETE:
        for marker in (1, 2):
            db.add(
                Citation(
                    message_id=answer.id,
                    marker=marker,
                    lesson_id=school.lesson.id,
                    quote="",
                    heading_path=[],
                )
            )
    if reason:
        handoff = Handoff(
            question_id=question.id,
            course_id=school.course.id,
            student_id=school.student_id,
            reason=reason,
            created_at=asked,
        )
        if answered_after is not None:
            handoff.status = HandoffStatus.ANSWERED
            handoff.closed_at = asked + timedelta(minutes=answered_after)
        db.add(handoff)
    await db.commit()


async def submit(
    db: AsyncSession,
    school: Class,
    name: str,
    *,
    draft: int | None = None,
    review: int | None = None,
    seen: bool = True,
    days_ago: int = 0,
) -> None:
    """One work: the score of the model and, three hours later, the score of the teacher."""
    submitted = func.now() - timedelta(days=days_ago)
    criterion = await db.get_one(CriterionRow, criterion_id(name))
    last = select(func.count()).where(Submission.assignment_id == criterion.assignment_id)
    work = Submission(
        assignment_id=criterion.assignment_id,
        student_id=school.student_id,
        attempt_no=(await db.scalar(last) or 0) + 1,
        text="Работа",
        status=WorkStatus.SUBMITTED if review is None else WorkStatus.PUBLISHED,
        submitted_at=submitted,
    )
    db.add(work)
    await db.flush()
    suggested = ReviewDraft(submission_id=work.id, injection_suspected=False)
    if draft is not None:
        db.add(suggested)
        await db.flush()
        item = {"criterion_id": criterion.id, "quote": "", "comment": ""}
        db.add(ReviewDraftItem(draft_id=suggested.id, score=draft, quote_found=False, **item))
    if review is not None:
        decision = Review(
            submission_id=work.id,
            draft_id=suggested.id if seen else None,
            summary="",
            published_at=submitted + timedelta(hours=3),
        )
        db.add(decision)
        await db.flush()
        db.add(ReviewItem(review_id=decision.id, score=review, **item))
    await db.commit()


async def get(client: httpx.AsyncClient, school: Class, days: int = 30) -> dict[str, object]:
    reply = await client.get(f"/api/courses/{school.course.id}/analytics?days={days}")
    assert reply.status_code == 200
    body: dict[str, object] = reply.json()
    return body


async def test_every_question_is_counted_once(
    db: AsyncSession, make_user: MakeUser, login: Login
) -> None:
    mine, other = await make_class(db, make_user, "a"), await make_class(db, make_user, "b")
    await db.execute(delete(Handoff))
    await db.execute(delete(Thread).where(Thread.id == other.ids["thread_id"]))
    await db.execute(delete(ChatMessage))
    await db.commit()
    done, refused = MessageStatus.COMPLETE, MessageStatus.REFUSED
    await ask(db, mine, done)
    await ask(db, mine, done)
    await ask(db, mine, done, Reason.STUDENT_ASKED, answered_after=10)
    await ask(db, mine, refused, Reason.NO_ANSWER, answered_after=50)
    await ask(db, mine, refused, Reason.NO_ANSWER)
    await ask(db, mine, MessageStatus.FAILED)
    await ask(db, mine, refused, Reason.NO_MATERIAL, days_ago=40)

    client = await login(mine.teacher)
    expected = {
        "total": 6,
        "students": 1,
        "by_curator": 2,
        "handed_over": {"student_asked": 1, "no_answer": 2},
        "unanswered": 1,
        # The old one is outside the period, but it still waits.
        "waiting": 2,
        "teacher_median_minutes": 30,
    }
    assert (await get(client, mine))["questions"] == expected
    longer = (await get(client, mine, days=60))["questions"]
    assert longer["total"] == 7  # type: ignore[index]

    # "One of zero students" would look like a mistake: only those still in the course count.
    await db.execute(delete(enrollments).where(enrollments.c.user_id == mine.student_id))
    await db.commit()
    result = await get(client, mine)
    assert (result["students"], result["questions"]) == (0, expected | {"students": 0})

    # Nothing of this is in the other course.
    empty = await get(await login(other.teacher), other)
    assert empty["questions"] == {
        "total": 0,
        "students": 0,
        "by_curator": 0,
        "handed_over": {},
        "unanswered": 0,
        "waiting": 0,
        "teacher_median_minutes": None,
    }


async def test_lessons_show_progress_and_use(
    db: AsyncSession, make_user: MakeUser, login: Login
) -> None:
    mine = await make_class(db, make_user, "a")
    left = await make_class(db, make_user, "b")
    for student in (mine.student_id, left.student_id):
        await db.execute(insert(LessonProgress).values(user_id=student, lesson_id=mine.lesson.id))
    await ask(db, mine, MessageStatus.COMPLETE)
    client = await login(mine.teacher)
    expected = {
        "id": str(mine.lesson.id),
        "position": 1,
        "title": "Урок a",
        # The second student is not in this course any more.
        "completed": 1,
        # Two links of one answer are one use.
        "cited": 1,
    }
    result = await get(client, mine)
    assert (result["students"], result["lessons"]) == (1, [expected])

    await db.execute(insert(enrollments).values(course_id=mine.course.id, user_id=left.student_id))
    await db.commit()
    result = await get(client, mine)
    assert result["students"] == 2
    assert result["lessons"] == [expected | {"completed": 2}]

    # A draft is not a part of the course yet.
    await db.execute(update(type(mine.lesson)).values(is_published=False))
    await db.commit()
    assert (await get(client, mine))["lessons"] == []


async def test_homework_shows_how_far_the_teacher_moved_from_the_draft(
    db: AsyncSession, make_user: MakeUser, login: Login
) -> None:
    mine, other = await make_class(db, make_user, "a"), await make_class(db, make_user, "b")
    await db.execute(delete(Submission))
    await db.commit()
    await submit(db, mine, "a", draft=5, review=5)
    await submit(db, mine, "a", draft=5, review=3)
    await submit(db, mine, "a", draft=4, review=4, seen=False)
    await submit(db, mine, "a", draft=2)
    await submit(db, mine, "a", draft=1, review=5, days_ago=40)
    await submit(db, mine, "a", days_ago=40)

    result = await get(await login(mine.teacher), mine)
    assert result["homework"] == {
        "submitted": 4,
        "waiting": 2,
        "reviewed": 3,
        "without_draft": 1,
        "scores": 2,
        "scores_kept": 1,
        # Two points of five in one of the two.
        "mean_correction_percent": 20,
        "median_minutes": 180,
    }
    empty = (await get(await login(other.teacher), other))["homework"]
    assert empty == dict.fromkeys(HomeworkStats.model_fields, 0) | {
        "mean_correction_percent": None,
        "median_minutes": None,
    }
