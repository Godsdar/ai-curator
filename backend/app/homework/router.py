import uuid

from fastapi import APIRouter

from app.auth.deps import CurrentUser, StaffUser, StudentUser
from app.core.db import Db
from app.homework import service
from app.homework.schemas import (
    AssignmentCreate,
    AssignmentList,
    AssignmentOut,
    AssignmentUpdate,
    MyAssignment,
    MySubmission,
    MySubmissionDetails,
    MySubmissionList,
    Queue,
    ReviewDetails,
    ReviewIn,
    SubmissionIn,
)

router = APIRouter(prefix="/api", tags=["Homework"])


@router.get("/lessons/{lesson_id}/assignments")
async def list_assignments(user: CurrentUser, db: Db, lesson_id: uuid.UUID) -> AssignmentList:
    return AssignmentList(items=await service.list_assignments(db, user, lesson_id))


@router.post("/lessons/{lesson_id}/assignments", status_code=201)
async def create_assignment(
    user: StaffUser, db: Db, lesson_id: uuid.UUID, data: AssignmentCreate
) -> AssignmentOut:
    return await service.create_assignment(db, user, lesson_id, data)


@router.patch("/assignments/{assignment_id}")
async def update_assignment(
    user: StaffUser, db: Db, assignment_id: uuid.UUID, data: AssignmentUpdate
) -> AssignmentOut:
    return await service.update_assignment(db, user, assignment_id, data)


@router.get("/assignments/{assignment_id}")
async def get_assignment(user: StudentUser, db: Db, assignment_id: uuid.UUID) -> MyAssignment:
    return await service.get_my_assignment(db, user, assignment_id)


@router.post("/assignments/{assignment_id}/submissions", status_code=201)
async def submit(
    user: StudentUser, db: Db, assignment_id: uuid.UUID, data: SubmissionIn
) -> MySubmission:
    return await service.submit(db, user, assignment_id, data.text)


@router.get("/me/submissions")
async def list_my_submissions(user: StudentUser, db: Db) -> MySubmissionList:
    return MySubmissionList(items=await service.list_my_submissions(db, user))


@router.get("/me/submissions/{submission_id}")
async def get_my_submission(
    user: StudentUser, db: Db, submission_id: uuid.UUID
) -> MySubmissionDetails:
    return await service.get_my_submission(db, user, submission_id)


@router.get("/reviews/queue")
async def list_queue(user: StaffUser, db: Db) -> Queue:
    return await service.list_queue(db, user)


@router.get("/reviews/{submission_id}")
async def get_review(user: StaffUser, db: Db, submission_id: uuid.UUID) -> ReviewDetails:
    return await service.get_review(db, user, submission_id)


@router.post("/reviews/{submission_id}/publish")
async def publish(
    user: StaffUser, db: Db, submission_id: uuid.UUID, data: ReviewIn
) -> ReviewDetails:
    return await service.publish(db, user, submission_id, data)
