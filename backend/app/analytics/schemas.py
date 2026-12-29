import uuid

from pydantic import BaseModel

from app.chat.models import Reason


class QuestionStats(BaseModel):
    """Every question is counted once: total = by_curator + handed_over + unanswered."""

    total: int
    students: int
    by_curator: int
    handed_over: dict[Reason, int]
    # The model was unavailable or the page was closed, and the student did not ask the teacher.
    unanswered: int
    # Regardless of the period: they are still waiting.
    waiting: int
    teacher_median_minutes: int | None


class LessonStats(BaseModel):
    id: uuid.UUID
    position: int
    title: str
    completed: int
    # In how many answers of the curator the lesson is a source.
    cited: int


class CourseAnalytics(BaseModel):
    course_title: str
    days: int
    students: int
    questions: QuestionStats
    lessons: list[LessonStats]
