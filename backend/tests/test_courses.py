import asyncio
import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.courses.models import Course, Lesson, LessonProgress
from app.users.models import Role, User
from tests.conftest import Login, MakeUser
from tests.school import make_class


async def test_admin_builds_a_course_and_people_get_in(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.ADMIN)
    teacher, student = await make_user(Role.TEACHER), await make_user(Role.STUDENT)
    admin = await login("admin@demo.example")
    created = await admin.post("/api/courses", json={"title": " Базы данных "})
    assert created.status_code == 201
    course = created.json()
    assert (course["title"], course["is_published"]) == ("Базы данных", False)
    url = f"/api/courses/{course['id']}"

    for _ in range(2):  # adding twice is not an error
        assert (await admin.put(f"{url}/teachers/{teacher.id}")).status_code == 204
        assert (await admin.put(f"{url}/students/{student.id}")).status_code == 204
    people = (await admin.get(f"{url}/people")).json()
    assert [p["id"] for p in people["teachers"]] == [str(teacher.id)]
    assert [p["id"] for p in people["students"]] == [str(student.id)]

    as_teacher = await login("teacher@demo.example")
    lesson = await as_teacher.post(f"{url}/lessons", json={"title": "Урок", "body_md": "Текст"})
    assert lesson.status_code == 201
    assert lesson.json()["position"] == 1

    # Drafts are for the staff. The student sees the course and the lesson after publication.
    as_student = await login("student@demo.example")
    lesson_url = f"/api/lessons/{lesson.json()['id']}"
    assert (await as_student.get("/api/courses")).json() == {"items": []}
    assert (await as_student.get(lesson_url)).status_code == 404
    await admin.patch(url, json={"is_published": True})
    assert (await as_student.get(url)).json()["lessons"] == []
    assert (await as_student.get(lesson_url)).status_code == 404
    await as_teacher.patch(lesson_url, json={"is_published": True})
    assert (await as_student.get(lesson_url)).json()["body_md"] == "Текст"

    await admin.delete(f"{url}/students/{student.id}")
    assert (await as_student.get(url)).status_code == 404
    await admin.delete(f"{url}/teachers/{teacher.id}")
    assert (await as_teacher.get(url)).status_code == 404


async def test_lists_contain_only_own_courses(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    mine = await make_class(db, make_user, "a")
    await make_class(db, make_user, "b")
    await make_user(Role.ADMIN)
    for email, expected in (
        (mine.teacher, ["Курс a"]),
        (mine.student, ["Курс a"]),
        ("admin@demo.example", ["Курс a", "Курс b"]),
    ):
        courses = (await (await login(email)).get("/api/courses")).json()["items"]
        assert [c["title"] for c in courses] == expected


async def test_only_people_with_the_right_role_are_added(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.ADMIN)
    student = await make_user(Role.STUDENT)
    admin = await login("admin@demo.example")
    course = (await admin.post("/api/courses", json={"title": "Курс"})).json()
    url = f"/api/courses/{course['id']}/teachers"
    refused = await admin.put(f"{url}/{student.id}")
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "wrong_role")
    assert (await admin.put(f"{url}/{uuid.uuid4()}")).status_code == 404


async def test_former_teacher_loses_access_with_the_role(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    mine = await make_class(db, make_user, "a")
    client = await login(mine.teacher)
    await db.execute(update(User).where(User.email == mine.teacher).values(role=Role.STUDENT))
    await db.commit()
    assert (await client.get(f"/api/courses/{mine.course.id}")).status_code == 404
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    people = (await admin.get(f"/api/courses/{mine.course.id}/people")).json()
    assert people["teachers"] == []


async def test_lessons_added_at_once_get_different_numbers(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    mine = await make_class(db, make_user, "a")
    client = await login(mine.teacher)
    url = f"/api/courses/{mine.course.id}/lessons"
    replies = await asyncio.gather(
        *(client.post(url, json={"title": f"Урок {n}"}) for n in range(5))
    )
    assert [r.status_code for r in replies] == [201] * 5
    numbers = await db.scalars(select(Lesson.position).order_by(Lesson.position))
    assert list(numbers) == [1, 2, 3, 4, 5, 6]


async def test_progress_belongs_to_one_student(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    mine = await make_class(db, make_user, "a")
    await make_user(Role.ADMIN)
    neighbour = await make_user(Role.STUDENT, "neighbour@demo.example")
    admin = await login("admin@demo.example")
    await admin.put(f"/api/courses/{mine.course.id}/students/{neighbour.id}")

    student, other = await login(mine.student), await login("neighbour@demo.example")
    url = f"/api/lessons/{mine.lesson.id}"
    for _ in range(2):
        assert (await student.put(f"{url}/progress", json={"completed": True})).status_code == 204
    assert len(list(await db.scalars(select(LessonProgress)))) == 1
    course = f"/api/courses/{mine.course.id}"
    assert (await student.get(course)).json()["lessons"][0]["completed"] is True
    assert (await student.get(url)).json()["completed"] is True
    assert (await other.get(course)).json()["lessons"][0]["completed"] is False

    await student.put(f"{url}/progress", json={"completed": False})
    assert (await student.get(url)).json()["completed"] is False


async def test_course_input_is_checked(login: Login, make_user: MakeUser, db: AsyncSession) -> None:
    mine = await make_class(db, make_user, "a")
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    for body in ({"title": " "}, {"title": "a\nb"}, {"title": "a", "is_demo": True}, {}):
        assert (await admin.post("/api/courses", json=body)).status_code == 422
    url = f"/api/courses/{mine.course.id}"
    for change in ({"title": None}, {"description": "\x00"}, {"description": "a" * 100_001}):
        assert (await admin.patch(url, json=change)).status_code == 422
    assert (await db.scalars(select(Course.title))).all() == ["Курс a"]


async def test_students_are_added_by_a_list(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    await make_user(Role.ADMIN)
    old, teacher = await make_user(Role.STUDENT), await make_user(Role.TEACHER)
    admin = await login("admin@demo.example")
    course = (await admin.post("/api/courses", json={"title": "Курс"})).json()
    url = f"/api/courses/{course['id']}/students"
    body = {
        "students": [
            {"email": "Anna@demo.example", "full_name": "Анна Демо"},
            {"email": "anna@demo.example", "full_name": "Анна Второй Раз"},
            {"email": old.email, "full_name": "Другое Имя"},
            {"email": teacher.email, "full_name": "Преподаватель"},
        ]
    }
    first = await admin.post(url, json=body)
    assert first.status_code == 200
    assert first.headers["Cache-Control"] == "no-store"
    added = first.json()
    assert [(a["email"], a["full_name"]) for a in added["created"]] == [
        ("anna@demo.example", "Анна Демо")
    ]
    assert [p["full_name"] for p in added["enrolled"]] == [old.full_name]
    assert [p["email"] for p in added["refused"]] == [teacher.email]
    # The shown password works, the old one was not touched.
    await login("anna@demo.example", added["created"][0]["password"])
    await login(old.email)

    again = (await admin.post(url, json=body)).json()
    assert again["created"] == []
    assert len(again["enrolled"]) == 2
    people = (await admin.get(f"/api/courses/{course['id']}/people")).json()
    assert {p["email"] for p in people["students"]} == {"anna@demo.example", old.email}
    assert people["teachers"] == []


async def test_the_same_list_sent_twice_at_once_makes_one_account(
    login: Login, make_user: MakeUser, db: AsyncSession
) -> None:
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    course = (await admin.post("/api/courses", json={"title": "Курс"})).json()
    people = [{"email": f"s{i}@demo.example", "full_name": f"Ученик {i}"} for i in range(5)]
    answers = await asyncio.gather(
        *(
            admin.post(f"/api/courses/{course['id']}/students", json={"students": order})
            for order in (people, people[::-1], people)
        )
    )
    assert [a.status_code for a in answers] == [200, 200, 200]
    created = [account for a in answers for account in a.json()["created"]]
    assert sorted(account["email"] for account in created) == [p["email"] for p in people]
    # Each shown password must be the one that was saved.
    for account in created:
        await login(account["email"], account["password"])


async def test_one_wrong_line_adds_nobody(login: Login, make_user: MakeUser) -> None:
    await make_user(Role.ADMIN)
    admin = await login("admin@demo.example")
    course = (await admin.post("/api/courses", json={"title": "Курс"})).json()
    url = f"/api/courses/{course['id']}/students"
    good, bad = {"email": "a@demo.example", "full_name": "А"}, {"email": "нет", "full_name": "Б"}
    refused = await admin.post(url, json={"students": [good, bad]})
    assert refused.status_code == 422
    assert (await admin.get(f"/api/courses/{course['id']}/people")).json()["students"] == []
    assert (await admin.post(url, json={"students": [good] * 201})).status_code == 422
