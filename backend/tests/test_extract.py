import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import docx
import pytest
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from app.materials import extract as extract_module
from app.materials import reader
from app.materials.chunks import split
from app.materials.extract import Block, ExtractError, extract
from app.materials.kinds import detect
from app.materials.models import Kind
from tests.school import FILES

MARKDOWN = """\
Вступление.

# Индексы

Индекс ускоряет поиск.

```sql
-- # это не заголовок
CREATE INDEX ON orders (customer_id);
```

## Частичные

| Вид | Когда |
|---|---|
| частичный | строк мало |

# Транзакции

- начало
- конец
"""


def test_markdown_keeps_headings_code_and_tables(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text(MARKDOWN)
    blocks = [(b.heading_path, b.text.splitlines()[0]) for b in extract(path, "markdown")]
    assert blocks == [
        ([], "Вступление."),
        (["Индексы"], "Индекс ускоряет поиск."),
        (["Индексы"], "```sql"),
        (["Индексы", "Частичные"], "| Вид | Когда |"),
        (["Транзакции"], "- начало"),
    ]


def test_docx_keeps_headings_and_tables(tmp_path: Path) -> None:
    document = docx.Document()
    document.add_heading("Индексы", 1)
    document.add_paragraph("Индекс ускоряет поиск.")
    document.add_heading("Частичные", 2)
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "вид", "когда"
    path = tmp_path / "file"
    document.save(str(path))
    assert detect(path, "урок.docx") == Kind.DOCX
    assert extract(path, "docx") == [
        Block("Индекс ускоряет поиск.", ["Индексы"]),
        Block("вид | когда", ["Индексы", "Частичные"]),
    ]


@pytest.mark.parametrize("name", ["lesson.pdf", "print_restricted.pdf"])
def test_pdf_with_russian_text_keeps_pages(name: str) -> None:
    first, second = extract(FILES / name, "pdf")
    assert "Индекс ускоряет поиск строк" in first.text
    assert (first.page, second.page) == (1, 2)
    assert second.text.startswith("Частичный индекс")


@pytest.mark.parametrize(
    ("name", "code"), [("no_text.pdf", "no_text"), ("locked.pdf", "encrypted")]
)
def test_unreadable_pdf_has_a_reason(name: str, code: str) -> None:
    with pytest.raises(ExtractError, match=code):
        extract(FILES / name, "pdf")


def docx_bomb() -> bytes:
    """Small on disk, 210 MB unpacked."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive,
        archive.open("word/document.xml", "w") as file,
    ):
        for _ in range(210):
            file.write(b"\0" * 1024 * 1024)
    return buffer.getvalue()


def test_archive_bomb_is_refused_before_unpacking(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(docx_bomb())
    assert path.stat().st_size < 1024 * 1024
    with pytest.raises(ExtractError, match="too_much_text"):
        extract(path, "docx")


def test_page_and_text_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract_module, "MAX_PAGES", 1)
    with pytest.raises(ExtractError, match="too_many_pages"):
        extract(FILES / "lesson.pdf", "pdf")
    monkeypatch.setattr(extract_module, "MAX_TEXT", 10)
    path = tmp_path / "file"
    path.write_text("a" * 11)
    with pytest.raises(ExtractError, match="too_much_text"):
        extract(path, "markdown")


def test_broken_file_does_not_quote_its_text(tmp_path: Path) -> None:
    path = tmp_path / "file"
    with zipfile.ZipFile(FILES / "lesson.docx") as good, zipfile.ZipFile(path, "w") as broken:
        for name in good.namelist():
            text = b"<secret text" if name == "word/document.xml" else good.read(name)
            broken.writestr(name, text)
    command = [sys.executable, "-m", "app.materials.reader", str(path), "docx", "20"]
    result = subprocess.run(command, capture_output=True, check=True)  # noqa: S603
    assert json.loads(result.stdout) == {"error": "broken_file", "reason": "XMLSyntaxError"}
    assert result.stderr == b""


def test_file_of_tiny_sections_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text("".join(f"# {n}\n\nтекст\n\n" for n in range(reader.MAX_FRAGMENTS + 1)))
    assert reader.read(path, "markdown") == {"error": "too_much_text"}


@pytest.mark.parametrize("rare", ["\u2028", "\x0c", "\x85"])
def test_rare_line_separators_do_not_lose_text(tmp_path: Path, rare: str) -> None:
    path = tmp_path / "file"
    path.write_text(f"# Один\n\nпервая{rare}строка{rare}конец\n\n# Два\n\nвторая\n")
    second = extract(path, "markdown")[1]
    assert (second.heading_path, second.text) == (["Два"], "вторая")


def test_heading_without_text_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text("# Курс\n\n## Пусто\n\n## Полно\n\nтекст\n\n#### Конец\n")
    assert extract(path, "markdown") == [
        Block("Пусто", ["Курс"]),
        Block("текст", ["Курс", "Полно"]),
        Block("Конец", ["Курс", "Полно"]),
    ]


def test_long_heading_is_cut(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text(f"# {'a' * 5000}\n\nтекст\n")
    assert extract(path, "markdown")[0].heading_path == ["a" * 200]


def test_docx_text_from_review_mode_and_fields_is_read(tmp_path: Path) -> None:
    document = docx.Document()
    for text in ("обычный", "добавленный", "в поле", "оглавление"):
        document.add_paragraph(text)
    _, added, field, contents = document.element.body.xpath("./w:p")
    wrap(added.xpath("./w:r")[0], "ins")
    wrap(wrap(field, "sdtContent"), "sdt")
    outer = wrap(wrap(contents, "sdtContent"), "sdt")
    gallery = OxmlElement("w:docPartGallery")
    gallery.set(qn("w:val"), "Table of Contents")
    outer.insert(0, gallery)
    path = tmp_path / "file"
    document.save(str(path))
    assert [b.text for b in extract(path, "docx")] == ["обычный", "добавленный", "в поле"]


def wrap(element: Any, tag: str) -> Any:
    wrapper = OxmlElement(f"w:{tag}")
    element.addprevious(wrapper)
    wrapper.append(element)
    return wrapper


@pytest.mark.parametrize(
    ("name", "body", "kind"),
    [
        ("notes.md", b"# Text", Kind.MARKDOWN),
        ("notes.TXT", "текст".encode(), Kind.MARKDOWN),
        ("pretends.md", b"%PDF-1.7 ...", Kind.PDF),
        ("windows.md", "текст".encode("cp1251"), None),
        ("nul.md", b"a\x00b", None),
        ("page.html", b"<script>", None),
        ("fake.pdf", b"MZ program", None),
        ("fake.docx", b"PK\x03\x04 not a real archive", None),
    ],
)
def test_type_comes_from_the_content(
    tmp_path: Path, name: str, body: bytes, kind: Kind | None
) -> None:
    path = tmp_path / "file"
    path.write_bytes(body)
    assert detect(path, name) == kind


def test_fragments_do_not_mix_sections_and_fit_the_limit() -> None:
    blocks = [
        Block("a" * 30, ["Первый"], 1),
        Block("b" * 30, ["Первый"], 2),
        Block("c" * 20, ["Второй"], 2),
        Block(("Предложение номер один. " * 20).strip(), ["Второй"], 3),
    ]
    fragments = split(blocks, max_chars=100)
    assert fragments[0].text == "a" * 30 + "\n\n" + "b" * 30
    assert (fragments[0].page_from, fragments[0].page_to) == (1, 2)
    assert fragments[1].heading_path == ["Второй"]
    assert max(len(f.text) for f in fragments) <= 100
    # Long text is cut after a sentence and nothing is lost.
    assert all(f.text.endswith(("c", ".")) for f in fragments[1:])
    joined = "".join("".join(f.text for f in fragments).split())
    assert joined == "".join("".join(b.text for b in blocks).split())


def test_word_longer_than_the_limit_is_still_cut() -> None:
    assert [len(f.text) for f in split([Block("x" * 250)], max_chars=100)] == [100, 100, 50]


SRT = """\
1
00:00:01,000 --> 00:00:04,000
Сегодня про <i>индексы</i>.

2
00:00:04,000 --> 00:00:06,500
Условие age < 30 AND x > 5
без индекса читает всю таблицу.
"""


def test_subtitles_point_at_the_time_of_the_video(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(SRT.replace("\n", "\r\n").encode("utf-8-sig"))
    assert detect(path, "Урок 1.SRT") == Kind.MARKDOWN
    assert extract(path, "markdown") == [
        Block(
            "Сегодня про индексы. Условие age < 30 AND x > 5 без индекса читает всю таблицу.",
            ["Запись с 0:01"],
        )
    ]


def test_long_subtitles_are_split_by_time_and_do_not_repeat(tmp_path: Path) -> None:
    cues = [
        f"01:{i:02}:00.000 --> 01:{i:02}:50.000 align:start\nФраза {i - 1} лекции.\n"
        f"<v Лектор>Фраза {i} <01:00:01.000>лекции&nbsp;про&amp;базы.</v>"
        for i in range(60)
    ]
    path = tmp_path / "file"
    path.write_text("WEBVTT - Лекция\n\nNOTE черновик\n\n" + "\n\n".join(cues))
    blocks = extract(path, "markdown")
    assert blocks[0].heading_path == ["Запись с 1:00:00"]
    assert "черновик" not in " ".join(b.text for b in blocks)
    assert "<" not in " ".join(b.text for b in blocks)
    assert len(blocks) > 2
    assert len({b.heading_path[0] for b in blocks}) == len(blocks)
    assert all(len(b.text) <= extract_module.MAX_SPEECH_CHARS for b in blocks)
    # Cut only after the end of a sentence.
    assert all(b.text.endswith(".") for b in blocks)
    # Every phrase is in the text, and the time of a block is the time of its first phrase.
    minute = int(blocks[1].heading_path[0].split(":")[1])
    assert blocks[1].text.startswith(f"Фраза {minute - 1} лекции.")


def test_text_about_subtitles_stays_a_text(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text("WEBVTT это формат субтитров.\n\n# Время\n\nПишется со стрелкой.")
    assert [b.heading_path for b in extract(path, "markdown")] == [[], ["Время"]]
