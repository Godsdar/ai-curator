"""The external model: Claude API."""

from collections.abc import AsyncGenerator
from typing import Any, Literal

from anthropic import (
    APIConnectionError,
    APIStatusError,
    AsyncAnthropic,
    AuthenticationError,
    PermissionDeniedError,
)
from anthropic.lib.streaming import AsyncMessageStream
from anthropic.types import Message

from app.llm.base import LLMError, LLMRejected, LLMUnavailable, Prompt, Usage
from app.llm.masking import Masker, Restorer

# Thinking counts towards the limit of the answer, so it needs room of its own.
ROOM_FOR_THINKING = 8000
# The exact number of tokens comes with the last event. When the student leaves earlier, the bill
# still grows, so until then the log holds an estimate that is rather too high: thinking that is
# not shown, and two characters per token.
UNSEEN_TOKENS = 1000
CHARACTERS_PER_TOKEN = 2


class Claude:
    name = "anthropic"

    def __init__(self, client: AsyncAnthropic, model: str, masker: Masker) -> None:
        """The masker is required: without it personal data would leave the school."""
        self._client = client
        self._masker = masker
        self.model = model

    async def stream(self, prompt: Prompt, usage: Usage) -> AsyncGenerator[str, None]:
        restorer = Restorer(self._masker)
        try:
            async with self._client.messages.stream(**self._request(prompt, "low")) as stream:
                async for part in _read(stream, usage):
                    for text in restorer.feed(part):
                        yield text
                self._check(await stream.get_final_message(), usage)
            for text in restorer.finish():
                yield text
        except (APIConnectionError, APIStatusError) as exc:
            # Without the cause: the provider's own text may quote the request.
            raise _explain(exc) from None

    async def json(self, prompt: Prompt, schema: dict[str, Any], usage: Usage) -> str:
        request = self._request(prompt, "medium")
        request["output_config"]["format"] = {"type": "json_schema", "schema": schema}
        try:
            # A stream even here: a long silent request may be cut off on the way.
            async with self._client.messages.stream(**request) as stream:
                async for _ in _read(stream, usage):
                    pass
                message = await stream.get_final_message()
        except (APIConnectionError, APIStatusError) as exc:
            # Without the cause: the provider's own text may quote the request.
            raise _explain(exc) from None
        self._check(message, usage)
        text = "".join(block.text for block in message.content if block.type == "text")
        return self._masker.restore_json(text)

    def _request(self, prompt: Prompt, effort: Literal["low", "medium"]) -> dict[str, Any]:
        return {
            "model": self.model,
            "max_tokens": prompt.max_tokens + ROOM_FOR_THINKING,
            "system": prompt.system,
            "messages": [{"role": "user", "content": self._masker.hide(prompt.user)}],
            "output_config": {"effort": effort},
        }

    @staticmethod
    def _check(message: Message, usage: Usage) -> None:
        usage.input_tokens = message.usage.input_tokens
        usage.output_tokens = message.usage.output_tokens
        if message.stop_reason != "end_turn":
            # refusal, max_tokens, schema_enforcement_failed: the answer cannot be trusted.
            raise LLMRejected(message.stop_reason or "no_stop_reason")


async def _read(stream: AsyncMessageStream[Any], usage: Usage) -> AsyncGenerator[str, None]:
    """Pieces of the text. Keeps the usage up to date in case the end never comes."""
    received = 0
    async for event in stream:
        if event.type == "message_start":
            usage.input_tokens = event.message.usage.input_tokens
            usage.output_tokens = UNSEEN_TOKENS
        elif event.type == "text":
            received += len(event.text)
            usage.output_tokens = UNSEEN_TOKENS + received // CHARACTERS_PER_TOKEN
            yield event.text


def _explain(exc: APIConnectionError | APIStatusError) -> LLMError:
    if isinstance(exc, APIConnectionError):
        return LLMUnavailable("no_connection")
    if isinstance(exc, AuthenticationError | PermissionDeniedError):
        return LLMUnavailable("bad_key")
    if exc.status_code in {408, 409, 429} or exc.status_code >= 500:
        return LLMUnavailable(f"http_{exc.status_code}")
    return LLMRejected(f"http_{exc.status_code}")
