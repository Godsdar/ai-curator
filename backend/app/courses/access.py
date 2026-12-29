"""What a person may see. Every query for a course, lesson or material starts here.

The selection is limited in the query itself, so someone else's object looks the same as
one that does not exist: 404. Decision D5.
"""

from sqlalchemy import Select, false, select

from app.courses.models import Course, Lesson, course_teachers, enrollments
from app.materials.models import Material
from app.users.models import Role, User


def courses_of(user: User) -> Select[Course]:
    query = select(Course)
    match user.role:
        case Role.ADMIN:
            return query
        case Role.TEACHER:
            own = select(course_teachers.c.course_id).where(course_teachers.c.user_id == user.id)
            return query.where(Course.id.in_(own))
        case Role.STUDENT:
            own = select(enrollments.c.course_id).where(enrollments.c.user_id == user.id)
            return query.where(Course.id.in_(own), Course.is_published)
        case _:
            # A new role sees nothing until someone decides otherwise.
            return query.where(false())


def open_courses() -> Select[Course]:
    """For people without an account: what they can apply for."""
    return select(Course).where(Course.is_published)


def lessons_of(user: User) -> Select[Lesson]:
    own = courses_of(user).with_only_columns(Course.id)
    query = select(Lesson).where(Lesson.course_id.in_(own))
    return query.where(Lesson.is_published) if user.role == Role.STUDENT else query


def materials_of(user: User) -> Select[Material]:
    """Files are for the people who run the course. Students get them as citations in stage 3."""
    if user.role not in {Role.TEACHER, Role.ADMIN}:
        return select(Material).where(false())
    own = courses_of(user).with_only_columns(Course.id)
    return select(Material).where(Material.course_id.in_(own))
