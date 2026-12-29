"""Prepares a draft of a review. Runs in the worker. Built like materials/processing.py."""

import logging
import uuid
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.homework.models import (
    Assignment,
    ReviewDraft,
    ReviewDraftItem,
    Submission,
    WorkStatus,
)
from app.homework.reviewing import Criterion, Task, make_draft
from app.homework.service import criteria_of
from app.llm.base import LLMRejected
from app.llm.models import Models
from app.messaging.outbox import add_event
from app.messaging.topics import REVIEW_HOMEWORK

logger = logging.getLogger(__name__)
Sessions = async_sessionmaker[AsyncSession]


async def draft_review(sessions: Sessions, models: Models, submission_id: uuid.UUID) -> None:
    """Safe to run twice for one event: a work gets one draft, and a reviewed one gets none.

    A permanent failure is recorded and the function returns. A temporary one is raised,
    and the queue delivers the event again later.
    """
    async with sessions() as db:
        submission = await _lock(db, submission_id)
        if submission is None or not _needs_draft(submission):
            logger.info("nothing to review", extra={"submission_id": submission_id})
            return
        _set_status(submission, WorkStatus.DRAFTING)
        task, work = await _load_task(db, submission), submission.text
        # Saved before the model is chosen: that may fail, and the attempt has still begun.
        await db.commit()
        provider = await models.provider(db)

    # No database connection is held here: this is the slow part.
    try:
        draft = await make_draft(models, provider, task, work)
    except LLMRejected as exc:
        logger.info("no draft", extra={"submission_id": submission_id, "error": exc.code})
        await mark_failed(sessions, submission_id, exc.code)
        return

    async with sessions() as db:
        submission = await _lock(db, submission_id)
        if submission is None or not _needs_draft(submission):
            # The teacher did not wait and has published the review.
            return
        row = ReviewDraft(
            submission_id=submission.id,
            llm_call_id=draft.call_id,
            injection_suspected=draft.injection_suspected,
        )
        db.add(row)
        await db.flush()
        db.add_all(
            ReviewDraftItem(
                draft_id=row.id,
                criterion_id=uuid.UUID(item.criterion_id),
                score=item.score,
                quote=item.quote,
                quote_found=item.quote_found,
                comment=item.comment,
            )
            for item in draft.items
        )
        _set_status(submission, WorkStatus.DRAFT_READY)
        await db.commit()
    logger.info("draft is ready", extra={"submission_id": submission_id})


async def mark_failed(sessions: Sessions, submission_id: uuid.UUID, code: str) -> None:
    """The work stays in the teacher's queue, only without a draft."""
    async with sessions() as db:
        submission = await _lock(db, submission_id)
        if submission is not None and _needs_draft(submission):
            _set_status(submission, WorkStatus.DRAFT_FAILED, code[:40])
            await db.commit()


async def mark_waiting(sessions: Sessions, submission_id: uuid.UUID) -> None:
    async with sessions() as db:
        submission = await _lock(db, submission_id)
        if submission is not None and submission.status == WorkStatus.DRAFTING:
            _set_status(submission, WorkStatus.SUBMITTED)
            await db.commit()


async def recover_stuck_drafts(
    sessions: Sessions, *, drafting: timedelta, waiting: timedelta
) -> tuple[int, int]:
    """For the same reasons as with materials: the queue and the database are two systems. D29."""
    async with sessions() as db:
        failed = await db.scalars(
            update(Submission)
            .where(
                Submission.status == WorkStatus.DRAFTING,
                Submission.status_changed_at < func.now() - drafting,
            )
            .values(
                status=WorkStatus.DRAFT_FAILED,
                error_code="interrupted",
                status_changed_at=func.now(),
            )
            .returning(Submission.id)
        )
        failed_ids = failed.all()
        # The old event may still be in the queue. A second one does no harm.
        requeued = await db.scalars(
            update(Submission)
            .where(
                Submission.status == WorkStatus.SUBMITTED,
                Submission.status_changed_at < func.now() - waiting,
            )
            .values(status_changed_at=func.now())
            .returning(Submission.id)
        )
        requeued_ids = requeued.all()
        for submission_id in requeued_ids:
            add_event(db, REVIEW_HOMEWORK, {"submission_id": str(submission_id)})
        await db.commit()
    return len(failed_ids), len(requeued_ids)


async def _load_task(db: AsyncSession, submission: Submission) -> Task:
    """Nothing about the student: a model does not need to know whose work it reads."""
    assignment = await db.get_one(Assignment, submission.assignment_id)
    criteria = (await criteria_of(db, [assignment.id]))[assignment.id]
    return Task(
        title=assignment.title,
        instructions=assignment.instructions_md,
        criteria=[Criterion(str(c.id), c.title, c.description, c.max_score) for c in criteria],
    )


def _needs_draft(submission: Submission) -> bool:
    # The scheduler may give up on a work whose event is still in a long queue. If the event
    # arrives after all, it is handled as usual.
    return (
        submission.status in {WorkStatus.SUBMITTED, WorkStatus.DRAFTING}
        or submission.error_code == "interrupted"
    )


async def _lock(db: AsyncSession, submission_id: uuid.UUID) -> Submission | None:
    submission: Submission | None = await db.scalar(
        select(Submission).where(Submission.id == submission_id).with_for_update()
    )
    return submission


def _set_status(submission: Submission, status: WorkStatus, error_code: str | None = None) -> None:
    submission.status, submission.error_code = status, error_code
    submission.status_changed_at = func.now()
