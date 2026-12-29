"""A small school for the tests about courses: two courses that must not see each other."""

import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.courses.models import Course, Lesson, course_teachers, enrollments
from app.materials.models import Kind, Material, Status
from app.users.models import Role
from tests.conftest import MakeUser

FILES = Path(__file__).parent / "files"


@dataclass
class Class:
    """One course with its teacher and student. Their addresses are t{name}@ and s{name}@."""

    course: Course
    lesson: Lesson
    material: Material
    teacher: str
    student: str
    student_id: uuid.UUID


async def make_class(db: AsyncSession, make_user: MakeUser, name: str) -> Class:
    teacher = await make_user(Role.TEACHER, f"t{name}@demo.example")
    student = await make_user(Role.STUDENT, f"s{name}@demo.example")
    course = Course(title=f"Курс {name}", is_published=True)
    db.add(course)
    await db.flush()
    lesson = Lesson(course_id=course.id, position=1, title=f"Урок {name}", is_published=True)
    db.add(lesson)
    await db.execute(insert(course_teachers).values(course_id=course.id, user_id=teacher.id))
    await db.execute(insert(enrollments).values(course_id=course.id, user_id=student.id))
    await db.flush()
    material = Material(
        course_id=course.id,
        lesson_id=lesson.id,
        uploaded_by=teacher.id,
        original_name=f"{name}.md",
        kind=Kind.MARKDOWN,
        size_bytes=1,
        sha256=name.encode().ljust(32, b"\0"),
        storage_key=uuid.uuid4().hex,
        status=Status.FAILED,
        error_code="broken_file",
    )
    db.add(material)
    await db.commit()
    return Class(course, lesson, material, teacher.email, student.email, student.id)


async def upload(
    client: httpx.AsyncClient, lesson: Lesson, name: str, body: bytes
) -> httpx.Response:
    disposition = f"attachment; filename*=UTF-8''{quote(name)}"
    return await client.post(
        f"/api/lessons/{lesson.id}/materials",
        content=body,
        headers={"Content-Disposition": disposition},
    )
