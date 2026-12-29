"""What teachers do with materials. The processing itself is in processing.py."""

import uuid
from collections.abc import AsyncIterable
from typing import NamedTuple

from anyio import to_thread
from sqlalchemy import Row, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, not_found
from app.courses.access import materials_of
from app.courses.service import get_lesson
from app.materials.kinds import detect
from app.materials.models import Chunk, Material, Status
from app.materials.storage import FileStorage, FileTooLarge
from app.messaging.outbox import add_event
from app.messaging.topics import PROCESS_MATERIAL
from app.users.models import User


class Upload(NamedTuple):
    name: str
    body: AsyncIterable[bytes]


async def upload(
    db: AsyncSession,
    storage: FileStorage,
    user: User,
    lesson_id: uuid.UUID,
    file: Upload,
    *,
    limit: int,
) -> Material:
    lesson = await get_lesson(db, user, lesson_id)
    # Gives the connection back: a slow upload must not hold one of the fifteen.
    await db.commit()

    key = uuid.uuid4().hex
    try:
        saved = await storage.save(key, file.body, limit=limit)
    except FileTooLarge as exc:
        message = f"Файл больше {limit // 1024 // 1024} МБ"
        raise AppError(413, "too_large", message) from exc

    try:
        if saved.size == 0:
            raise AppError(422, "empty_file", "Файл пустой")
        kind = await to_thread.run_sync(detect, storage.path(key), file.name)
        if kind is None:
            raise AppError(
                415,
                "unsupported_type",
                "Подходят PDF, DOCX, текст, Markdown и субтитры в UTF-8",
            )
        material = Material(
            course_id=lesson.course_id,
            lesson_id=lesson.id,
            uploaded_by=user.id,
            original_name=file.name,
            kind=kind,
            size_bytes=saved.size,
            sha256=saved.sha256,
            storage_key=key,
            status=Status.QUEUED,
        )
        db.add(material)
        await db.flush()
        await db.refresh(material)
        _ask_to_process(db, material)
        await db.flush()
    except IntegrityError as exc:
        await storage.delete(key)
        if "uq_materials_lesson_id_sha256" in str(exc.orig):
            raise AppError(409, "duplicate_file", "Этот файл уже есть в уроке") from exc
        raise
    except BaseException:
        # Includes a browser that went away: without a database row nobody would find the file.
        await storage.delete(key)
        raise
    # Outside of the try: if the answer to a commit is lost, the row may exist, so the file stays.
    await db.commit()
    return material


async def list_materials(
    db: AsyncSession, user: User, lesson_id: uuid.UUID
) -> list[Row[Material, int]]:
    lesson = await get_lesson(db, user, lesson_id)
    fragments = select(func.count()).where(Chunk.material_id == Material.id).scalar_subquery()
    query = (
        materials_of(user)
        .add_columns(fragments)
        .where(Material.lesson_id == lesson.id)
        .order_by(Material.created_at, Material.id)
    )
    return list((await db.execute(query)).all())


async def get_material(
    db: AsyncSession, user: User, material_id: uuid.UUID, *, lock: bool = False
) -> Material:
    query = materials_of(user).where(Material.id == material_id)
    if lock:
        query = query.with_for_update()
    material: Material | None = await db.scalar(query)
    if material is None:
        raise not_found()
    return material


async def list_chunks(
    db: AsyncSession, material: Material, *, limit: int
) -> tuple[list[Chunk], int]:
    query = select(Chunk).where(Chunk.material_id == material.id)
    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    return list(await db.scalars(query.order_by(Chunk.ordinal).limit(limit))), total


async def retry(db: AsyncSession, user: User, material_id: uuid.UUID) -> Material:
    material = await get_material(db, user, material_id, lock=True)
    if material.status != Status.FAILED:
        raise AppError(409, "not_failed", "Повторить можно только после ошибки")
    material.status, material.error_code = Status.QUEUED, None
    material.status_changed_at = func.now()
    _ask_to_process(db, material)
    await db.commit()
    return material


async def remove(
    db: AsyncSession, storage: FileStorage, user: User, material_id: uuid.UUID
) -> None:
    material = await get_material(db, user, material_id, lock=True)
    await db.delete(material)
    await db.commit()
    # After the commit: a file without a row is waste, a row without a file is a broken material.
    await storage.delete(material.storage_key)


def _ask_to_process(db: AsyncSession, material: Material) -> None:
    add_event(db, PROCESS_MATERIAL, {"material_id": str(material.id)})
