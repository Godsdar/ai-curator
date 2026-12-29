from fastapi import APIRouter, Request

from app.auth.deps import AdminUser
from app.core.db import Db
from app.crm import settings
from app.crm.settings import CrmSettings

router = APIRouter(prefix="/api/admin/settings/crm", tags=["CRM"])


class CrmSettingsOut(CrmSettings):
    # Whether the server has the address of the webhook. The address itself is never shown.
    connected: bool


@router.get("")
async def get_crm_settings(_: AdminUser, db: Db, request: Request) -> CrmSettingsOut:
    return _out(request, await settings.load(db))


@router.put("")
async def set_crm_settings(
    admin: AdminUser, db: Db, request: Request, data: CrmSettings
) -> CrmSettingsOut:
    await settings.save(db, admin, data)
    return _out(request, data)


def _out(request: Request, saved: CrmSettings) -> CrmSettingsOut:
    return CrmSettingsOut(**saved.model_dump(), connected=request.app.state.settings.crm_connected)
