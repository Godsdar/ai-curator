"""What the rest of the application knows about language models. Decision D33.

Business code depends only on this file. Which model answers is a setting, see models.py.
"""

from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Prompt:
    system: str
    user: str
    # Goes into the call log and the cache key: a changed prompt is a different experiment.
    version: str
    max_tokens: int = 1500


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


class LLMError(Exception):
    """The code goes to the logs and the call log. The provider's own text may quote the request."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class LLMUnavailable(LLMError):
    """Network, overload, a missing key. Another attempt may help."""


class LLMRejected(LLMError):
    """The model refused, or its answer is unusable."""


class Embedder(Protocol):
    model: str

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class Provider(Protocol):
    name: str
    model: str

    def stream(self, prompt: Prompt, usage: Usage) -> AsyncGenerator[str, None]:
        """Pieces of the answer. The usage is filled in by the end of the stream.

        Closing it closes the connection: nobody pays for words that nobody reads.
        """
        ...

    async def json(self, prompt: Prompt, schema: dict[str, Any], usage: Usage) -> str:
        """One answer that follows the schema. The caller still checks the meaning."""
        ...
