"""Turns an uploaded file into fragments with vectors. Runs in the worker."""

import asyncio
import json
import logging
import os
import sys
import uuid
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.llm.base import Embedder
from app.materials.chunks import Fragment
from app.materials.extract import ExtractError
from app.materials.models import Chunk, Kind, Material, Status
from app.materials.storage import FileStorage
from app.messaging.outbox import add_event
from app.messaging.topics import PROCESS_MATERIAL

logger = logging.getLogger(__name__)
Sessions = async_sessionmaker[AsyncSession]
BACKEND = Path(__file__).resolve().parents[2]


async def process_material(
    sessions: Sessions,
    storage: FileStorage,
    embedder: Embedder,
    material_id: uuid.UUID,
    *,
    seconds: int,
) -> None:
    """Safe to run twice for one event: fragments are replaced as a whole.

    A permanent failure is recorded and the function returns. A temporary one is raised,
    and the queue delivers the event again later.
    """
    async with sessions() as db:
        material = await _lock(db, material_id)
        if material is None or not _is_unfinished(material):
            # Deleted, or a second copy of an event that has been handled already.
            logger.info("nothing to process", extra={"material_id": material_id})
            return
        _set_status(material, Status.PROCESSING)
        path, kind = storage.path(material.storage_key), material.kind
        await db.commit()

    # No database connection is held here: this is the slow part.
    try:
        fragments = await extract_in_subprocess(path, kind, seconds)
    except ExtractError as exc:
        logger.info("cannot be read", extra={"material_id": material_id, "error": exc.code})
        await mark_failed(sessions, material_id, exc.code)
        return
    # The headings give a fragment its subject: "It is slower" says nothing without them.
    vectors = await embedder.embed(
        ["\n".join([" / ".join(f.heading_path), f.text]).strip() for f in fragments]
    )

    async with sessions() as db:
        material = await _lock(db, material_id)
        if material is None or not _is_unfinished(material):
            return
        await db.execute(delete(Chunk).where(Chunk.material_id == material.id))
        db.add_all(
            Chunk(
                material_id=material.id,
                lesson_id=material.lesson_id,
                course_id=material.course_id,
                ordinal=number,
                text=fragment.text,
                heading_path=fragment.heading_path,
                page_from=fragment.page_from,
                page_to=fragment.page_to,
                embedding=vector,
                embedding_model=embedder.model,
            )
            for number, (fragment, vector) in enumerate(zip(fragments, vectors, strict=True), 1)
        )
        _set_status(material, Status.READY)
        await db.commit()
    logger.info("ready", extra={"material_id": material_id, "chunks": len(fragments)})


async def mark_failed(sessions: Sessions, material_id: uuid.UUID, code: str) -> None:
    async with sessions() as db:
        material = await _lock(db, material_id)
        if material is not None and _is_unfinished(material):
            _set_status(material, Status.FAILED, code)
            await db.commit()


async def mark_waiting(sessions: Sessions, material_id: uuid.UUID) -> None:
    """Between attempts nothing is being processed, and the teacher should see that."""
    async with sessions() as db:
        material = await _lock(db, material_id)
        if material is not None and material.status == Status.PROCESSING:
            _set_status(material, Status.QUEUED)
            await db.commit()


async def recover_stuck(
    sessions: Sessions, *, processing: timedelta, queued: timedelta
) -> tuple[int, int]:
    """The queue does not lose messages, but a broker's disk can be lost, and a worker can be
    killed on its last attempt. Without this check such a material would stay unfinished forever.
    """
    async with sessions() as db:
        failed = await db.scalars(
            update(Material)
            .where(
                Material.status == Status.PROCESSING,
                Material.status_changed_at < func.now() - processing,
            )
            .values(status=Status.FAILED, error_code="interrupted", status_changed_at=func.now())
            .returning(Material.id)
        )
        # The old event may still be in the queue. A second one does no harm.
        requeued = await db.scalars(
            update(Material)
            .where(
                Material.status == Status.QUEUED,
                Material.status_changed_at < func.now() - queued,
            )
            .values(status_changed_at=func.now())
            .returning(Material.id)
        )
        counts = len(failed.all()), 0
        for material_id in requeued.all():
            add_event(db, PROCESS_MATERIAL, {"material_id": str(material_id)})
            counts = counts[0], counts[1] + 1
        await db.commit()
    return counts


async def extract_in_subprocess(path: Path, kind: Kind, seconds: int) -> list[Fragment]:
    try:
        await asyncio.to_thread(_open, path)
    except FileNotFoundError:
        raise ExtractError("file_missing") from None
    # Any other error means trouble with the disk, not with the file, so it is worth a retry.
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "app.materials.reader",
        str(path),
        kind,
        str(seconds),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        cwd=BACKEND,
        # Nothing of ours: the settings of the worker contain passwords. See also core/process.py.
        env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    try:
        async with asyncio.timeout(seconds):
            output, _ = await process.communicate()
    except TimeoutError:
        raise ExtractError("too_slow") from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

    if process.returncode != 0:
        # Killed by a limit, or the library crashed together with the process.
        logger.warning("the reader has crashed", extra={"exit_code": process.returncode})
        raise ExtractError("broken_file")
    result = json.loads(output)
    if "error" in result:
        if reason := result.get("reason"):
            logger.warning("the reader has failed", extra={"reason": reason})
        raise ExtractError(result["error"])
    return [Fragment(**fragment) for fragment in result["fragments"]]


def _open(path: Path) -> None:
    with path.open("rb") as file:
        file.read(1)


def _is_unfinished(material: Material) -> bool:
    # The scheduler may give up on a file whose event is still in a long queue. If the event
    # arrives after all, it is handled as usual.
    return (
        material.status in {Status.QUEUED, Status.PROCESSING}
        or material.error_code == "interrupted"
    )


async def _lock(db: AsyncSession, material_id: uuid.UUID) -> Material | None:
    material: Material | None = await db.scalar(
        select(Material).where(Material.id == material_id).with_for_update()
    )
    return material


def _set_status(material: Material, status: Status, error_code: str | None = None) -> None:
    material.status, material.error_code = status, error_code
    material.status_changed_at = func.now()
