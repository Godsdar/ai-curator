import uuid

from pydantic import BaseModel, ConfigDict

from app.core.schemas import LongText, Patch, Request, Title


class CourseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: str
    is_published: bool
    is_demo: bool


class LessonBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position: int
    title: str
    is_published: bool
    # Only students have progress. For the others it is always false.
    completed: bool = False


class CourseDetails(CourseOut):
    lessons: list[LessonBrief]


class CourseList(BaseModel):
    items: list[CourseOut]


class CourseCreate(Request):
    title: Title
    description: LongText = ""


class CourseUpdate(Patch):
    title: Title | None = None
    description: LongText | None = None
    is_published: bool | None = None


class LessonOut(LessonBrief):
    course_id: uuid.UUID
    course_title: str
    body_md: str


class LessonCreate(Request):
    title: Title
    body_md: LongText = ""


class LessonUpdate(Patch):
    title: Title | None = None
    body_md: LongText | None = None
    is_published: bool | None = None


class Progress(Request):
    completed: bool


class Person(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str


class CoursePeople(BaseModel):
    teachers: list[Person]
    students: list[Person]
