"""The type of a file by its content. The name and Content-Type come from the user.

Runs in the API, so it must need little memory for any file.
"""

import codecs
import mmap
from pathlib import Path

from app.materials.models import Kind

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".srt", ".vtt"}


def detect(path: Path, name: str) -> Kind | None:
    with path.open("rb") as file:
        head = file.read(1024)
    if head.removeprefix(codecs.BOM_UTF8).lstrip().startswith(b"%PDF-"):
        return Kind.PDF
    if head.startswith(b"PK"):
        return Kind.DOCX if _is_docx(path) else None
    # Plain text has no signature. Only here the name decides, and the content must still fit.
    if Path(name).suffix.lower() in TEXT_SUFFIXES and _is_text(path):
        return Kind.MARKDOWN
    return None


def _is_docx(path: Path) -> bool:
    # File names inside an archive are not compressed. Opening the archive would take much more
    # memory: twenty megabytes can hold hundreds of thousands of names. The worker opens it later.
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        return data.find(b"word/document") != -1


def _is_text(path: Path) -> bool:
    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        with path.open("rb") as file:
            while part := file.read(64 * 1024):
                if "\x00" in decoder.decode(part):
                    return False
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True
