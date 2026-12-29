"""Shared parts of request schemas."""

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, field_validator
from pydantic_core import PydanticCustomError

from app.core.text import single_line, storable

Title = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(single_line),
]
LongText = Annotated[str, StringConstraints(max_length=100_000), AfterValidator(storable)]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Patch(Request):
    """Only the fields sent are changed. Explicit null is rejected: the database has none."""

    @field_validator("*", mode="before")
    @classmethod
    def reject_null(cls, value: object) -> object:
        # Runs only for the fields that were sent.
        if value is None:
            raise PydanticCustomError("null_forbidden", "null is not allowed")
        return value
