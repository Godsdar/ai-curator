import re
import uuid
from pathlib import PurePosixPath
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, Request

from app.auth.deps import StaffUser
from app.core.db import Db
from app.core.errors import AppError
from app.core.text import single_line
from app.materials import service
from app.materials.models import Material
from app.materials.schemas import ChunkOut, MaterialDetails, MaterialList, MaterialOut
from app.materials.storage import FileStorage

router = APIRouter(prefix="/api", tags=["Materials"])
PREVIEW_CHUNKS = 50


def get_storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


Storage = Annotated[FileStorage, Depends(get_storage)]


def file_name(content_disposition: Annotated[str, Header()]) -> str:
    """The name from a header such as: attachment; filename*=UTF-8''%D1%83%D1%80%D0%BE%D0%BA.pdf"""
    match = re.search(r"filename\*=UTF-8''([^;\s]+)", content_disposition, re.IGNORECASE)
    try:
        decoded = unquote(match[1], errors="strict") if match else ""
        # Only the last part: some browsers and scripts send a whole path.
        name = single_line(PurePosixPath(decoded.replace("\\", "/")).name)
    except ValueError:
        name = ""
    if name in {"", ".", ".."} or len(name) > 255:
        raise AppError(422, "bad_file_name", "Переименуйте файл: такое имя не подходит")
    return name


@router.post("/lessons/{lesson_id}/materials", status_code=202)
async def upload_material(
    user: StaffUser,
    db: Db,
    storage: Storage,
    request: Request,
    lesson_id: uuid.UUID,
    name: Annotated[str, Depends(file_name)],
) -> MaterialOut:
    """The body of the request is the file itself. Decision D26."""
    file = service.Upload(name, request.stream())
    limit = request.app.state.settings.max_upload_bytes
    material = await service.upload(db, storage, user, lesson_id, file, limit=limit)
    return MaterialOut.model_validate(material)


@router.get("/lessons/{lesson_id}/materials")
async def list_materials(user: StaffUser, db: Db, lesson_id: uuid.UUID) -> MaterialList:
    rows = await service.list_materials(db, user, lesson_id)
    return MaterialList(items=[_out(material, count) for material, count in rows])


@router.get("/materials/{material_id}")
async def get_material(user: StaffUser, db: Db, material_id: uuid.UUID) -> MaterialDetails:
    material = await service.get_material(db, user, material_id)
    chunks, total = await service.list_chunks(db, material, limit=PREVIEW_CHUNKS)
    return MaterialDetails(
        **_out(material, total).model_dump(), chunks=[ChunkOut.model_validate(c) for c in chunks]
    )


@router.post("/materials/{material_id}/retry", status_code=202)
async def retry_material(user: StaffUser, db: Db, material_id: uuid.UUID) -> MaterialOut:
    return MaterialOut.model_validate(await service.retry(db, user, material_id))


@router.delete("/materials/{material_id}", status_code=204)
async def delete_material(
    user: StaffUser, db: Db, storage: Storage, material_id: uuid.UUID
) -> None:
    await service.remove(db, storage, user, material_id)


def _out(material: Material, chunk_count: int) -> MaterialOut:
    return MaterialOut.model_validate(material).model_copy(update={"chunk_count": chunk_count})
