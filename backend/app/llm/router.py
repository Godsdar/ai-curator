from fastapi import APIRouter, Request

from app.auth.deps import AdminUser
from app.core.db import Db
from app.core.limits import check_limit
from app.llm import service
from app.llm.models import Choice
from app.llm.schemas import CheckOut, ChoiceIn, SettingsOut

router = APIRouter(prefix="/api/admin/settings/llm", tags=["Models"])


@router.get("")
async def get_settings(_: AdminUser, db: Db, request: Request) -> SettingsOut:
    state = request.app.state
    return await service.read_settings(db, state.models, state.settings)


@router.put("")
async def choose_model(user: AdminUser, db: Db, request: Request, data: ChoiceIn) -> SettingsOut:
    state = request.app.state
    await service.save_choice(db, state.models, Choice(data.provider, data.model), by=user.id)
    return await service.read_settings(db, state.models, state.settings)


@router.post("/check")
async def check_model(user: AdminUser, db: Db, request: Request) -> CheckOut:
    state = request.app.state
    # Every check of the external model is paid for.
    await check_limit(
        state.redis,
        f"llm:check:{user.id}",
        limit=10,
        seconds=60,
        message="Слишком много проверок подряд. Подождите минуту",
    )
    return await service.check(db, state.models)
