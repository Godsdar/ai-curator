"""Промежуточные слои.

Написаны на уровне ASGI, а не через BaseHTTPMiddleware: тот оборачивает тело ответа
в собственный поток, что мешает SSE и обработке отключения клиента (этап 3).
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

logger = logging.getLogger("app.access")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")


class RequestContextMiddleware:
    """Присваивает запросу номер, пишет одну строку журнала и превращает сбой в ответ 500."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get("x-request-id", "")
        # Чужое значение попадёт в логи, поэтому принимаем только безопасный вид.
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
            logger.exception("необработанная ошибка")
            if response_started:
                raise
            body = error_body("internal_error", "Внутренняя ошибка", request_id=request_id)
            await JSONResponse(body, 500)(scope, receive, send_with_id)
        finally:
            route = scope.get("route")
            logger.info(
                "запрос",
                extra={
                    "method": scope["method"],
                    # Шаблон пути, а не сам путь: без id и параметров.
                    "route": getattr(route, "path", "нет маршрута"),
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(token)


class OriginCheckMiddleware:
    """Защита от CSRF: изменяющий запрос принимается только со страниц нашего сайта.

    Браузер сам ставит заголовок Origin, и чужая страница не может его подделать.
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
