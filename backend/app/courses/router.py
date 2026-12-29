import uuid

from fastapi import APIRouter, Response

from app.auth.deps import AdminUser, CurrentUser, StaffUser, StudentUser
from app.core.db import Db
from app.courses import service
from app.courses.schemas import (
    CourseCreate,
    CourseDetails,
    CourseList,
    CourseOut,
    CoursePeople,
    CourseUpdate,
    LessonCreate,
    LessonOut,
    LessonUpdate,
    Person,
    Progress,
    StudentsAdd,
    StudentsAdded,
)
from app.users.models import Role

router = APIRouter(prefix="/api", tags=["Courses"])


@router.get("/courses")
async def list_courses(user: CurrentUser, db: Db) -> CourseList:
    courses = await service.list_courses(db, user)
    return CourseList(items=[CourseOut.model_validate(c) for c in courses])


@router.post("/courses", status_code=201)
async def create_course(_: AdminUser, db: Db, data: CourseCreate) -> CourseOut:
    course = await service.create_course(db, data)
    await db.commit()
    return CourseOut.model_validate(course)


@router.get("/courses/{course_id}")
async def get_course(user: CurrentUser, db: Db, course_id: uuid.UUID) -> CourseDetails:
    course = await service.get_course(db, user, course_id)
    return await service.describe_course(db, user, course)


@router.patch("/courses/{course_id}")
async def update_course(
    admin: AdminUser, db: Db, course_id: uuid.UUID, data: CourseUpdate
) -> CourseOut:
    course = await service.update_course(db, admin, course_id, data)
    await db.commit()
    return CourseOut.model_validate(course)


@router.get("/courses/{course_id}/people")
async def list_people(admin: AdminUser, db: Db, course_id: uuid.UUID) -> CoursePeople:
    course = await service.get_course(db, admin, course_id)
    teachers = await service.list_members(db, course.id, Role.TEACHER)
    students = await service.list_members(db, course.id, Role.STUDENT)
    return CoursePeople(
        teachers=[Person.model_validate(p) for p in teachers],
        students=[Person.model_validate(p) for p in students],
    )


@router.put("/courses/{course_id}/teachers/{user_id}", status_code=204)
async def add_teacher(admin: AdminUser, db: Db, course_id: uuid.UUID, user_id: uuid.UUID) -> None:
    course = await service.get_course(db, admin, course_id)
    await service.add_member(db, course.id, user_id, Role.TEACHER)
    await db.commit()


@router.delete("/courses/{course_id}/teachers/{user_id}", status_code=204)
async def remove_teacher(
    admin: AdminUser, db: Db, course_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    course = await service.get_course(db, admin, course_id)
    await service.remove_member(db, course.id, user_id, Role.TEACHER)
    await db.commit()


@router.post("/courses/{course_id}/students")
async def add_students(
    admin: AdminUser, db: Db, response: Response, course_id: uuid.UUID, data: StudentsAdd
) -> StudentsAdded:
    course = await service.get_course(db, admin, course_id)
    added = await service.add_students(db, course.id, data.students)
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return added


@router.put("/courses/{course_id}/students/{user_id}", status_code=204)
async def add_student(admin: AdminUser, db: Db, course_id: uuid.UUID, user_id: uuid.UUID) -> None:
    course = await service.get_course(db, admin, course_id)
    await service.add_member(db, course.id, user_id, Role.STUDENT)
    await db.commit()


@router.delete("/courses/{course_id}/students/{user_id}", status_code=204)
async def remove_student(
    admin: AdminUser, db: Db, course_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    course = await service.get_course(db, admin, course_id)
    await service.remove_member(db, course.id, user_id, Role.STUDENT)
    await db.commit()


@router.post("/courses/{course_id}/lessons", status_code=201)
async def create_lesson(
    user: StaffUser, db: Db, course_id: uuid.UUID, data: LessonCreate
) -> LessonOut:
    lesson = await service.create_lesson(db, user, course_id, data)
    await db.commit()
    return await service.describe_lesson(db, user, lesson)


@router.get("/lessons/{lesson_id}")
async def get_lesson(user: CurrentUser, db: Db, lesson_id: uuid.UUID) -> LessonOut:
    lesson = await service.get_lesson(db, user, lesson_id)
    return await service.describe_lesson(db, user, lesson)


@router.patch("/lessons/{lesson_id}")
async def update_lesson(
    user: StaffUser, db: Db, lesson_id: uuid.UUID, data: LessonUpdate
) -> LessonOut:
    lesson = await service.update_lesson(db, user, lesson_id, data)
    await db.commit()
    return await service.describe_lesson(db, user, lesson)


@router.put("/lessons/{lesson_id}/progress", status_code=204)
async def set_progress(student: StudentUser, db: Db, lesson_id: uuid.UUID, data: Progress) -> None:
    await service.set_progress(db, student, lesson_id, completed=data.completed)
    await db.commit()
