"""What teachers and students do with homework. The draft itself is made in drafting.py."""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Row, Select, delete, exists, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, not_found
from app.courses.access import courses_of, lessons_of
from app.courses.models import Course, Lesson
from app.courses.service import get_lesson
from app.homework.models import (
    Assignment,
    CriterionRow,
    Review,
    ReviewDraft,
    ReviewDraftItem,
    ReviewItem,
    Submission,
    WorkStatus,
)
from app.homework.reviewing import has_quote
from app.homework.schemas import (
    AssignmentCreate,
    AssignmentOut,
    AssignmentUpdate,
    CriterionIn,
    CriterionOut,
    DraftItemOut,
    DraftOut,
    MyAssignment,
    MySubmission,
    MySubmissionDetails,
    Queue,
    QueueItem,
    Result,
    ResultItem,
    ReviewDetails,
    ReviewIn,
    StudentStatus,
)
from app.messaging.outbox import add_event
from app.messaging.topics import REVIEW_HOMEWORK
from app.notifications.models import Kind
from app.notifications.service import notify
from app.users.models import Role, User

PAGE = 100


def assignments_of(user: User) -> Select[Assignment]:
    query = select(Assignment).where(
        Assignment.lesson_id.in_(lessons_of(user).with_only_columns(Lesson.id))
    )
    if user.role != Role.STUDENT:
        return query
    # A hidden assignment takes no new works, but whoever has submitted one waits for the result.
    own = exists().where(
        Submission.assignment_id == Assignment.id, Submission.student_id == user.id
    )
    return query.where(or_(Assignment.is_published, own))


def submissions_of(user: User) -> Select[Submission, Assignment, Lesson, Course]:
    """Students see their own works while they are enrolled, teachers those of their courses."""
    own = courses_of(user).with_only_columns(Course.id)
    query = (
        select(Submission, Assignment, Lesson, Course)
        .join(Assignment, Assignment.id == Submission.assignment_id)
        .join(Lesson, Lesson.id == Assignment.lesson_id)
        .join(Course, Course.id == Lesson.course_id)
        .where(Course.id.in_(own))
    )
    match user.role:
        case Role.STUDENT:
            return query.where(Submission.student_id == user.id)
        case Role.TEACHER | Role.ADMIN:
            return query
        case _:
            return query.where(false())


# Assignments.


async def list_assignments(
    db: AsyncSession, user: User, lesson_id: uuid.UUID
) -> list[AssignmentOut]:
    lesson = await get_lesson(db, user, lesson_id)
    rows = await db.scalars(
        assignments_of(user)
        .where(Assignment.lesson_id == lesson.id)
        .order_by(Assignment.created_at, Assignment.id)
    )
    return await _describe(db, user, rows.all())


async def get_assignment(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, *, lock: bool = False
) -> Assignment:
    query = assignments_of(user).where(Assignment.id == assignment_id)
    if lock:
        query = query.with_for_update()
    assignment: Assignment | None = await db.scalar(query)
    if assignment is None:
        raise not_found()
    return assignment


async def get_my_assignment(db: AsyncSession, user: User, assignment_id: uuid.UUID) -> MyAssignment:
    [assignment] = await _describe(db, user, [await get_assignment(db, user, assignment_id)])
    submissions = await list_my_submissions(db, user, assignment_id=assignment_id)
    return MyAssignment(**assignment.model_dump(), submissions=submissions)


async def create_assignment(
    db: AsyncSession, user: User, lesson_id: uuid.UUID, data: AssignmentCreate
) -> AssignmentOut:
    lesson = await get_lesson(db, user, lesson_id)
    assignment = Assignment(**data.model_dump(exclude={"criteria"}), lesson_id=lesson.id)
    db.add(assignment)
    await db.flush()
    _add_criteria(db, assignment, data.criteria)
    await db.commit()
    [described] = await _describe(db, user, [assignment])
    return described


async def update_assignment(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, data: AssignmentUpdate
) -> AssignmentOut:
    # The lock: a work submitted at this moment must not end up with other criteria.
    assignment = await get_assignment(db, user, assignment_id, lock=True)
    if data.criteria is not None:
        await _replace_criteria(db, user, assignment, data.criteria)
    for name, value in data.model_dump(exclude_unset=True, exclude={"criteria"}).items():
        setattr(assignment, name, value)
    await db.commit()
    [described] = await _describe(db, user, [assignment])
    return described


async def _replace_criteria(
    db: AsyncSession, user: User, assignment: Assignment, criteria: list[CriterionIn]
) -> None:
    [current] = await _describe(db, user, [assignment])
    if [c.model_dump() for c in criteria] == [
        c.model_dump(exclude={"id"}) for c in current.criteria
    ]:
        # The page always sends the whole form.
        return
    if current.criteria_locked:
        message = "Критерии уже нельзя менять: по ним сданы работы"
        raise AppError(409, "criteria_locked", message)
    await db.execute(delete(CriterionRow).where(CriterionRow.assignment_id == assignment.id))
    _add_criteria(db, assignment, criteria)


def _add_criteria(db: AsyncSession, assignment: Assignment, criteria: list[CriterionIn]) -> None:
    db.add_all(
        CriterionRow(assignment_id=assignment.id, position=position, **criterion.model_dump())
        for position, criterion in enumerate(criteria, 1)
    )


async def _describe(
    db: AsyncSession, user: User, assignments: Sequence[Assignment]
) -> list[AssignmentOut]:
    ids = [assignment.id for assignment in assignments]
    criteria = await criteria_of(db, ids)
    locked: set[uuid.UUID] = set()
    if user.role != Role.STUDENT:
        locked = set(
            await db.scalars(
                select(Submission.assignment_id).where(Submission.assignment_id.in_(ids)).distinct()
            )
        )
    return [
        AssignmentOut.model_validate(assignment).model_copy(
            update={
                "criteria": [CriterionOut.model_validate(c) for c in criteria[assignment.id]],
                "criteria_locked": assignment.id in locked,
            }
        )
        for assignment in assignments
    ]


async def criteria_of(
    db: AsyncSession, assignment_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[CriterionRow]]:
    rows = await db.scalars(
        select(CriterionRow)
        .where(CriterionRow.assignment_id.in_(assignment_ids))
        .order_by(CriterionRow.position)
    )
    found: defaultdict[uuid.UUID, list[CriterionRow]] = defaultdict(list)
    for row in rows:
        found[row.assignment_id].append(row)
    return found


# Works of students.


async def submit(db: AsyncSession, user: User, assignment_id: uuid.UUID, text: str) -> MySubmission:
    """One attempt at a time. A double click gets a refusal, not a second attempt."""
    # The lock makes simultaneous requests wait, and each sees what the one before has saved.
    assignment = await get_assignment(db, user, assignment_id, lock=True)
    if not assignment.is_published:
        raise AppError(409, "closed", "Преподаватель закрыл это задание")
    last = await db.scalar(
        select(Submission)
        .where(Submission.assignment_id == assignment.id, Submission.student_id == user.id)
        .order_by(Submission.attempt_no.desc())
        .limit(1)
    )
    if last and last.status != WorkStatus.PUBLISHED:
        raise AppError(409, "under_review", "Ваша работа уже отправлена и ждёт проверки")
    if last and last.attempt_no >= assignment.max_attempts:
        raise AppError(409, "no_attempts", "Попытки закончились")
    submission = Submission(
        assignment_id=assignment.id,
        student_id=user.id,
        attempt_no=last.attempt_no + 1 if last else 1,
        text=text,
        status=WorkStatus.SUBMITTED,
    )
    db.add(submission)
    await db.flush()
    add_event(db, REVIEW_HOMEWORK, {"submission_id": str(submission.id)})
    await db.commit()
    return _mine(submission, assignment)


async def list_my_submissions(
    db: AsyncSession, user: User, *, assignment_id: uuid.UUID | None = None
) -> list[MySubmission]:
    query = submissions_of(user).order_by(Submission.submitted_at.desc(), Submission.id)
    if assignment_id:
        query = query.where(Submission.assignment_id == assignment_id)
    rows = await db.execute(query.limit(PAGE))
    return [_mine(submission, assignment) for submission, assignment, _, _ in rows]


async def get_my_submission(
    db: AsyncSession, user: User, submission_id: uuid.UUID
) -> MySubmissionDetails:
    submission, assignment, _, _ = await _get_submission(db, user, submission_id)
    return MySubmissionDetails(
        **_mine(submission, assignment).model_dump(),
        text=submission.text,
        result=await _result(db, submission),
    )


def _mine(submission: Submission, assignment: Assignment) -> MySubmission:
    is_published = submission.status == WorkStatus.PUBLISHED
    return MySubmission(
        id=submission.id,
        assignment_id=assignment.id,
        assignment_title=assignment.title,
        lesson_id=assignment.lesson_id,
        attempt_no=submission.attempt_no,
        submitted_at=submission.submitted_at,
        # Whether the model is still working is none of the student's business.
        status=StudentStatus.REVIEWED if is_published else StudentStatus.UNDER_REVIEW,
    )


async def _get_submission(
    db: AsyncSession, user: User, submission_id: uuid.UUID, *, lock: bool = False
) -> Row[Submission, Assignment, Lesson, Course]:
    query = submissions_of(user).where(Submission.id == submission_id)
    if lock:
        query = query.with_for_update(of=Submission)
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise not_found()
    return row


async def _result(db: AsyncSession, submission: Submission) -> Result | None:
    """The published review. Reads only what a teacher has confirmed, never the draft."""
    review = await db.scalar(select(Review).where(Review.submission_id == submission.id))
    if review is None:
        return None
    rows = await db.execute(
        select(ReviewItem, CriterionRow)
        .join(CriterionRow, CriterionRow.id == ReviewItem.criterion_id)
        .where(ReviewItem.review_id == review.id)
        .order_by(CriterionRow.position)
    )
    items = [
        ResultItem(
            title=criterion.title,
            max_score=criterion.max_score,
            score=item.score,
            quote=item.quote,
            comment=item.comment,
        )
        for item, criterion in rows
    ]
    return Result(
        summary=review.summary,
        published_at=review.published_at,
        total=sum(item.score for item in items),
        max_total=sum(item.max_score for item in items),
        items=items,
    )


# Reviews of teachers.


async def list_queue(db: AsyncSession, user: User) -> Queue:
    waiting = submissions_of(user).where(Submission.status != WorkStatus.PUBLISHED)
    rows = await db.execute(
        waiting.add_columns(User.full_name)
        .join(User, User.id == Submission.student_id)
        # Who has waited longer comes first.
        .order_by(Submission.submitted_at, Submission.id)
        .limit(PAGE)
    )
    ids = waiting.with_only_columns(Submission.id).subquery()
    return Queue(
        items=[QueueItem(**_queue_fields(*row)) for row in rows],
        waiting=await db.scalar(select(func.count()).select_from(ids)) or 0,
    )


def _queue_fields(
    submission: Submission, assignment: Assignment, lesson: Lesson, course: Course, student: str
) -> dict[str, Any]:
    return {
        "submission_id": submission.id,
        "course_title": course.title,
        "lesson_title": lesson.title,
        "assignment_title": assignment.title,
        "student_name": student,
        "attempt_no": submission.attempt_no,
        "submitted_at": submission.submitted_at,
        "due_at": assignment.due_at,
        "status": submission.status,
    }


async def get_review(db: AsyncSession, user: User, submission_id: uuid.UUID) -> ReviewDetails:
    submission, assignment, lesson, course = await _get_submission(db, user, submission_id)
    student = await db.scalar(select(User.full_name).where(User.id == submission.student_id))
    criteria = await criteria_of(db, [assignment.id])
    return ReviewDetails(
        **_queue_fields(submission, assignment, lesson, course, student or ""),
        text=submission.text,
        instructions_md=assignment.instructions_md,
        criteria=[CriterionOut.model_validate(c) for c in criteria[assignment.id]],
        draft=await _draft(db, submission),
        result=await _result(db, submission),
    )


async def _draft(db: AsyncSession, submission: Submission) -> DraftOut | None:
    draft = await db.scalar(select(ReviewDraft).where(ReviewDraft.submission_id == submission.id))
    if draft is None:
        return None
    items = await db.scalars(
        select(ReviewDraftItem)
        .join(CriterionRow, CriterionRow.id == ReviewDraftItem.criterion_id)
        .where(ReviewDraftItem.draft_id == draft.id)
        .order_by(CriterionRow.position)
    )
    return DraftOut(
        id=draft.id,
        injection_suspected=draft.injection_suspected,
        items=[DraftItemOut.model_validate(item) for item in items],
    )


async def publish(
    db: AsyncSession, teacher: User, submission_id: uuid.UUID, data: ReviewIn
) -> ReviewDetails:
    """The only place where a student's result appears.

    A teacher does not have to wait for the draft, so any unpublished work is accepted.
    """
    # The lock keeps two teachers from publishing at once, and a late draft from being saved.
    submission, assignment, lesson, course = await _get_submission(
        db, teacher, submission_id, lock=True
    )
    if submission.status == WorkStatus.PUBLISHED:
        raise AppError(409, "already_published", "Эту работу уже проверили. Обновите страницу")
    criteria = (await criteria_of(db, [assignment.id]))[assignment.id]
    _check_review(submission, criteria, data)
    if data.draft_id is not None:
        draft = await db.get(ReviewDraft, data.draft_id)
        if draft is None or draft.submission_id != submission.id:
            raise AppError(409, "another_draft", "Черновик изменился. Обновите страницу")

    review = Review(
        submission_id=submission.id,
        teacher_id=teacher.id,
        draft_id=data.draft_id,
        summary=data.summary,
    )
    db.add(review)
    await db.flush()
    db.add_all(ReviewItem(review_id=review.id, **item.model_dump()) for item in data.items)
    submission.status, submission.error_code = WorkStatus.PUBLISHED, None
    submission.status_changed_at = func.now()
    await notify(
        db,
        submission.student_id,
        Kind.REVIEW_PUBLISHED,
        dedupe_key=f"{Kind.REVIEW_PUBLISHED}:{submission.id}",
        payload={
            "course": course.title,
            "assignment": assignment.title,
            "path": f"/lessons/{lesson.id}",
        },
    )
    await db.commit()
    return await get_review(db, teacher, submission_id)


def _check_review(submission: Submission, criteria: Sequence[CriterionRow], data: ReviewIn) -> None:
    by_id = {criterion.id: criterion for criterion in criteria}
    if sorted(item.criterion_id for item in data.items) != sorted(by_id):
        raise AppError(422, "wrong_criteria", "Оцените каждый критерий один раз")
    for number, item in enumerate(data.items):
        limit = by_id[item.criterion_id].max_score
        if item.score > limit:
            message = f"Не больше {limit}"
            raise AppError(422, "score_too_high", message, field=f"items.{number}.score")
        # The student will read it as their own words, so it has to be true.
        if item.quote and not has_quote(submission.text, item.quote):
            message = "Такого места в работе нет. Исправьте цитату или уберите её"
            raise AppError(422, "quote_not_found", message, field=f"items.{number}.quote")
