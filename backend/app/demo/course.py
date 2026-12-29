"""The demo course. The school and the people are fictional, the facts about PostgreSQL are not."""

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.courses.models import Course, Lesson
from app.courses.schemas import CourseCreate
from app.courses.service import add_member, create_course
from app.demo.homework import seed_assignment
from app.materials.service import Upload, upload
from app.materials.storage import FileStorage
from app.users.models import Role, User

HERE = Path(__file__).parent
TITLE = "PostgreSQL для бэкенд-разработчиков"
DESCRIPTION = "Демокурс: запросы, индексы, транзакции и миграции. Школа и люди вымышлены."
# The name of the material. The text of the lesson has the same name and is always Markdown.
LESSONS = (
    ("Индексы: почему запрос стал быстрее", "1-indexes.md"),
    ("EXPLAIN: как прочитать план запроса", "2-explain.md"),
    ("Транзакции и уровни изоляции", "3-transactions.md"),
    ("Соединения таблиц и подзапросы", "4-joins.md"),
    ("Группировка и оконные функции", "5-aggregates.md"),
    ("Типы данных и ограничения", "6-types.md"),
    ("Версии строк и VACUUM", "7-vacuum.md"),
    ("JSONB и поиск по тексту", "8-jsonb.md"),
    ("Подключения и пул соединений", "9-connections.pdf"),
    ("Изменение схемы без остановки", "10-migrations.docx"),
)


async def seed_course(db: AsyncSession, storage: FileStorage, *, limit: int) -> bool:
    """Creates the course once. The second demo student is left out to show that it is hidden."""
    if await db.scalar(select(exists().where(Course.is_demo))):
        return False
    people = {user.email: user for user in await db.scalars(select(User).where(User.is_demo))}
    teacher = people["teacher@demo.example"]

    data = CourseCreate(title=TITLE, description=DESCRIPTION)
    course = await create_course(db, data, is_demo=True)
    course.is_published = True
    await add_member(db, course.id, teacher.id, Role.TEACHER)
    await add_member(db, course.id, people["student@demo.example"].id, Role.STUDENT)
    lessons = [
        Lesson(
            course_id=course.id,
            position=position,
            title=title,
            body_md=(HERE / "lessons" / file).with_suffix(".md").read_text(encoding="utf-8"),
            is_published=True,
        )
        for position, (title, file) in enumerate(LESSONS, 1)
    ]
    db.add_all(lessons)
    await db.commit()

    # The same way as in the application, so the files go through the queue too.
    for lesson, (_, file) in zip(lessons, LESSONS, strict=True):
        body = _stream((HERE / "materials" / file).read_bytes())
        await upload(db, storage, teacher, lesson.id, Upload(file, body), limit=limit)
    await seed_assignment(db, lessons[1].id)
    return True


async def _stream(content: bytes) -> AsyncIterator[bytes]:
    yield content
