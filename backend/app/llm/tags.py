"""Keeps text from outside inside its tag in a prompt."""

import re

# Characters that nobody sees, and that a model may skip when it reads a tag.
_INVISIBLE = "\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff"


class Tags:
    """The tags of one prompt. The text inside cannot close them or open new ones and continue
    as if it were our own."""

    def __init__(self, *names: str) -> None:
        self._pattern = re.compile(
            rf"[<＜](?=[\s/／{_INVISIBLE}]*(?:{'|'.join(names)})\b)", re.IGNORECASE
        )

    def are_in(self, text: str) -> bool:
        return self._pattern.search(text) is not None

    def escape(self, text: str) -> str:
        return self._pattern.sub("‹", text)

    def escape_attribute(self, text: str) -> str:
        return self.escape(text).replace('"', "'")
