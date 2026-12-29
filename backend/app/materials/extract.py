"""Text extraction from PDF, DOCX and Markdown. Runs in the reader process, see reader.py."""

import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_PAGES = 1000
MAX_UNPACKED = 200 * 1024 * 1024
MAX_TEXT = 3_000_000
MAX_HEADING = 200


class ExtractError(Exception):
    """The file will never be readable, a retry is pointless. The code is shown to the teacher."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Block:
    """A paragraph, a table, a list or a piece of code."""

    text: str
    heading_path: list[str] = field(default_factory=list)
    page: int | None = None


def extract(path: Path, kind: str) -> list[Block]:
    readers = {"pdf": read_pdf, "docx": read_docx, "markdown": read_markdown}
    blocks, total = [], 0
    for block in readers[kind](path):
        text = clean(block.text)
        total += len(text)
        if total > MAX_TEXT:
            raise ExtractError("too_much_text")
        if text:
            blocks.append(Block(text, block.heading_path, block.page))
    if not any(char.isalnum() for block in blocks for char in block.text):
        raise ExtractError("no_text")
    return blocks


def clean(text: str) -> str:
    # PostgreSQL cannot store NUL, UTF-8 cannot encode half of a surrogate pair.
    text = text.replace("\x00", "").encode("utf-8", "ignore").decode()
    return re.sub(r"[ \t]+$", "", text, flags=re.MULTILINE).strip()


def read_pdf(path: Path) -> Iterator[Block]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(path)
        # Files with printing restrictions open with an empty password. The others need a real one.
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractError("encrypted")
        if len(reader.pages) > MAX_PAGES:
            raise ExtractError("too_many_pages")
        for number, page in enumerate(reader.pages, 1):
            for paragraph in re.split(r"\n\s*\n", page.extract_text()):
                yield Block(paragraph, page=number)
    except PyPdfError as exc:
        raise ExtractError("broken_file") from exc


def read_docx(path: Path) -> Iterator[Block]:
    import docx
    from docx.table import Table

    with zipfile.ZipFile(path) as archive:
        # A few kilobytes can unpack into gigabytes. zipfile reads no more than the declared size.
        if sum(entry.file_size for entry in archive.infolist()) > MAX_UNPACKED:
            raise ExtractError("too_much_text")
    document = docx.Document(str(path))
    _reveal_hidden_text(document.element.body)

    def items() -> Iterator[tuple[int, str]]:
        for item in document.iter_inner_content():
            if isinstance(item, Table):
                rows = (" | ".join(cell.text.strip() for cell in row.cells) for row in item.rows)
                yield 0, "\n".join(rows)
                continue
            style = item.style.name if item.style is not None else None
            level = re.fullmatch(r"Heading (\d)", style or "")
            yield int(level[1]) if level else 0, item.text

    return _with_headings(items())


def _reveal_hidden_text(body: Any) -> None:
    """python-docx skips text added in the review mode and text inside form fields."""
    contents = (
        './/w:sdt[not(.//w:docPartGallery[@w:val="Table of Contents"])]/w:sdtContent'
        " | .//w:ins | .//w:moveTo"
    )
    for wrapper in body.xpath(contents):
        outer = wrapper.getparent() if wrapper.tag.endswith("}sdtContent") else wrapper
        for child in list(wrapper):
            outer.addprevious(child)


def read_markdown(path: Path) -> Iterator[Block]:
    from markdown_it import MarkdownIt

    source = path.read_text(encoding="utf-8-sig")
    # Not splitlines(): it also splits at rare characters such as U+2028, the parser does not,
    # and all line numbers after such a character would be wrong.
    lines = source.split("\n")
    tokens = MarkdownIt("commonmark").enable("table").parse(source)

    def items() -> Iterator[tuple[int, str]]:
        for index, token in enumerate(tokens):
            if token.level != 0 or token.map is None:
                continue
            if token.type == "heading_open":
                yield int(token.tag[1]), tokens[index + 1].content
            else:
                # The source lines, not rendered text: code, lists and tables stay as written.
                yield 0, "\n".join(lines[token.map[0] : token.map[1]])

    return _with_headings(items())


def _with_headings(items: Iterator[tuple[int, str]]) -> Iterator[Block]:
    """Gives every piece of text the headings above it. Level 0 is text, the others are headings."""
    path: list[tuple[int, str]] = []
    # The last heading has nothing under it yet. If that stays so, the heading itself is the text.
    is_bare = False
    for level, text in items:
        text = clean(text)
        if not text:
            continue
        if level == 0:
            is_bare = False
            yield Block(text, [title for _, title in path])
            continue
        if is_bare and level <= path[-1][0]:
            yield Block(path[-1][1], [title for _, title in path[:-1]])
        while path and path[-1][0] >= level:
            path.pop()
        # Every fragment repeats its headings, so a huge one would multiply.
        path.append((level, text[:MAX_HEADING]))
        is_bare = True
    if is_bare:
        yield Block(path[-1][1], [title for _, title in path[:-1]])
