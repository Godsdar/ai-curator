"""Hides personal data before a text leaves for an external model. Decision D11.

Emails, phones and usernames are found by pattern, names by the list of the school's users.
Every hidden value gets its own placeholder, and the placeholders in the answer are turned back.
"""

import json
import re
import unicodedata
from collections.abc import Iterable, Iterator
from functools import lru_cache, partial

import pymorphy3

# A phone copied from a page may have dots or typographic dashes.
_BETWEEN = r"[\s().\-\u2010-\u2015]{0,3}"
_CONTACTS = (
    ("ПОЧТА", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    # Russia and Kazakhstan with any separators and groups, then other countries with a plus sign.
    (
        "ТЕЛЕФОН",
        re.compile(
            rf"(?<![\w+])(?:\+7|8|7)(?:{_BETWEEN}\d){{10}}(?!\d)"
            rf"|(?<!\w)\+\d(?:{_BETWEEN}\d){{8,13}}(?!\d)"
        ),
    ),
    ("ЛОГИН", re.compile(r"(?<![\w@.])@[A-Za-z]\w{4,31}\b|(?<=t\.me/)\w{5,32}")),
)
_WORD = re.compile(r"[^\W\d_]+")
_PLACEHOLDER = re.compile(r"\[(?:ПОЧТА|ТЕЛЕФОН|ЛОГИН|ИМЯ)_\d+\]")
_LONGEST_PLACEHOLDER = 16
_NAME_TAGS = {"Name", "Surn", "Patr"}


@lru_cache(maxsize=1)
def _morph() -> pymorphy3.MorphAnalyzer:
    # Fifteen megabytes of dictionaries, so only the processes that need them load them.
    return pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=20_000)
def _forms(word: str) -> tuple[frozenset[str], bool]:
    """Base forms of a word, and whether the dictionary knows it as an ordinary word."""
    parses = _morph().parse(word)
    bases = {word.lower().replace("ё", "е")}
    bases |= {p.normal_form.replace("ё", "е") for p in parses}
    is_ordinary = any(p.is_known and not _NAME_TAGS & set(p.tag.grammemes) for p in parses)
    return frozenset(bases), is_ordinary


def _composed(text: str) -> str:
    """In some files "й" is two characters, and then no name with it would be found."""
    return unicodedata.normalize("NFC", text)


class Masker:
    """One request: the same value always gets the same placeholder."""

    def __init__(self, names: Iterable[str]) -> None:
        self._names = {
            base
            for name in names
            for word in _WORD.findall(_composed(name))
            # Initials would hide half of the text.
            if len(word) > 1
            for base in _forms(word)[0]
        }
        self._values: dict[str, str] = {}
        self._placeholders: dict[str, str] = {}

    def hide(self, text: str) -> str:
        text = _composed(text)
        for kind, pattern in _CONTACTS:
            text = pattern.sub(partial(self._hide_contact, kind), text)
        return _WORD.sub(self._hide_name, text)

    def restore(self, text: str) -> str:
        return _PLACEHOLDER.sub(lambda m: self._values.get(m[0], m[0]), text)

    def restore_json(self, text: str) -> str:
        """The values become parts of JSON strings, and a phone may contain a line break."""
        return _PLACEHOLDER.sub(
            lambda m: json.dumps(self._values.get(m[0], m[0]), ensure_ascii=False)[1:-1], text
        )

    def _hide_contact(self, kind: str, match: re.Match[str]) -> str:
        return self._replace(kind, match[0])

    def _hide_name(self, match: re.Match[str]) -> str:
        word = match[0]
        # The kind inside a placeholder that is already there.
        if match.start() and _PLACEHOLDER.match(match.string, match.start() - 1):
            return word
        bases, is_ordinary = _forms(word)
        if not bases & self._names:
            return word
        # "Мороз" may be a surname, "мороз" is the weather. Words that are only names are hidden
        # in any case: students write without capital letters. Two letters are too few for that.
        needs_capital = is_ordinary or len(word) == 2
        return word if needs_capital and word[0].islower() else self._replace("ИМЯ", word)

    def _replace(self, kind: str, value: str) -> str:
        if value not in self._placeholders:
            number = sum(p.startswith(f"[{kind}_") for p in self._values) + 1
            placeholder = f"[{kind}_{number}]"
            self._placeholders[value] = placeholder
            self._values[placeholder] = value
        return self._placeholders[value]


class Restorer:
    """The same for a stream. A placeholder may arrive in pieces, so an unfinished one waits."""

    def __init__(self, masker: Masker) -> None:
        self._masker = masker
        self._held = ""

    def feed(self, part: str) -> Iterator[str]:
        text = self._held + part
        start = text.rfind("[")
        is_unfinished = (
            start >= 0 and "]" not in text[start:] and len(text) - start < _LONGEST_PLACEHOLDER
        )
        ready, self._held = (text[:start], text[start:]) if is_unfinished else (text, "")
        if ready:
            yield self._masker.restore(ready)

    def finish(self) -> Iterator[str]:
        if self._held:
            yield self._masker.restore(self._held)
