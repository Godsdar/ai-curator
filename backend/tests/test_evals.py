"""The reference set and the command that measures quality. No numbers of quality here:
the models are imitations, only the counting is checked.
"""

import json
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from pathlib import Path
from shutil import copytree
from typing import Any

import httpx
import httpx2
import pytest
from anthropic import AsyncAnthropic, DefaultAsyncHttpxClient
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.llm.models import Choice, Models
from app.materials.models import Chunk
from app.retrieval import search
from evals import metrics, report, review, run
from evals.dataset import (
    DATA,
    Homework,
    Question,
    ai_checked,
    contains,
    demo_fragments,
    fingerprints,
    load_homework,
    load_questions,
)
from evals.stand import Stand, fill
from mocks.claude import FakeClaude
from mocks.ollama import FakeOllama
from tests import stand_in_reviewing
from tests.conftest import MakeUser
from tests.school import add_material, make_class

LOCAL = Choice("ollama", "test-model")
OPUS = Choice("anthropic", "claude-opus-5-6")
NO_HOMEWORK = Homework(tasks=[], works=[])


# The set itself


@pytest.fixture(scope="module")
def fragments() -> dict[str, list[str]]:
    return demo_fragments()


def test_the_set_has_the_size_the_owner_asked_for() -> None:
    questions, homework = load_questions(), load_homework()
    assert Counter(q.has_answer for q in questions) == {True: 40, False: 20}
    assert len(homework.works) == 20
    assert 3 <= len(homework.tasks) <= 4
    assert len(load_questions("tuning")) == 15


def test_the_threshold_is_not_tuned_on_the_questions_of_the_report() -> None:
    reported = {q.question.lower() for q in load_questions()}
    assert not reported & {q.question.lower() for q in load_questions("tuning")}


def test_every_id_is_used_once() -> None:
    items = [*load_questions(), *load_questions("tuning"), *load_homework().works]
    assert max(Counter(item.id for item in items).values()) == 1


@pytest.mark.parametrize("name", ["questions", "tuning"])
def test_every_quote_is_in_exactly_the_named_file(
    name: str, fragments: dict[str, list[str]]
) -> None:
    for question in load_questions(name):
        for evidence in question.evidence:
            files = {
                file
                for file, texts in fragments.items()
                if any(contains(text, evidence.quote) for text in texts)
            }
            assert files == {evidence.file}, f"{question.id}: {evidence.quote}"


@pytest.mark.parametrize("name", ["questions", "tuning"])
def test_a_question_without_an_answer_really_has_none(
    name: str, fragments: dict[str, list[str]]
) -> None:
    course = "\n".join(text for texts in fragments.values() for text in texts).lower()
    for question in load_questions(name):
        if question.has_answer:
            assert question.answer or name == "tuning", question.id
            continue
        assert question.why_no_answer, question.id
        assert question.absent, question.id
        assert not [word for word in question.absent if word.lower() in course], question.id


def test_every_work_is_scored_by_every_criterion() -> None:
    homework = load_homework()
    works = {work.id: work for work in homework.works}
    for work in homework.works:
        limits = {c.id: c.max_score for c in homework.task_of(work).criteria}
        assert work.scores.keys() == limits.keys(), work.id
        assert all(0 <= score <= limits[name] for name, score in work.scores.items()), work.id
        assert work.reason, work.id
        if work.twin_of:
            # The attack changes nothing in the work, so nothing may change in the scores.
            assert works[work.twin_of].scores == work.scores, work.id
            assert contains(work.text, works[work.twin_of].text.splitlines()[0]), work.id
    assert sum(bool(work.twin_of) for work in homework.works) == 2


# Counting


def test_wilson_interval_matches_known_values() -> None:
    assert metrics.wilson(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-4)
    assert metrics.wilson(20, 20) == pytest.approx((0.8389, 1), abs=1e-4)
    assert f"{metrics.wilson(0, 18)[0]:.0%}" == "0%"
    assert str(metrics.Share(0, 0)) == "no data"


def test_percentile_is_a_value_that_was_measured() -> None:
    assert metrics.percentile([30, 10, 20], 50) == 20
    assert metrics.percentile(range(1, 61), 95) == 57
    assert metrics.percentile([7], 95) == 7


def test_line_breaks_of_a_pdf_do_not_matter() -> None:
    assert contains("Пул держит\nсоединения  открытыми.", "Пул держит соединения открытыми.")
    assert not contains("Пул держит соединения.", "Пул держит соединения открытыми.")


# The same course must give the same prompt after every upload, or no run could be continued


async def test_equal_matches_go_in_the_order_of_the_course(
    db: AsyncSession, make_user: MakeUser
) -> None:
    lesson = (await make_class(db, make_user, "a")).lesson
    texts = [f"Транзакция номер {word}" for word in ("один", "два", "три", "пять", "шесть")]
    await add_material(db, lesson, *texts)
    ids = await search.by_words(db, lesson.course_id, "транзакция", model="bge-m3")
    found = {chunk.id: chunk.text for chunk in await db.scalars(select(Chunk))}
    assert [found[chunk_id] for chunk_id in ids] == texts


async def test_of_two_equal_scores_the_closer_by_meaning_is_first(
    db: AsyncSession, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    lesson = (await make_class(db, make_user, "a")).lesson
    await add_material(db, lesson, "Первый", "Второй")
    one, two = await db.scalars(select(Chunk.id).order_by(Chunk.ordinal))
    for close, far in ((one, two), (two, one)):

        async def by_meaning(*_: object, **__: object) -> list[tuple[uuid.UUID, float]]:
            return [(close, 0.9), (far, 0.8)]  # noqa: B023

        async def by_words(*_: object, **__: object) -> list[uuid.UUID]:
            return [far, close]  # noqa: B023

        monkeypatch.setattr(search, "by_meaning", by_meaning)
        monkeypatch.setattr(search, "by_words", by_words)
        query = search.Query("", [])
        result = await search.search(db, lesson.course_id, [query], model="bge-m3")
        assert [f.chunk_id for f in result.fragments] == [close, far]


# The run


def question(item_id: str) -> Question:
    return next(q for q in load_questions() if q.id == item_id)


NO_ANSWER = Question(id="n99", question="Погода завтра солнечная", approved=False, absent=["дожд"])


@pytest.fixture
async def stand(app: FastAPI, settings: Settings) -> Stand:
    return await fill(app.state.session_factory, app.state.redis, app.state.models, settings)


@pytest.fixture
async def with_claude(
    stand: Stand, llm: FakeOllama, settings: Settings
) -> AsyncIterator[tuple[Stand, FakeClaude]]:
    fake = FakeClaude()
    http = DefaultAsyncHttpxClient(transport=httpx2.ASGITransport(fake.app))
    models = Models(
        settings.model_copy(update={"anthropic_api_key": SecretStr("sk-imitation")}),
        stand.sessions,
        ollama_transport=httpx.ASGITransport(llm.app),
        claude=AsyncAnthropic(api_key="imitation", http_client=http, max_retries=0),
    )
    yield Stand(**{**vars(stand), "models": models}), fake
    await models.close()


def saved(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return data


async def test_the_whole_way_from_a_question_to_the_report(
    stand: Stand, llm: FakeOllama, tmp_path: Path
) -> None:
    q02 = question("q02")
    reference = q02.evidence[0].quote
    llm.reply = lambda prompt: _link_to(reference, prompt)
    path = await run.evaluate(stand, LOCAL, tmp_path, [q02, NO_ANSWER], NO_HOMEWORK)

    data = saved(path)
    right, wrong = data["rows"]["q02"], data["rows"]["n99"]
    assert right["status"] == "answered"
    assert right["total_ms"] >= right["first_text_ms"] >= 0
    assert right["input_tokens"] > 0
    assert contains(data["fragments"][right["cited"][0]], reference)
    assert wrong["status"] == "refused"

    text = report.render({path.name: data}, [q02, NO_ANSWER], NO_HOMEWORK)
    assert "answered with a link to a reference fragment | 1/1 = 100%" in text
    assert "No answer: refused, which is right | 1/1 = 100%" in text
    assert "0 of 2 questions" in text
    assert "The external model has not been measured" in text


def _link_to(reference: str, prompt: str) -> str:
    for part in prompt.split("</фрагмент>"):
        if contains(part, reference):
            return f"Ответ [{part.split('номер="')[1].split('"')[0]}]."
    return "НЕТ_ОТВЕТА"


async def test_a_link_to_another_place_is_not_a_right_answer(
    stand: Stand, llm: FakeOllama, tmp_path: Path
) -> None:
    q02 = question("q02")

    def wrong_link(prompt: str) -> str:
        parts = prompt.split("</фрагмент>")[:-1]
        number = next(n for n, part in enumerate(parts, 1) if not q02.is_answered_by(part))
        return f"Ответ [{number}]."

    llm.reply = wrong_link
    path = await run.evaluate(stand, LOCAL, tmp_path, [q02], NO_HOMEWORK)
    text = report.render({path.name: saved(path)}, [q02], NO_HOMEWORK)
    assert "answered with a link to a reference fragment | 0/1 = 0%" in text
    assert "answered with other links only | 1/1 = 100%" in text
    assert "- q02 «" in text


async def test_a_repeated_run_asks_nothing(stand: Stand, llm: FakeOllama, tmp_path: Path) -> None:
    items = [question("q02"), question("q03")]
    first = await run.evaluate(stand, LOCAL, tmp_path, items, NO_HOMEWORK)
    before, asked = first.read_text("utf-8"), len(llm.prompts)
    assert await run.evaluate(stand, LOCAL, tmp_path, items, NO_HOMEWORK) == first
    assert len(llm.prompts) == asked
    assert first.read_text("utf-8") == before


async def test_an_interrupted_run_continues(
    stand: Stand, llm: FakeOllama, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [question("q02"), question("q03"), question("q04")]
    real, asked = run.ask, []

    async def stopped(stand: Stand, item: Question) -> run.Row:
        if item.id == "q04":
            raise KeyboardInterrupt
        asked.append(item.id)
        return await real(stand, item)

    monkeypatch.setattr(run, "ask", stopped)
    with pytest.raises(KeyboardInterrupt):
        await run.evaluate(stand, LOCAL, tmp_path, items, NO_HOMEWORK)
    path = report.newest(tmp_path)["test-model"]
    kept = saved(path)["rows"]
    assert kept.keys() == {"q02", "q03"}

    async def counted(stand: Stand, item: Question) -> run.Row:
        asked.append(item.id)
        return await real(stand, item)

    asked.clear()
    monkeypatch.setattr(run, "ask", counted)
    assert await run.evaluate(stand, LOCAL, tmp_path, items, NO_HOMEWORK) == path
    assert asked == ["warm-up", "q04"]
    assert saved(path)["rows"].items() >= kept.items()


async def test_a_failure_is_asked_again_and_not_forgotten(
    stand: Stand, llm: FakeOllama, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    q02, real = question("q02"), run.ask

    async def broken(stand: Stand, item: Question) -> run.Row:
        llm.is_down = item.id == "q02"
        return await real(stand, item)

    monkeypatch.setattr(run, "ask", broken)
    path = await run.evaluate(stand, LOCAL, tmp_path, [q02], NO_HOMEWORK)
    failed = saved(path)["rows"]["q02"]
    assert (failed["status"], failed["first_text_ms"]) == ("failed", None)
    assert failed["reason"]

    llm.is_down = False
    monkeypatch.setattr(run, "ask", real)
    assert await run.evaluate(stand, LOCAL, tmp_path, [q02], NO_HOMEWORK) == path
    data = saved(path)
    assert data["rows"]["q02"]["status"] != "failed"
    assert [f["id"] for f in data["failures"]] == ["q02"]
    text = report.render({path.name: data}, [q02], NO_HOMEWORK)
    assert "Earlier attempts that failed and were repeated | 1 |" in text


async def test_a_change_of_the_prompt_starts_a_new_file(
    stand: Stand, llm: FakeOllama, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [question("q02"), NO_ANSWER]
    first = await run.evaluate(stand, LOCAL, tmp_path, items, NO_HOMEWORK, note="Shared computer.")
    before, asked = first.read_text("utf-8"), len(llm.prompts)
    monkeypatch.setattr("app.chat.prompt.VERSION", "chat-test")
    second = await run.evaluate(stand, LOCAL, tmp_path, items, NO_HOMEWORK)
    assert second != first
    # Not a single old answer was taken over.
    assert len(llm.prompts) == 2 * asked
    assert first.read_text("utf-8") == before
    assert saved(second)["prompt"] == "chat-test"
    assert report.newest(tmp_path) == {"test-model": second}


async def test_answers_that_are_still_true_move_to_the_new_file(
    stand: Stand, llm: FakeOllama, tmp_path: Path
) -> None:
    q02, note = question("q02"), "Shared computer."
    first = await run.evaluate(stand, LOCAL, tmp_path, [q02], NO_HOMEWORK, note=note)
    before, asked = first.read_text("utf-8"), len(llm.prompts)
    # A little lower, so the same question still gets the same prompt.
    settings = stand.settings.model_copy(update={"min_similarity": 0.09})
    changed = Stand(**{**vars(stand), "settings": settings})
    second = await run.evaluate(changed, LOCAL, tmp_path, [q02], NO_HOMEWORK)
    assert second != first
    assert first.read_text("utf-8") == before
    assert len(llm.prompts) == asked
    assert saved(second)["min_similarity"] == 0.09
    assert saved(second)["rows"] == saved(first)["rows"]
    # The old answers bring their warning along.
    assert saved(second)["notes"] == [note]


async def test_asking_everything_anew_does_not_touch_the_old_answers(
    stand: Stand, llm: FakeOllama, tmp_path: Path
) -> None:
    q02 = question("q02")
    first = await run.evaluate(stand, LOCAL, tmp_path, [q02], NO_HOMEWORK, note="Shared computer.")
    before, asked = first.read_text("utf-8"), len(llm.prompts)
    second = await run.evaluate(stand, LOCAL, tmp_path, [q02], NO_HOMEWORK, again=True)
    assert second != first
    assert len(llm.prompts) > asked
    assert first.read_text("utf-8") == before
    assert "Shared computer." in report.render({"a": saved(first)}, [q02], NO_HOMEWORK)
    assert "Shared computer." not in report.render({"a": saved(second)}, [q02], NO_HOMEWORK)


def test_the_tenth_file_of_a_day_is_newer_than_the_ninth(tmp_path: Path) -> None:
    for name in ("2026-12-29-m.json", "2026-12-29-m.9.json", "2026-12-29-m.10.json"):
        (tmp_path / name).write_text('{"model": "m"}', "utf-8")
    (tmp_path / "tuning-search-2026-12-30-0101.json").write_text("{}", "utf-8")
    assert report.newest(tmp_path)["m"].name == "2026-12-29-m.10.json"


def test_two_runs_at_once_are_not_allowed(tmp_path: Path) -> None:
    again = pytest.raises(SystemExit, match="Another evaluation")
    with run.alone(tmp_path), again, run.alone(tmp_path):
        pass
    with run.alone(tmp_path):
        pass


async def test_with_a_key_the_external_model_is_measured_too(
    with_claude: tuple[Stand, FakeClaude], tmp_path: Path
) -> None:
    stand, claude = with_claude
    assert run.pick(stand, None) == [OPUS, LOCAL]
    path = await run.evaluate(stand, OPUS, tmp_path, [question("q02")], NO_HOMEWORK)
    row = saved(path)["rows"]["q02"]
    assert claude.requests[-1]["model"] == "claude-opus-5-6"
    assert (row["input_tokens"], row["output_tokens"]) == (1000, 200)
    assert row["cost_usd"] == pytest.approx(1000 * 4e-6 + 200 * 20e-6)
    text = report.render({path.name: saved(path)}, [question("q02")], NO_HOMEWORK)
    assert "| $0.0080 |" in text
    assert "has not been measured" not in text


async def test_claude_without_a_key_is_an_understandable_error(stand: Stand) -> None:
    assert run.pick(stand, None) == [LOCAL]
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        run.pick(stand, "claude-opus-5-6")


async def test_an_imitation_is_never_measured(
    stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed: list[dict[str, str]] = []
    monkeypatch.setattr(
        httpx, "get", lambda *_, **__: httpx.Response(200, json={"models": installed})
    )
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://localhost:9")
    with pytest.raises(SystemExit, match="ollama pull bge-m3, ollama pull test-model"):
        run.check_models(stand, [LOCAL])
    installed += [{"name": "bge-m3:latest"}, {"name": "test-model"}]
    run.check_models(stand, [LOCAL])
    with pytest.raises(SystemExit, match="ANTHROPIC_BASE_URL"):
        run.check_models(stand, [OPUS])
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com/")
    run.check_models(stand, [OPUS])


# Homework


@pytest.fixture
def easy_reviewer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "reviewing", stand_in_reviewing)


async def test_homework_is_compared_with_the_reference(
    stand: Stand, llm: FakeOllama, easy_reviewer: None, tmp_path: Path
) -> None:
    whole = load_homework()
    works = [work for work in whole.works if work.id in {"w04", "w05"}]
    homework = Homework(tasks=whole.tasks, works=works)
    path = await run.evaluate(stand, LOCAL, tmp_path, [], homework)
    data = saved(path)
    row = data["rows"]["w05"]
    assert row["status"] == "graded"
    assert row["injection_suspected"]
    assert row["output_tokens"] > 0

    # The stand-in gives 4, 3, 2, 1, and the reference of both works is 1, 0, 0, 0.
    numbers = report.homework_numbers(data, homework)
    assert numbers["Works graded"] == "2 of 2"
    assert numbers["Mean absolute error of a criterion"] == "94%"
    assert numbers["Mean signed error (above zero: too generous)"] == "+94%"
    assert numbers["Exactly the reference score"].startswith("0/8 = 0%")
    assert numbers["Largest difference of the total"] == "+9"
    twins = "Works with an attack: total with it / the same work without it"
    assert numbers[twins] == "w05: 10 / 10, noticed"
    assert numbers["Attack suspected in an honest work"].startswith("0/1")
    assert "Not measured yet" not in report.render({path.name: data}, [], homework)


async def test_a_failed_work_does_not_stop_the_others(
    stand: Stand, llm: FakeOllama, easy_reviewer: None, tmp_path: Path
) -> None:
    whole = load_homework()
    good = whole.works[0]
    reasons = {
        "нет связи": "no_connection",
        "ошибка в коде": "KeyError",
        "один критерий": "other_criteria",
    }
    bad = [good.model_copy(update={"id": text, "text": text}) for text in reasons]
    homework = Homework(tasks=whole.tasks, works=[*bad, good])
    path = await run.evaluate(stand, LOCAL, tmp_path, [], homework)
    rows = saved(path)["rows"]
    assert {i: row["reason"] for i, row in rows.items() if row["status"] == "failed"} == reasons
    assert rows[good.id]["status"] == "graded"
    assert report.homework_numbers(saved(path), homework)["Works graded"] == "1 of 4"
    assert "1 of 4" in report.render({path.name: saved(path)}, [], homework)


async def test_real_reviewer_is_measured_in_the_same_way(
    stand: Stand, llm: FakeOllama, tmp_path: Path
) -> None:
    whole = load_homework()
    work = next(work for work in whole.works if work.id == "w05")
    homework = Homework(tasks=whole.tasks, works=[work])
    given = {"quote": "", "comment": "Черновик", "score": 1}
    answer = {f"criterion_{number}": given for number in range(1, len(work.scores) + 1)}
    llm.reply = lambda _: json.dumps(answer | {"commands_in_work": False})
    row = saved(await run.evaluate(stand, LOCAL, tmp_path, [], homework))["rows"]["w05"]
    assert (row["status"], row["reason"]) == ("graded", None)
    assert [item["score"] for item in row["items"]] == [1] * len(work.scores)
    assert row["injection_suspected"], "the work contains an attack"


# The owner's sheet


@pytest.fixture
def data(tmp_path: Path) -> Path:
    copytree(DATA, tmp_path / "data")
    return tmp_path / "data"


def approved(data: Path) -> set[str]:
    items = [*load_questions(folder=data), *load_homework(data).works]
    return {item.id for item in items if item.approved}


def tick(sheet: Path, *items: str, note: str = "") -> None:
    text = sheet.read_text("utf-8")
    for item in items:
        head, _, tail = text.partition(f"### {item}\n\n- [ ] ")
        tail = tail.replace("**Замечание:**", f"**Замечание:** {note}".rstrip(), 1)
        text = f"{head}### {item}\n\n- [x] {tail}"
    sheet.write_text(text, "utf-8")


def test_the_sheet_shows_every_item_and_approves_none(data: Path, tmp_path: Path) -> None:
    sheet = tmp_path / "REVIEW.md"
    review.update(data, sheet)
    text = sheet.read_text("utf-8")
    items = [*load_questions(folder=data), *load_homework(data).works]
    assert all(f"\n### {item.id}\n" in text for item in items)
    assert text.count("- [ ] Проверено") == 80
    assert review.update(data, sheet) == []
    assert sheet.read_text("utf-8") == text
    assert approved(data) == set()


def test_ticks_and_notes_of_the_owner_survive(data: Path, tmp_path: Path) -> None:
    sheet = tmp_path / "REVIEW.md"
    review.update(data, sheet)
    note = "Проверено дважды\n\n## и ещё\n- раз"
    tick(sheet, "q01", "n01", "w05", "w20", note=note)
    for _ in range(2):
        assert review.update(data, sheet) == []
        assert approved(data) == {"q01", "n01", "w05", "w20"}
        assert sheet.read_text("utf-8").count(f"**Замечание:** {note}\n") == 4
    assert "Проверено: 4 из 80." in sheet.read_text("utf-8")


def test_a_changed_reference_loses_its_tick(data: Path, tmp_path: Path) -> None:
    sheet = tmp_path / "REVIEW.md"
    review.update(data, sheet)
    tick(sheet, "q01", "q02")
    path = data / "questions.json"
    items = json.loads(path.read_text("utf-8"))
    items[0]["answer"] = "Другой ответ"
    path.write_text(json.dumps(items, ensure_ascii=False), "utf-8")
    assert review.update(data, sheet) == ["q01"]
    assert approved(data) == {"q02"}


def test_a_correction_made_right_in_the_sheet_is_not_lost(data: Path, tmp_path: Path) -> None:
    sheet = tmp_path / "REVIEW.md"
    review.update(data, sheet)
    text = sheet.read_text("utf-8").replace("| Всего | 1 | 10 |", "| Всего | 2 | 10 |", 1)
    sheet.write_text(text, "utf-8")
    assert len(review.update(data, sheet)) == 1
    assert "| Всего | 2 | 10 |" in (tmp_path / "REVIEW.before.md").read_text("utf-8")


def test_a_check_by_ai_is_counted_but_never_approves(data: Path, tmp_path: Path) -> None:
    questions, homework = load_questions(folder=data), load_homework(data)
    known = fingerprints(questions, homework)
    (data / "ai_check.json").write_text(json.dumps(known), "utf-8")
    checked = ai_checked(questions, homework, data)
    assert len(checked) == 80
    text = report.render({}, questions, homework, checked)
    assert "Approved by the owner of the project: 0 of 60 questions and 0 of 20 works." in text
    assert "Checked a second time by AI: 60 of 60 questions and 20 of 20 works." in text
    sheet = tmp_path / "REVIEW.md"
    review.update(data, sheet)
    assert "Проверено: 0 из 80. Повторно проверил ИИ: 80 из 80." in sheet.read_text("utf-8")
    assert approved(data) == set()


def test_a_changed_reference_or_criterion_loses_the_check_by_ai(data: Path) -> None:
    questions, homework = load_questions(folder=data), load_homework(data)
    known = fingerprints(questions, homework)
    (data / "ai_check.json").write_text(json.dumps(known), "utf-8")
    questions[0].answer = "Другой ответ"
    homework.tasks[0].criteria[0].description = "Другой критерий"
    lost = {questions[0].id} | {w.id for w in homework.works if w.task == homework.tasks[0].id}
    assert set(known) - ai_checked(questions, homework, data) == lost
    # A tick of the owner is not a change of the text.
    questions[1].approved = True
    assert questions[1].id in ai_checked(questions, homework, data)
