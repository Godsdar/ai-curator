"""Text extraction. Runs as a separate process: python -m app.materials.extract FILE KIND.

A file comes from outside and the libraries that read it are large. In a process of its own
a harmful file can be stopped by time and memory, and has no access to the database password.
Decision D27. The result goes to standard output as JSON.
"""

import json
import re
import resource
import sys
import zipfile
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

MEMORY_LIMIT = 1024 * 1024 * 1024
MAX_PAGES = 1000
MAX_UNPACKED = 200 * 1024 * 1024
MAX_TEXT = 3_000_000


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
            blocks.append(Block(text, [clean(h) for h in block.heading_path], block.page))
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
    headings: list[str] = []
    for item in docx.Document(str(path)).iter_inner_content():
        if isinstance(item, Table):
            rows = (" | ".join(cell.text.strip() for cell in row.cells) for row in item.rows)
            yield Block("\n".join(rows), list(headings))
            continue
        style = item.style.name if item.style is not None else None
        if level := re.fullmatch(r"Heading (\d)", style or ""):
            headings = [*headings[: int(level[1]) - 1], item.text]
        else:
            yield Block(item.text, list(headings))


def read_markdown(path: Path) -> Iterator[Block]:
    from markdown_it import MarkdownIt

    source = path.read_text(encoding="utf-8-sig")
    lines = source.splitlines()
    tokens = MarkdownIt("commonmark").enable("table").parse(source)
    headings: list[str] = []
    for index, token in enumerate(tokens):
        if token.level != 0 or token.map is None:
            continue
        if token.type == "heading_open":
            headings = [*headings[: int(token.tag[1]) - 1], tokens[index + 1].content]
        else:
            # The source lines, not rendered text: code, lists and tables stay as written.
            yield Block("\n".join(lines[token.map[0] : token.map[1]]), list(headings))


def main() -> None:
    path, kind, seconds = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds + 1))
    if sys.platform == "linux":  # macOS does not support this limit
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    try:
        result: dict[str, object] = {"blocks": [asdict(block) for block in extract(path, kind)]}
    except ExtractError as exc:
        result = {"error": exc.code}
    except MemoryError:
        result = {"error": "too_much_text"}
    except Exception as exc:
        # Broken files make the libraries fail in many ways. The type goes to the log, the
        # message does not: it may quote the document.
        result = {"error": "broken_file", "reason": type(exc).__name__}
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
