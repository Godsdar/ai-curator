"""Checks for text that comes from outside."""

import unicodedata


def storable(value: str) -> str:
    """Rejects what PostgreSQL and UTF-8 cannot hold: the NUL character and half of a pair."""
    if "\x00" in value or any("\ud800" <= char <= "\udfff" for char in value):
        raise ValueError("unsupported characters")
    return value


def single_line(value: str) -> str:
    """No line breaks or other control characters."""
    if any(unicodedata.category(char) in {"Cc", "Cs"} for char in value):
        raise ValueError("unsupported characters")
    return value


def human_name(value: str) -> str:
    """A name needs a visible letter."""
    if not any(char.isalpha() for char in value):
        raise ValueError("no letters")
    return single_line(value)
