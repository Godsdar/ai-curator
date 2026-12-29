"""Middleware.

Written at the ASGI level, not with BaseHTTPMiddleware: that one wraps the response body
in its own stream, which gets in the way of SSE and client disconnects (stage 3).
"""

import logging
import re
import time
import uuid
from collections.abc import Collection

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import error_body
from app.core.logging import request_id_var
from app.core.metrics import observe_request

logger = logging.getLogger("app.access")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")


class RequestContextMiddleware:
    """Gives the request an id, writes one log line and turns a crash into a 500 response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get("x-request-id", "")
        # An outside value ends up in the logs, so only a safe format is accepted.
        request_id = incoming if _REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            logger.exception("unhandled error")
            if response_started:
                raise
            body = error_body("internal_error", "Внутренняя ошибка", request_id=request_id)
            await JSONResponse(body, 500)(scope, receive, send_with_id)
        finally:
            # The path template, not the path itself: no ids or parameters.
            route = getattr(scope.get("route"), "path", "no route")
            seconds = time.perf_counter() - started
            observe_request(scope["method"], route, status, seconds)
            logger.info(
                "request",
                extra={
                    "method": scope["method"],
                    "route": route,
                    "status": status,
                    "duration_ms": round(seconds * 1000, 1),
                },
            )
            request_id_var.reset(token)


class OriginCheckMiddleware:
    """CSRF protection: a request that changes data is accepted only from our own pages.

    The browser sets the Origin header itself, and another site's page cannot forge it.
    """

    def __init__(self, app: ASGIApp, allowed_origins: Collection[str]) -> None:
        self.app = app
        self.allowed = frozenset(o.rstrip("/") for o in allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS:
            origin = Headers(scope=scope).get("origin")
            if origin not in self.allowed:
                body = error_body("bad_origin", "Запрос с этого адреса запрещён")
                await JSONResponse(body, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)
