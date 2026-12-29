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


class HomeworkStats(BaseModel):
    """Works submitted in the period, and how far the teachers moved from the drafts."""

    submitted: int
    # Regardless of the period, like the questions.
    waiting: int
    reviewed: int
    # Of the reviewed ones: the teacher had no draft on the screen.
    without_draft: int
    # Criteria that have both scores, of the model and of the teacher.
    scores: int
    scores_kept: int
    # The mean distance between the two scores, in percent of the maximum.
    mean_correction_percent: int | None
    median_minutes: int | None


class LessonStats(BaseModel):
    id: uuid.UUID
    position: int
    title: str
    completed: int
    # In how many answers of the curator the lesson is a source.
    cited: int


class CourseAnalytics(BaseModel):
    days: int
    students: int
    questions: QuestionStats
    homework: HomeworkStats
    lessons: list[LessonStats]
