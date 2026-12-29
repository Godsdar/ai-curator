"""Courses, lessons, enrolment and progress."""

import asyncio
import uuid

from sqlalchemy import Table, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import hash_password, new_password
from app.core.errors import AppError, not_found
from app.courses.access import courses_of, lessons_of
from app.courses.models import Course, Lesson, LessonProgress, course_teachers, enrollments
from app.courses.schemas import (
    CourseCreate,
    CourseDetails,
    CourseOut,
    CourseUpdate,
    LessonBrief,
    LessonCreate,
    LessonOut,
    LessonUpdate,
    NewAccount,
    NewStudent,
    Person,
    StudentsAdded,
)
from app.users.models import Role, User

MEMBERS: dict[Role, Table] = {Role.TEACHER: course_teachers, Role.STUDENT: enrollments}


async def get_course(db: AsyncSession, user: User, course_id: uuid.UUID) -> Course:
    course: Course | None = await db.scalar(courses_of(user).where(Course.id == course_id))
    if course is None:
        raise not_found()
    return course


async def get_lesson(db: AsyncSession, user: User, lesson_id: uuid.UUID) -> Lesson:
    lesson: Lesson | None = await db.scalar(lessons_of(user).where(Lesson.id == lesson_id))
    if lesson is None:
        raise not_found()
    return lesson


async def list_courses(db: AsyncSession, user: User) -> list[Course]:
    return list(await db.scalars(courses_of(user).order_by(Course.title, Course.id)))


async def describe_course(db: AsyncSession, user: User, course: Course) -> CourseDetails:
    lessons = await db.scalars(
        lessons_of(user).where(Lesson.course_id == course.id).order_by(Lesson.position)
    )
    done = set(
        await db.scalars(
            select(LessonProgress.lesson_id)
            .join(Lesson)
            .where(LessonProgress.user_id == user.id, Lesson.course_id == course.id)
        )
    )
    briefs = [
        LessonBrief.model_validate(lesson).model_copy(update={"completed": lesson.id in done})
        for lesson in lessons
    ]
    return CourseDetails(**CourseOut.model_validate(course).model_dump(), lessons=briefs)


async def create_course(db: AsyncSession, data: CourseCreate, *, is_demo: bool = False) -> Course:
    course = Course(**data.model_dump(), is_published=False, is_demo=is_demo)
    db.add(course)
    await db.flush()
    return course


async def update_course(
    db: AsyncSession, user: User, course_id: uuid.UUID, data: CourseUpdate
) -> Course:
    course = await get_course(db, user, course_id)
    for name, value in data.model_dump(exclude_unset=True).items():
        setattr(course, name, value)
    await db.flush()
    return course


async def list_members(db: AsyncSession, course_id: uuid.UUID, role: Role) -> list[User]:
    members = MEMBERS[role]
    query = (
        select(User)
        .join(members, members.c.user_id == User.id)
        # A person whose role has changed keeps the row but not the access, so is not shown.
        .where(members.c.course_id == course_id, User.role == role)
        .order_by(User.full_name, User.id)
    )
    return list(await db.scalars(query))


async def add_member(
    db: AsyncSession, course_id: uuid.UUID, user_id: uuid.UUID, role: Role
) -> None:
    person = await db.get(User, user_id)
    if person is None:
        raise not_found()
    if person.role != role:
        raise AppError(409, "wrong_role", "У этого человека другая роль")
    # Adding someone twice is not an error: the result is the same.
    await db.execute(
        insert(MEMBERS[role]).values(course_id=course_id, user_id=user_id).on_conflict_do_nothing()
    )


async def add_students(
    db: AsyncSession, course_id: uuid.UUID, people: list[NewStudent]
) -> StudentsAdded:
    """Creates accounts for those who have none and enrolls everybody. Safe to repeat."""
    names: dict[str, str] = {}
    for person in people:
        names.setdefault(person.email, person.full_name)
    known = set(await db.scalars(select(User.email).where(User.email.in_(names))))
    # In one order, otherwise two lists sent at once could wait for each other forever.
    passwords = {email: new_password() for email in sorted(names) if email not in known}
    hashes = await asyncio.gather(*(hash_password(password) for password in passwords.values()))
    created: set[str] = set()
    if passwords:
        rows = [
            {
                "email": email,
                "full_name": names[email],
                "role": Role.STUDENT,
                "password_hash": password_hash,
                "is_active": True,
                "is_demo": False,
            }
            for email, password_hash in zip(passwords, hashes, strict=True)
        ]
        # Somebody else could have created an account while the passwords were being hashed.
        query = insert(User).values(rows).on_conflict_do_nothing().returning(User.email)
        created = set(await db.scalars(query))
    users = {
        user.email: user for user in await db.scalars(select(User).where(User.email.in_(names)))
    }
    student_ids = sorted(user.id for user in users.values() if user.role == Role.STUDENT)
    if student_ids:
        await db.execute(
            insert(enrollments)
            .values([{"course_id": course_id, "user_id": user_id} for user_id in student_ids])
            .on_conflict_do_nothing()
        )
    old = [users[email] for email in names if email not in created]
    return StudentsAdded(
        created=[
            NewAccount(email=email, full_name=names[email], password=passwords[email])
            for email in names
            if email in created
        ],
        enrolled=[Person.model_validate(user) for user in old if user.role == Role.STUDENT],
        refused=[Person.model_validate(user) for user in old if user.role != Role.STUDENT],
    )


async def remove_member(
    db: AsyncSession, course_id: uuid.UUID, user_id: uuid.UUID, role: Role
) -> None:
    members = MEMBERS[role]
    await db.execute(
        delete(members).where(members.c.course_id == course_id, members.c.user_id == user_id)
    )


async def create_lesson(
    db: AsyncSession, user: User, course_id: uuid.UUID, data: LessonCreate
) -> Lesson:
    course = await get_course(db, user, course_id)
    # Without the lock two lessons added at once would get the same number.
    await db.execute(select(Course.id).where(Course.id == course.id).with_for_update())
    last = await db.scalar(select(func.max(Lesson.position)).where(Lesson.course_id == course.id))
    lesson = Lesson(
        **data.model_dump(), course_id=course.id, position=(last or 0) + 1, is_published=False
    )
    db.add(lesson)
    await db.flush()
    return lesson


async def update_lesson(
    db: AsyncSession, user: User, lesson_id: uuid.UUID, data: LessonUpdate
) -> Lesson:
    lesson = await get_lesson(db, user, lesson_id)
    for name, value in data.model_dump(exclude_unset=True).items():
        setattr(lesson, name, value)
    await db.flush()
    return lesson


async def describe_lesson(db: AsyncSession, user: User, lesson: Lesson) -> LessonOut:
    course = await get_course(db, user, lesson.course_id)
    done = await db.get(LessonProgress, (user.id, lesson.id)) is not None
    brief = LessonBrief.model_validate(lesson).model_dump() | {"completed": done}
    return LessonOut(
        **brief, course_id=course.id, course_title=course.title, body_md=lesson.body_md
    )


async def set_progress(
    db: AsyncSession, user: User, lesson_id: uuid.UUID, *, completed: bool
) -> None:
    lesson = await get_lesson(db, user, lesson_id)
    mark = {"user_id": user.id, "lesson_id": lesson.id}
    if completed:
        # A second click keeps the date of the first.
        await db.execute(insert(LessonProgress).values(mark).on_conflict_do_nothing())
    else:
        await db.execute(
            delete(LessonProgress).where(
                LessonProgress.user_id == user.id, LessonProgress.lesson_id == lesson.id
            )
        )
