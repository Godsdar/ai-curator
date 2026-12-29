"""Splits extracted text into fragments for search."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.materials.extract import Block

# About a quarter of a page. Small enough to point at a place, large enough to keep the sense.
# Five of them make a prompt that a local model reads in five seconds. Decision D46.
MAX_CHARS = 1000


@dataclass
class Fragment:
    text: str
    heading_path: list[str]
    page_from: int | None
    page_to: int | None


def split(blocks: list[Block], max_chars: int = MAX_CHARS) -> list[Fragment]:
    """Joins neighbouring paragraphs of one section until the limit. Sections are not mixed."""
    fragments: list[Fragment] = []
    for block in blocks:
        for piece in _cut(block.text, max_chars):
            last = fragments[-1] if fragments else None
            if (
                last
                and last.heading_path == block.heading_path
                and len(last.text) + len(piece) + 2 <= max_chars
            ):
                last.text += "\n\n" + piece
                last.page_to = block.page
            else:
                fragments.append(Fragment(piece, block.heading_path, block.page, block.page))
    return fragments


def _cut(text: str, max_chars: int) -> Iterator[str]:
    """Cuts a long paragraph at the best place: a line, then a sentence, then a word."""
    while len(text) > max_chars:
        window = text[:max_chars]
        for pattern in (r"\n", r"(?<=[.!?…])\s", r"\s"):
            # Not in the first half: that would leave tiny fragments.
            places = [m.start() for m in re.finditer(pattern, window) if m.start() > max_chars // 2]
            if places:
                end = places[-1]
                break
        else:
            end = max_chars
        yield text[:end].rstrip()
        text = text[end:].lstrip()
    if text:
        yield text
