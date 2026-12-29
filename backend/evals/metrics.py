"""Numbers from raw rows. Nothing here asks a model, so a report can always be made again."""

import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Share:
    hits: int
    of: int

    def __str__(self) -> str:
        if not self.of:
            return "no data"
        low, high = wilson(self.hits, self.of)
        percent = f"{self.hits / self.of:.0%}"
        return f"{self.hits}/{self.of} = {percent} ({low:.0%}-{high:.0%})"


def share(flags: Sequence[bool]) -> Share:
    return Share(sum(flags), len(flags))


def wilson(hits: int, of: int) -> tuple[float, float]:
    """95% interval. Unlike the simple formula it works for small sets and for 0 or 100%."""
    z = 1.959964
    p, z2 = hits / of, z * z
    middle = p + z2 / (2 * of)
    margin = z * math.sqrt(p * (1 - p) / of + z2 / (4 * of * of))
    # Without max() rounding gives a tiny negative number for 0 hits, printed as -0%.
    return max(0.0, (middle - margin) / (1 + z2 / of)), (middle + margin) / (1 + z2 / of)


def percentile(values: Sequence[float], percent: int) -> float:
    """The nearest rank: always a value that was really measured."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)
