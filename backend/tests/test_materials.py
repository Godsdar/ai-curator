import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import seed_demo
from app.core.config import Settings
from app.demo.course import LESSONS, seed_course
from app.materials import processing, service
from app.materials.extract import ExtractError
from app.materials.models import Chunk, Kind, Material, Status
from app.materials.processing import process_material, recover_stuck
from app.materials.service import Upload
from app.messaging.models import OutboxEvent
from app.users.models import User
from tests.conftest import PASSWORD, Login, MakeUser
from tests.school import FILES, Class, make_class, upload

TEXT = "# Индексы\n\nИндекс ускоряет поиск строк.\n".encode()


@pytest.fixture
async def mine(db: AsyncSession, make_user: MakeUser) -> Class:
    return await make_class(db, make_user, "a")


@pytest.fixture
async def teacher(login: Login, mine: Class) -> httpx.AsyncClient:
    return await login(mine.teacher)


@pytest.fixture(autouse=True)
def empty_storage(settings: Settings) -> None:
    for file in settings.storage_dir.iterdir():
        file.unlink()


async def process(app: FastAPI, material_id: str) -> None:
    sessions, storage = app.state.session_factory, app.state.storage
    embedder = app.state.models.embedder
    await process_material(sessions, storage, embedder, uuid.UUID(material_id), seconds=20)


async def events(db: AsyncSession) -> list[OutboxEvent]:
    return list(await db.scalars(select(OutboxEvent)))


@pytest.mark.parametrize("name", ["lesson.pdf", "урок.md"])
async def test_uploaded_file_becomes_fragments(
    name: str, teacher: httpx.AsyncClient, mine: Class, app: FastAPI, db: AsyncSession
) -> None:
    body = (FILES / name).read_bytes() if name.endswith(".pdf") else TEXT
    reply = await upload(teacher, mine.lesson, name, body)
    assert reply.status_code == 202, reply.text
    material = reply.json()
    assert (material["original_name"], material["status"]) == (name, "queued")
    (event,) = await events(db)
    assert event.payload == {"material_id": material["id"]}
    assert event.request_id == reply.headers["x-request-id"]

    await process(app, material["id"])
    details = (await teacher.get(f"/api/materials/{material['id']}")).json()
    assert details["status"] == "ready"
    assert "Индекс ускоряет поиск строк" in details["chunks"][0]["text"]
    listed = (await teacher.get(f"/api/lessons/{mine.lesson.id}/materials")).json()["items"]
    assert [m["chunk_count"] for m in listed] == [0, len(details["chunks"])]


async def test_file_and_event_are_saved_together(
    teacher: httpx.AsyncClient,
    mine: Class,
    db: AsyncSession,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_: Any) -> None:
        raise RuntimeError("crash before the event is written")

    monkeypatch.setattr("app.materials.service.add_event", fail)
    assert (await upload(teacher, mine.lesson, "a.md", TEXT)).status_code == 500
    assert await db.scalar(select(func.count()).select_from(Material)) == 1  # the one in Class
    assert await events(db) == []
    assert list(settings.storage_dir.iterdir()) == []


async def test_lost_answer_to_a_commit_keeps_the_file(
    app: FastAPI, mine: Class, db: AsyncSession, settings: Settings
) -> None:
    async def body() -> AsyncIterator[bytes]:
        yield TEXT

    async with app.state.session_factory() as session:
        user = await session.scalar(select(User).where(User.email == mine.teacher))
        real = session.commit

        async def commit_then_break() -> None:
            await real()
            if session.info.setdefault("commits", 0):
                raise TimeoutError
            session.info["commits"] += 1

        session.commit = commit_then_break
        file = Upload("lost.md", body())
        with pytest.raises(TimeoutError):
            await service.upload(
                session, app.state.storage, user, mine.lesson.id, file, limit=10_000
            )
    key = await db.scalar(select(Material.storage_key).where(Material.original_name == "lost.md"))
    assert key is not None
    assert [file.name for file in settings.storage_dir.iterdir()] == [key]


async def test_same_file_is_added_once_even_at_the_same_moment(
    teacher: httpx.AsyncClient, mine: Class, db: AsyncSession, settings: Settings
) -> None:
    replies = await asyncio.gather(
        *(upload(teacher, mine.lesson, f"{n}.md", TEXT) for n in range(5))
    )
    assert sorted(r.status_code for r in replies) == [202, 409, 409, 409, 409]
    assert len(await events(db)) == 1
    assert len(list(settings.storage_dir.iterdir())) == 1


@pytest.mark.parametrize(
    ("name", "body", "status", "code"),
    [
        ("big.md", b"a" * (1024 * 1024 + 1), 413, "too_large"),
        ("program.pdf", b"MZ", 415, "unsupported_type"),
        ("empty.md", b"", 422, "empty_file"),
        ("..", TEXT, 422, "bad_file_name"),
        ("a\nb.md", TEXT, 422, "bad_file_name"),
        ("a" * 256, TEXT, 422, "bad_file_name"),
    ],
)
async def test_refused_file_leaves_nothing(
    name: str,
    body: bytes,
    status: int,
    code: str,
    teacher: httpx.AsyncClient,
    mine: Class,
    db: AsyncSession,
    settings: Settings,
) -> None:
    reply = await upload(teacher, mine.lesson, name, body)
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)
    assert await events(db) == []
    assert list(settings.storage_dir.iterdir()) == []


async def test_name_with_a_path_stays_in_the_storage_folder(
    teacher: httpx.AsyncClient, mine: Class, settings: Settings
) -> None:
    reply = await upload(teacher, mine.lesson, "../../../tmp/evil.md", TEXT)
    assert reply.json()["original_name"] == "evil.md"
    (file,) = settings.storage_dir.iterdir()
    assert "evil" not in file.name


async def test_slow_upload_does_not_hold_a_database_connection(
    teacher: httpx.AsyncClient, mine: Class, app: FastAPI
) -> None:
    pool = app.state.session_factory.kw["bind"].sync_engine.pool
    before, during = pool.checkedout(), []

    async def body() -> AsyncIterator[bytes]:
        for part in (TEXT, TEXT):
            during.append(pool.checkedout())
            yield part

    reply = await teacher.post(
        f"/api/lessons/{mine.lesson.id}/materials",
        content=body(),
        headers={"Content-Disposition": "attachment; filename*=UTF-8''a.md"},
    )
    assert reply.status_code == 202
    assert during == [before, before]


async def test_outsider_is_refused_before_the_file_is_read(
    login: Login, make_user: MakeUser, mine: Class, db: AsyncSession
) -> None:
    other = await login((await make_class(db, make_user, "b")).teacher)
    read = False

    async def body() -> AsyncIterator[bytes]:
        nonlocal read
        read = True
        yield TEXT

    reply = await other.post(
        f"/api/lessons/{mine.lesson.id}/materials",
        content=body(),
        headers={"Content-Disposition": "attachment; filename*=UTF-8''a.md"},
    )
    assert reply.status_code == 404
    assert not read


async def test_broken_file_fails_with_a_reason_and_can_be_retried(
    teacher: httpx.AsyncClient, mine: Class, app: FastAPI, db: AsyncSession
) -> None:
    body = (FILES / "no_text.pdf").read_bytes()
    material = (await upload(teacher, mine.lesson, "scan.pdf", body)).json()
    url = f"/api/materials/{material['id']}"
    assert (await teacher.post(f"{url}/retry")).json()["error"]["code"] == "not_failed"
    await process(app, material["id"])
    failed = (await teacher.get(url)).json()
    assert (failed["status"], failed["error_code"]) == ("failed", "no_text")

    replies = await asyncio.gather(*(teacher.post(f"{url}/retry") for _ in range(3)))
    assert sorted(r.status_code for r in replies) == [202, 409, 409]
    assert len(await events(db)) == 2


async def test_repeated_event_does_not_duplicate_fragments(
    teacher: httpx.AsyncClient, mine: Class, app: FastAPI, db: AsyncSession
) -> None:
    material = (await upload(teacher, mine.lesson, "a.md", TEXT)).json()
    await asyncio.gather(*(process(app, material["id"]) for _ in range(3)))
    await process(app, material["id"])
    assert await db.scalar(select(func.count()).select_from(Chunk)) == 1

    # Processing from the start again, for example after a change in the way of splitting.
    await db.execute(update(Material).values(status=Status.QUEUED, error_code=None))
    await db.commit()
    await process(app, material["id"])
    assert await db.scalar(select(func.count()).select_from(Chunk)) == 1


async def test_file_deleted_during_processing_stays_deleted(
    teacher: httpx.AsyncClient,
    mine: Class,
    app: FastAPI,
    db: AsyncSession,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    material = (await upload(teacher, mine.lesson, "a.md", TEXT)).json()
    real = processing.extract_in_subprocess

    async def read_then_delete(*args: Any) -> Any:
        blocks = await real(*args)
        assert (await teacher.delete(f"/api/materials/{material['id']}")).status_code == 204
        return blocks

    monkeypatch.setattr(processing, "extract_in_subprocess", read_then_delete)
    await process(app, material["id"])
    assert await db.scalar(select(func.count()).select_from(Chunk)) == 0
    assert list(settings.storage_dir.iterdir()) == []


async def test_reader_does_not_get_our_passwords(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_DATABASE_URL", "postgresql+asyncpg://u:top-secret@h/x")
    real, seen = asyncio.create_subprocess_exec, {}

    async def spy(*args: str, **options: Any) -> asyncio.subprocess.Process:
        seen.update(options["env"])
        return await real(*args, **options)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    path = settings.storage_dir / "file"
    path.write_bytes(TEXT)
    assert await processing.extract_in_subprocess(path, Kind.MARKDOWN, 20)
    assert set(seen) == {"PATH", "PYTHONDONTWRITEBYTECODE"}


async def test_reader_that_is_too_slow_is_killed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, started = asyncio.create_subprocess_exec, []

    async def sleeper(*_: str, **options: Any) -> asyncio.subprocess.Process:
        started.append(await real("sleep", "30", **options))
        return started[0]

    monkeypatch.setattr(asyncio, "create_subprocess_exec", sleeper)
    path = settings.storage_dir / "file"
    path.write_bytes(TEXT)
    with pytest.raises(ExtractError, match="too_slow"):
        await processing.extract_in_subprocess(path, Kind.MARKDOWN, 1)
    with pytest.raises(ProcessLookupError):
        os.kill(started[0].pid, 0)


async def test_missing_file_is_a_permanent_error(app: FastAPI, mine: Class) -> None:
    async with app.state.session_factory() as db:
        await db.execute(update(Material).values(status=Status.QUEUED, error_code=None))
        await db.commit()
        await process(app, str(mine.material.id))
        assert await db.scalar(select(Material.error_code)) == "file_missing"


async def test_unavailable_disk_is_a_temporary_error(settings: Settings) -> None:
    # A folder instead of a file: opening it fails in the same way as a broken disk.
    path = settings.storage_dir / "folder"
    path.mkdir()
    try:
        with pytest.raises(IsADirectoryError):
            await processing.extract_in_subprocess(path, Kind.MARKDOWN, 20)
    finally:
        path.rmdir()


async def test_stuck_tasks_are_found(app: FastAPI, mine: Class, db: AsyncSession) -> None:
    sessions = app.state.session_factory
    limits = {"processing": timedelta(minutes=30), "queued": timedelta(hours=1)}

    async def put(status: Status, minutes: int) -> tuple[int, int]:
        ago = func.now() - timedelta(minutes=minutes)
        await db.execute(
            update(Material).values(status=status, error_code=None, status_changed_at=ago)
        )
        await db.commit()
        return await recover_stuck(sessions, **limits)

    assert await put(Status.PROCESSING, 29) == (0, 0)
    assert await put(Status.QUEUED, 59) == (0, 0)
    assert await put(Status.PROCESSING, 31) == (1, 0)
    assert await db.scalar(select(Material.error_code)) == "interrupted"
    # The event was only late: it still brings the file to the end.
    app.state.storage.path(mine.material.storage_key).write_bytes(TEXT)
    await process(app, str(mine.material.id))
    assert await db.scalar(select(Material.status)) == Status.READY
    assert await put(Status.QUEUED, 61) == (0, 1)
    assert await recover_stuck(sessions, **limits) == (0, 0)
    assert len(await events(db)) == 1


async def test_database_keeps_material_and_course_consistent(
    make_user: MakeUser, mine: Class, db: AsyncSession
) -> None:
    """A fragment of one course must never be found in the search of another."""
    other = await make_class(db, make_user, "b")
    with pytest.raises(Exception, match="fk_materials_lesson_id_lessons"):
        await db.execute(
            text("UPDATE materials SET course_id = :course WHERE id = :id"),
            {"course": other.course.id, "id": mine.material.id},
        )
    await db.rollback()


async def test_demo_course_is_created_once(app: FastAPI, db: AsyncSession) -> None:
    await seed_demo(db, PASSWORD)
    storage = app.state.storage
    assert await seed_course(db, storage, limit=1024 * 1024) is True
    assert await seed_course(db, storage, limit=1024 * 1024) is False
    materials = list(await db.scalars(select(Material)))
    assert sorted(m.original_name for m in materials) == sorted(file for _, file in LESSONS)
    for material in materials:
        await process(app, str(material.id))
        await db.refresh(material)
        assert material.status == Status.READY, material.original_name
    # One of each kind, and enough similar fragments for an honest test of the search.
    assert {m.kind for m in materials} == set(Kind)
    assert (await db.scalar(select(func.count()).select_from(Chunk)) or 0) >= 80
