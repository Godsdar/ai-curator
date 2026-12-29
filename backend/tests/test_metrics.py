"""What Prometheus sees: the numbers are right, and nothing personal is among them."""

import asyncio
import re
import socket
import ssl
import subprocess
import sys
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI
from prometheus_client import generate_latest
from redis.exceptions import ConnectionError as RedisDown
from sqlalchemy.ext.asyncio import AsyncSession

from app.chat import service
from app.chat.answering import Answering, Question
from app.chat.models import Thread
from app.chat.schemas import QuestionIn
from app.core.config import Settings
from app.core.metrics import serve_metrics
from app.llm.base import LLMUnavailable, Prompt
from app.llm.models import Models
from app.llm.ollama import Ollama
from app.llm.tables import LlmCall
from app.messaging.models import OutboxEvent
from app.scheduler import measure, measure_certificate
from app.users.models import User
from mocks.ollama import FakeOllama
from tests.conftest import Login, MakeUser, metric
from tests.school import add_material, make_class
from tests.test_chat import INDEX, Chat

QUESTION = "Что ускоряет индекс?"
RESULTS = [
    ("complete", ""),
    ("failed", ""),
    ("interrupted", ""),
    ("refused", "no_material"),
    ("refused", "no_answer"),
    ("refused", "no_citation"),
]


def answers() -> dict[tuple[str, str], float]:
    return {(a, b): metric("answers_total", result=a, reason=b) for a, b in RESULTS}


def requests(method: str, route: str, status: int) -> float:
    return metric("http_request_seconds_count", method=method, route=route, status=str(status))


@pytest.fixture
async def chat(login: Login, db: AsyncSession, make_user: MakeUser) -> Chat:
    mine = await make_class(db, make_user, "a")
    await add_material(db, mine.lesson, INDEX)
    client = await login(mine.student)
    reply = await client.post(f"/api/courses/{mine.course.id}/threads")
    return Chat(client, reply.json()["id"])


async def test_requests_are_counted_by_template_and_known_methods(
    client: httpx.AsyncClient,
) -> None:
    route = "/api/admin/users/{user_id}"
    before = requests("PATCH", route, 401), requests("other", "/api/health/live", 405)
    for _ in range(2):
        await client.patch(f"/api/admin/users/{uuid.uuid4()}", json={})
    # The method is a word chosen by the client. A thousand words must not become a thousand rows.
    for word in ("AAAA", "BBBB"):
        assert (await client.request(word, "/api/health/live")).status_code == 405
    after = requests("PATCH", route, 401), requests("other", "/api/health/live", 405)
    assert after == (before[0] + 2, before[1] + 2)
    assert "AAAA" not in generate_latest().decode()


@pytest.mark.parametrize(
    ("question", "reply", "result"),
    [
        (QUESTION, None, ("complete", "")),
        ("Погода завтра", None, ("refused", "no_material")),
        (QUESTION, "НЕТ_ОТВЕТА", ("refused", "no_answer")),
        (QUESTION, "Индекс ускоряет поиск.", ("refused", "no_citation")),
    ],
)
async def test_answer_is_counted_once_with_its_result(
    question: str, reply: str | None, result: tuple[str, str], chat: Chat, llm: FakeOllama
) -> None:
    if reply:
        llm.reply = lambda _: reply
    before = answers()
    await chat.ask(question)
    assert answers() == before | {result: before[result] + 1}


async def test_failed_answer_is_counted(chat: Chat, llm: FakeOllama) -> None:
    llm.is_down = True
    before = answers()
    await chat.ask(QUESTION)
    assert answers() == before | {("failed", ""): before["failed", ""] + 1}


@pytest.mark.parametrize(
    ("last_event", "result"),
    # A page closed after the answer was saved: the student will find it, nothing is lost.
    [("delta", "interrupted"), ("citation", "complete")],
)
async def test_closed_page_is_counted_once(
    last_event: str, result: str, chat: Chat, app: FastAPI, settings: Settings
) -> None:
    before = answers()
    state = app.state
    answering = Answering(state.session_factory, state.redis, state.models, settings)
    question = await _ask(chat, app)
    events = answering.run(question)
    async for event in events:
        if event.name == last_event:
            break
    await events.aclose()  # type: ignore[attr-defined]
    assert answers() == before | {(result, ""): before[result, ""] + 1}


async def _ask(chat: Chat, app: FastAPI) -> Question:
    async with app.state.session_factory() as db:
        thread = await db.get_one(Thread, uuid.UUID(chat.thread_id))
        user = await db.get_one(User, thread.student_id)
        data = QuestionIn(text=QUESTION, client_message_id=uuid.uuid4())
        return await service.ask(db, user, thread, data)


async def test_cache_reads_are_counted(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    def reads() -> list[float]:
        pairs = [(k, r) for k in ("vector", "answer") for r in ("hit", "miss")]
        return [metric("cache_reads_total", kind=kind, result=result) for kind, result in pairs]

    before = reads()
    await chat.ask(QUESTION)
    course = (await chat.client.get("/api/courses")).json()["items"][0]["id"]
    thread = (await chat.client.post(f"/api/courses/{course}/threads")).json()["id"]
    second = Chat(chat.client, thread)
    await second.ask(QUESTION)
    assert [b - a for a, b in zip(before, reads(), strict=True)] == [1, 1, 1, 1]

    # Without Redis nothing is read, so nothing is a miss.
    async def down(*_: object) -> None:
        raise RedisDown

    before = reads()
    monkeypatch.setattr("redis.asyncio.Redis.get", down)
    await second.ask(QUESTION)
    assert reads() == before


async def test_call_of_a_model_is_measured(app: FastAPI) -> None:
    models: Models = app.state.models
    async with httpx.AsyncClient() as http:
        # The price depends only on the name of the model.
        provider = Ollama(http, "claude-opus-5-6")
        labels = {"model": provider.model, "purpose": "test"}

        def numbers() -> list[float]:
            return [
                metric("llm_tokens_total", **labels, direction="input"),
                metric("llm_tokens_total", **labels, direction="output"),
                metric("llm_cost_usd_total", **labels),
                metric("llm_first_text_seconds_count", **labels),
                metric("llm_call_seconds_count", **labels, status="ok"),
                metric("llm_call_seconds_count", **labels, status="http_529"),
            ]

        before = numbers()
        prompt = Prompt(system="", user="", version="test")
        async with models.call("test", provider, prompt) as call:
            call.got_text()
            call.usage.input_tokens, call.usage.output_tokens = 1000, 200
        with pytest.raises(LLMUnavailable):
            async with models.call("test", provider, prompt):
                raise LLMUnavailable("http_529")
    difference = [b - a for a, b in zip(before, numbers(), strict=True)]
    assert difference == pytest.approx([1000, 200, 0.008, 1, 1, 1])


async def test_numbers_of_the_school(app: FastAPI, db: AsyncSession, make_user: MakeUser) -> None:
    async def numbers() -> tuple[float, ...]:
        await measure(app.state.session_factory)
        names = ("outbox_events", "outbox_oldest_seconds", "handoffs_open", "llm_cost_today_usd")
        return tuple(metric(name) for name in names)

    assert await numbers() == (0, 0, 0, 0)

    def call(created_at: datetime, cost: float) -> LlmCall:
        return LlmCall(
            purpose="chat", provider="anthropic", model="m", prompt_version="1", input_tokens=1,
            output_tokens=1, cost_usd=cost, latency_ms=1, status="ok", created_at=created_at,
        )  # fmt: skip

    now = datetime.now(UTC)
    await make_class(db, make_user, "a")  # with one open question to the teacher
    db.add_all(
        [
            OutboxEvent(topic="t", payload={}, created_at=now - timedelta(minutes=5)),
            OutboxEvent(topic="t", payload={}, created_at=now - timedelta(minutes=1)),
            OutboxEvent(
                topic="t", payload={}, created_at=now - timedelta(hours=5), published_at=now
            ),
            call(now, 1.25),
            call(now - timedelta(days=1), 100),
        ]
    )
    await db.commit()
    events, age, handoffs, spent = await numbers()
    assert (events, handoffs, spent) == (2, 1, 1.25)
    assert 300 <= age < 330


async def test_nothing_personal_in_the_metrics(chat: Chat, app: FastAPI) -> None:
    await chat.ask("Я Айгерим, пишите на aigerim@mail.example: что ускоряет индекс?")
    await chat.client.get(f"/api/courses/{uuid.uuid4()}?email=aigerim@mail.example")
    await chat.client.get("/api/нет-такого-адреса")
    await measure(app.state.session_factory)
    lines = [x for x in generate_latest().decode().splitlines() if not x.startswith("#")]
    text = "\n".join(lines)
    assert "curator_answers_total" in text
    assert "@" not in text
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}", text)
    assert not re.search("[а-яё]", text, re.IGNORECASE)


async def test_metrics_have_their_own_port(client: httpx.AsyncClient) -> None:
    assert (await client.get("/metrics")).status_code == 404
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    serve_metrics(port)

    def read() -> str:
        reply = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics")
        body: bytes = reply.read()
        return body.decode()

    assert "curator_http_request_seconds_bucket" in await asyncio.to_thread(read)


async def test_expiry_of_the_certificate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ends = datetime.now(UTC).replace(microsecond=0) + timedelta(days=30)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(datetime.now(UTC) - timedelta(days=1))
        .not_valid_after(ends)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "cert.pem"
    pem.write_bytes(
        certificate.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(pem)
    server = await asyncio.start_server(lambda _, w: w.close(), "127.0.0.1", 0, ssl=context)
    port = server.sockets[0].getsockname()[1]

    async def measured() -> float:
        await measure_certificate("localhost", port)
        return metric("certificate_ends_timestamp_seconds", host="localhost")

    # Not trusted, trusted, and no server at all.
    assert await measured() == 0
    monkeypatch.setenv("SSL_CERT_FILE", str(pem))
    assert await measured() == ends.timestamp()
    server.close()
    await server.wait_closed()
    assert await measured() == 0


def test_counters_start_from_zero() -> None:
    """Without a zero the first failure is invisible, and a cache that never helps is "no data"."""
    code = "import app.chat.answering, prometheus_client as p; print(p.generate_latest().decode())"
    # A fresh process: in this one other tests have counted something already.
    page = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)  # noqa: S603
    for line in (
        'curator_answers_total{reason="",result="failed"} 0.0',
        'curator_cache_reads_total{kind="answer",result="hit"} 0.0',
        'curator_cache_reads_total{kind="vector",result="hit"} 0.0',
    ):
        assert line in page.stdout
