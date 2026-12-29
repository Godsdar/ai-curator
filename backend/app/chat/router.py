import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.auth.deps import StaffUser, StudentUser
from app.chat import service
from app.chat.answering import Answering, Event
from app.chat.models import HandoffStatus
from app.chat.schemas import (
    AnswerIn,
    HandoffList,
    QuestionIn,
    ThreadDetails,
    ThreadList,
    ThreadOut,
)
from app.core.db import Db
from app.core.limits import check_limit

router = APIRouter(prefix="/api", tags=["Chat"])


@router.get("/courses/{course_id}/threads")
async def list_threads(user: StudentUser, db: Db, course_id: uuid.UUID) -> ThreadList:
    return ThreadList(items=await service.list_threads(db, user, course_id))


@router.post("/courses/{course_id}/threads", status_code=201)
async def create_thread(user: StudentUser, db: Db, course_id: uuid.UUID) -> ThreadOut:
    return ThreadOut.model_validate(await service.create_thread(db, user, course_id))


@router.get("/threads/{thread_id}")
async def get_thread(user: StudentUser, db: Db, thread_id: uuid.UUID) -> ThreadDetails:
    thread = await service.get_thread(db, user, thread_id)
    messages = await service.list_messages(db, thread)
    return ThreadDetails(
        **ThreadOut.model_validate(thread).model_dump(exclude={"title"}),
        title=messages[0].content[:200] if messages else "",
        messages=messages,
    )


@router.post("/threads/{thread_id}/messages", response_class=StreamingResponse)
async def ask(
    user: StudentUser, db: Db, request: Request, thread_id: uuid.UUID, data: QuestionIn
) -> StreamingResponse:
    """Server-sent events: meta, delta, citation, then one of done, refusal or error."""
    thread = await service.get_thread(db, user, thread_id)
    state = request.app.state
    await check_limit(
        state.redis,
        f"chat:questions:{user.id}",
        limit=state.settings.questions_per_hour,
        seconds=3600,
        message="Слишком много вопросов за час. Попробуйте позже или спросите преподавателя",
    )
    question = await service.ask(db, user, thread, data)
    answering = Answering(state.session_factory, state.redis, state.models, state.settings)
    return StreamingResponse(
        _encode(answering.run(question)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/messages/{question_id}/handoff", status_code=204)
async def ask_teacher(user: StudentUser, db: Db, question_id: uuid.UUID) -> None:
    await service.ask_teacher(db, user, question_id)


@router.get("/handoffs")
async def list_handoffs(
    user: StaffUser, db: Db, status: HandoffStatus = HandoffStatus.OPEN
) -> HandoffList:
    items, waiting = await service.list_handoffs(db, user, status)
    return HandoffList(items=items, open=waiting)


@router.post("/handoffs/{handoff_id}/answer", status_code=204)
async def answer_handoff(user: StaffUser, db: Db, handoff_id: uuid.UUID, data: AnswerIn) -> None:
    await service.answer_handoff(db, user, handoff_id, data.text)


@router.post("/handoffs/{handoff_id}/close", status_code=204)
async def close_handoff(user: StaffUser, db: Db, handoff_id: uuid.UUID) -> None:
    await service.close_handoff(db, user, handoff_id)


async def _encode(events: AsyncGenerator[Event, None]) -> AsyncIterator[str]:
    async with aclosing(events):
        async for event in events:
            # JSON has no line breaks inside, so one event is always one data line.
            data = json.dumps(event.data, ensure_ascii=False, default=str)
            yield f"event: {event.name}\ndata: {data}\n\n"
