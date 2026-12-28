"""The type of a file by its content. The name and Content-Type come from the user."""

import codecs
import zipfile
from pathlib import Path

from app.materials.models import Kind

TEXT_SUFFIXES = {".md", ".markdown", ".txt"}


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
    try:
        # Reads only the list of files, nothing is unpacked here.
        with zipfile.ZipFile(path) as archive:
            return "word/document.xml" in archive.namelist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        return False


def _is_text(path: Path) -> bool:
    try:
        return "\x00" not in path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return False
