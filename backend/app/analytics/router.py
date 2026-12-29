import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.analytics.schemas import CourseAnalytics
from app.analytics.service import analyse
from app.auth.deps import StaffUser
from app.core.db import Db
from app.courses.service import get_course

router = APIRouter(prefix="/api", tags=["Analytics"])


@router.get("/courses/{course_id}/analytics")
async def course_analytics(
    user: StaffUser, db: Db, course_id: uuid.UUID, days: Annotated[int, Query(ge=1, le=366)] = 30
) -> CourseAnalytics:
    return await analyse(db, await get_course(db, user, course_id), days)
