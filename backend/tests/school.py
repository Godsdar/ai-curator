"""A small school for the tests about courses: two courses that must not see each other."""

import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat.models import Author, ChatMessage, Handoff, Reason, Thread
from app.courses.models import Course, Lesson, course_teachers, enrollments
from app.homework.models import Assignment, CriterionRow, Submission
from app.materials.models import Chunk, Kind, Material, Status
from app.users.models import Role
from mocks.ollama import embed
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
    # Values for the addresses of all routes: /api/lessons/{lesson_id}.
    ids: dict[str, uuid.UUID]


def criterion_id(name: str) -> uuid.UUID:
    """Known in advance: a review names every criterion in its body."""
    return uuid.uuid5(uuid.NAMESPACE_OID, name)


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
    thread = Thread(course_id=course.id, student_id=student.id)
    db.add_all([material, thread])
    await db.flush()
    question = ChatMessage(
        thread_id=thread.id,
        author=Author.STUDENT,
        content=f"Вопрос {name}",
        client_message_id=uuid.uuid4(),
    )
    db.add(question)
    await db.flush()
    handoff = Handoff(
        question_id=question.id,
        course_id=course.id,
        student_id=student.id,
        reason=Reason.STUDENT_ASKED,
    )
    db.add(handoff)
    # One assignment without works, and another with a work that waits for a review.
    assignment, submitted = (
        Assignment(
            lesson_id=lesson.id,
            title=f"Задание {name}",
            instructions_md="Опишите индекс.",
            max_attempts=2,
            is_published=True,
        )
        for _ in range(2)
    )
    db.add_all([assignment, submitted])
    await db.flush()
    submission = Submission(
        assignment_id=submitted.id, student_id=student.id, attempt_no=1, text=f"Работа {name}"
    )
    db.add_all(
        [
            CriterionRow(
                assignment_id=assignment.id, position=1, title="Смысл", description="", max_score=5
            ),
            CriterionRow(
                id=criterion_id(name),
                assignment_id=submitted.id,
                position=1,
                title="Смысл",
                description="",
                max_score=5,
            ),
            submission,
        ]
    )
    await db.commit()
    ids = {
        "course_id": course.id,
        "lesson_id": lesson.id,
        "material_id": material.id,
        "thread_id": thread.id,
        "question_id": question.id,
        "handoff_id": handoff.id,
        "assignment_id": assignment.id,
        "submission_id": submission.id,
    }
    return Class(course, lesson, material, teacher.email, student.email, student.id, ids)


async def upload(
    client: httpx.AsyncClient, lesson: Lesson, name: str, body: bytes
) -> httpx.Response:
    disposition = f"attachment; filename*=UTF-8''{quote(name)}"
    return await client.post(
        f"/api/lessons/{lesson.id}/materials",
        content=body,
        headers={"Content-Disposition": disposition},
    )


async def add_material(
    db: AsyncSession, lesson: Lesson, *texts: str, heading: str = "Раздел"
) -> Material:
    material = Material(
        course_id=lesson.course_id,
        lesson_id=lesson.id,
        original_name="m.md",
        kind=Kind.MARKDOWN,
        size_bytes=1,
        sha256=uuid.uuid4().bytes * 2,
        storage_key=uuid.uuid4().hex,
        status=Status.READY,
    )
    db.add(material)
    await db.flush()
    db.add_all(
        Chunk(
            material_id=material.id,
            lesson_id=lesson.id,
            course_id=lesson.course_id,
            ordinal=number,
            text=text,
            heading_path=[heading],
            embedding=embed(text),
            embedding_model="bge-m3",
        )
        for number, text in enumerate(texts, 1)
    )
    await db.commit()
    return material
