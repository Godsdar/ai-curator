"""The vector type of pgvector. One class instead of a library that brings numpy with it."""

from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import Float
from sqlalchemy.sql.operators import ColumnOperators
from sqlalchemy.types import UserDefinedType


class Vector(UserDefinedType[Sequence[float]]):
    cache_ok = True

    def __init__(self, size: int) -> None:
        self.size = size

    def get_col_spec(self, **_: Any) -> str:
        return f"VECTOR({self.size})"

    def bind_processor(self, dialect: Any) -> Callable[[Any], Any]:
        def process(value: Sequence[float] | None) -> str | None:
            return None if value is None else "[" + ",".join(map(repr, value)) + "]"

        return process

    def result_processor(self, dialect: Any, coltype: Any) -> Callable[[Any], Any]:
        def process(value: str | None) -> list[float] | None:
            return None if value is None else [float(x) for x in value[1:-1].split(",")]

        return process


def cosine_distance(column: ColumnOperators, vector: Sequence[float]) -> Any:
    return column.op("<=>", return_type=Float())(vector)
