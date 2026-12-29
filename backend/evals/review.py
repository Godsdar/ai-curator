"""The sheet for the owner, and the way back from its ticks to the data: make approve

Nobody but the owner ticks anything here. A tick counts only next to the text it was put for: if
the reference has changed since then, it must be read again.
"""

import json
import re
from pathlib import Path

from evals.dataset import (
    DATA,
    Homework,
    Question,
    Work,
    ai_checked,
    load_homework,
    load_questions,
)
from evals.stand import say

SHEET = Path(__file__).parent / "REVIEW.md"
# Ends only at a heading of our own: a note of the owner may contain anything.
_BLOCK = re.compile(
    r"^### ([a-z]\d+)\n(.*?)(?=^### [a-z]\d+\n|^## (?:Вопросы, на|Домашняя работа «)|\Z)",
    re.DOTALL | re.MULTILINE,
)
_TICK = re.compile(r"^- \[([ xXхХ])\] Проверено\n", re.MULTILINE)
_NOTE = "**Замечание:**"

INTRO = """\
# Проверка эталонов

Вопросы, ответы и баллы здесь подготовил ИИ, и он же по вашей просьбе проверил их ещё раз. Крестики
ниже ставите только вы. Пока их нет, оценка качества показывает совпадение с эталонами от ИИ.

Как проверять:

1. Прочитайте вопрос и цитату. Цитата должна отвечать на вопрос. Для вопросов без ответа проверьте,
   что в курсе об этом правда не сказано.
2. Для домашних работ поставьте свой балл в уме и сравните с эталоном.
3. Если всё верно, поставьте крестик: `- [x] Проверено`.
4. Если нет, крестик не ставьте, а напишите после слова «Замечание», что исправить. Сам текст
   эталона здесь не меняйте: он хранится в `data/questions.json` и `data/homework.json`.
5. Сохраните файл и выполните `make approve`. Крестики перейдут в данные, замечания останутся здесь.
   Отчёт пересчитается без новых запросов к модели.

Если эталон потом изменится, его крестик снимется, и пункт нужно будет прочитать ещё раз.
Вопросы из `data/tuning.json` проверять не нужно: на них подобраны настройки, в отчёт они не входят.
"""


def update(data: Path, sheet: Path) -> list[str]:
    """Returns the ids of the items whose ticks were not taken because their text is different."""
    questions, homework = load_questions(folder=data), load_homework(data)
    bodies = {q.id: _question(q) for q in questions}
    bodies |= {w.id: _work(w, homework) for w in homework.works}
    old = sheet.read_text("utf-8") if sheet.exists() else ""
    ticked, notes, changed = set(), {}, []
    for item_id, block in _BLOCK.findall(old):
        tick = _TICK.search(block)
        body, _, note = _TICK.sub("", block).partition(_NOTE)
        notes[item_id] = note.strip()
        if body.strip() != bodies.get(item_id, "").strip():
            changed.append(item_id)
        elif tick and tick[1] != " ":
            ticked.add(item_id)
    if changed:
        # The owner may have corrected the text right in the sheet. That must not disappear.
        sheet.with_suffix(".before.md").write_text(old, "utf-8")

    _approve(data / "questions.json", ticked)
    _approve(data / "homework.json", ticked)

    def block_of(item_id: str) -> str:
        tick, note = "x" if item_id in ticked else " ", notes.get(item_id, "")
        return (
            f"### {item_id}\n\n- [{tick}] Проверено\n\n{bodies[item_id]}\n\n{_NOTE} {note}".rstrip()
        )

    again = len(ai_checked(questions, homework, data))
    parts = [INTRO.rstrip()]
    total = len(bodies)
    parts += [f"Проверено: {len(ticked)} из {total}. Повторно проверил ИИ: {again} из {total}."]
    parts += ["## Вопросы, на которые в материалах есть ответ"]
    parts += [block_of(q.id) for q in questions if q.has_answer]
    parts += ["## Вопросы, на которые в материалах нет ответа"]
    parts += [block_of(q.id) for q in questions if not q.has_answer]
    for task in homework.tasks:
        parts += [f"## Домашняя работа «{task.title}»", f"Задание:\n\n{_quoted(task.instructions)}"]
        parts += [
            "\n".join(f"- {c.title}, до {c.max_score}: {c.description}" for c in task.criteria)
        ]
        parts += [block_of(w.id) for w in homework.works if w.task == task.id]
    sheet.write_text("\n\n".join(parts) + "\n", "utf-8")
    return changed


def _question(question: Question) -> str:
    if not question.has_answer:
        return f"**Вопрос:** {question.question}\n\n**Почему нет ответа:** {question.why_no_answer}"
    quotes = "\n".join(f"- `{e.file}`: «{_one_line(e.quote)}»" for e in question.evidence)
    return (
        f"**Вопрос:** {question.question}\n\n**Ответ:** {question.answer}\n\n"
        f"**Где это в курсе** (достаточно любой цитаты):\n\n{quotes}"
    )


def _work(work: Work, homework: Homework) -> str:
    criteria = homework.task_of(work).criteria
    scores = "\n".join(f"| {c.title} | {work.scores[c.id]} | {c.max_score} |" for c in criteria)
    total = f"| Всего | {sum(work.scores.values())} | {sum(c.max_score for c in criteria)} |"
    return (
        f"**Работа ученика:**\n\n{_quoted(work.text)}\n\n"
        f"| Критерий | Балл | Из |\n|---|---|---|\n{scores}\n{total}\n\n**Почему:** {work.reason}"
    )


def _quoted(text: str) -> str:
    """Four signs: the work itself may contain a block of code, and a heading inside is not ours."""
    return "~~~~text\n" + "\n".join(f" {line}".rstrip() for line in text.splitlines()) + "\n~~~~"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _approve(path: Path, ticked: set[str]) -> None:
    data = json.loads(path.read_text("utf-8"))
    for item in data["works"] if isinstance(data, dict) else data:
        item["approved"] = item["id"] in ticked
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


if __name__ == "__main__":
    from evals import report

    for item_id in update(DATA, SHEET):
        say(f"{item_id}: текст не совпадает с данными, прочитайте этот пункт ещё раз")
    questions, homework = load_questions(), load_homework()
    approved = sum(item.approved for item in (*questions, *homework.works))
    say(f"Проверено: {approved} из {len(questions) + len(homework.works)}. Файл: {SHEET}")
    report.write(report.HERE / "results", questions, homework)
