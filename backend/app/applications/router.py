import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.applications import service
from app.applications.models import CrmStatus
from app.applications.schemas import (
    ApplicationIn,
    ApplicationOut,
    ApplicationPage,
    OpenCourse,
    OpenCourseList,
)
from app.auth.deps import AdminUser
from app.core.db import Db
from app.core.limits import check_limit

# Together from all addresses, compared with one of them.
WHOLE_SCHOOL = 10

router = APIRouter(prefix="/api", tags=["Applications"])


@router.get("/applications/courses")
async def list_open_courses(db: Db) -> OpenCourseList:
    """For guests: only what a person needs to choose."""
    courses = await service.list_open_courses(db)
    return OpenCourseList(items=[OpenCourse.model_validate(c) for c in courses])


@router.post("/applications", status_code=204)
async def apply(db: Db, request: Request, data: ApplicationIn) -> None:
    state = request.app.state
    limit = state.settings.applications_per_hour
    await check_limit(
        state.redis,
        f"applications:{request.client.host if request.client else 'unknown'}",
        limit=limit,
        seconds=3600,
        message="Слишком много заявок с этого адреса. Попробуйте через час",
    )
    # Every application is a deal and a contact in the CRM, and somebody would have to clean it.
    await check_limit(
        state.redis,
        "applications:all",
        limit=limit * WHOLE_SCHOOL,
        seconds=3600,
        message="Сейчас слишком много заявок. Попробуйте через час",
    )
    await service.apply(db, data)


@router.get("/admin/applications")
async def list_applications(
    _: AdminUser,
    db: Db,
    status: CrmStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> ApplicationPage:
    items, total, failed = await service.list_applications(
        db, status=status, limit=limit, offset=offset
    )
    return ApplicationPage(items=items, total=total, failed=failed)


@router.post("/admin/applications/{application_id}/retry", status_code=202)
async def retry_application(_: AdminUser, db: Db, application_id: uuid.UUID) -> ApplicationOut:
    return await service.retry(db, application_id)
