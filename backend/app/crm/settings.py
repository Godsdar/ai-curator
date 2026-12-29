"""Where new deals go. An administrator changes it in the interface. No secrets here."""

from typing import Annotated

from pydantic import Field, StringConstraints
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.schemas import Request
from app.llm.tables import AppSetting
from app.users.models import User

SETTING = "crm"
Number = Annotated[int, Field(ge=0, le=2**31 - 1)]


class CrmSettings(Request):
    """Empty means the default of the CRM: the main pipeline, its first stage, and the person
    who has created the webhook."""

    pipeline_id: Number | None = None
    # For example C9:NEW. The letters and numbers come from the CRM.
    stage_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_:]{1,50}$")] | None = None
    responsible_id: Number | None = None


async def load(db: AsyncSession) -> CrmSettings:
    saved = await db.get(AppSetting, SETTING)
    return CrmSettings.model_validate(saved.value) if saved else CrmSettings()


async def save(db: AsyncSession, admin: User, settings: CrmSettings) -> None:
    values = {"value": settings.model_dump(), "updated_by": admin.id}
    await db.execute(
        insert(AppSetting)
        .values(key=SETTING, **values)
        .on_conflict_do_update(
            index_elements=[AppSetting.key], set_=values | {"updated_at": func.now()}
        )
    )
    await db.commit()
