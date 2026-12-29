"""Metrics for Prometheus. Decisions D57 and D58.

Each module keeps its own metrics next to the code they describe. Here are the shared part and
the metrics of HTTP. Labels are only values from the code and the settings: never an id, an
address or a text, because every new value is a new row that Prometheus keeps for weeks.
"""

from prometheus_client import Histogram, start_http_server

METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

HTTP_SECONDS = Histogram(
    "curator_http_request_seconds",
    "Time of a request until the last byte of the answer",
    ["method", "route", "status"],
    # Up to the time limit of a model: the curator's answers are requests too.
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 180),
)


def observe_request(method: str, route: str, status: int, seconds: float) -> None:
    # The client chooses the method, and it may be any word.
    known = method if method in METHODS else "other"
    HTTP_SECONDS.labels(known, route, status).observe(seconds)


def serve_metrics(port: int | None) -> None:
    """A port of its own, which Nginx does not know: nobody outside can reach it."""
    if port:
        start_http_server(port)
