"""One shape for all errors: {"error": {"code": ..., "message": ...}}."""

import logging
import socket
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

logger = logging.getLogger(__name__)


class AppError(Exception):
    """An expected error whose text can be shown to the user."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        field: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field
        self.headers = headers


def error_body(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, **extra}}


def not_authenticated() -> AppError:
    return AppError(401, "not_authenticated", "Войдите в систему")


def forbidden() -> AppError:
    return AppError(403, "forbidden", "Недостаточно прав")


def not_found() -> AppError:
    return AppError(404, "not_found", "Не найдено")


# The database is down, hangs or refuses connections. It passes, unlike an error in the code.
UNAVAILABLE = (
    ConnectionError,
    TimeoutError,
    socket.gaierror,
    OperationalError,
    InterfaceError,
    PoolTimeoutError,
)

HTTP_ERRORS = {
    400: ("bad_request", "Не удалось разобрать запрос"),
    404: ("not_found", "Не найдено"),
    405: ("method_not_allowed", "Метод не поддерживается"),
}

FIELD_ERRORS = {
    "missing": "Обязательное поле",
    "extra_forbidden": "Лишнее поле",
    "null_forbidden": "Значение не может быть пустым",
}


def field_error(error: dict[str, Any]) -> dict[str, str]:
    """Pydantic's texts are in English and the interface shows them next to the field."""
    field, kind, limits = ".".join(map(str, error["loc"][1:])), error["type"], error.get("ctx", {})
    if "min_length" in limits:
        message = f"Не короче {_characters(limits['min_length'])}"
    elif "max_length" in limits:
        message = f"Не длиннее {_characters(limits['max_length'])}"
    elif field == "email" and kind == "value_error":
        message = "Проверьте адрес почты"
    elif field == "phone" and kind == "value_error":
        message = "Введите номер с кодом страны, например +7 900 123-45-67"
    else:
        message = FIELD_ERRORS.get(kind, "Проверьте это поле")
    # The name of an extra field comes from outside and may be impossible to encode.
    return {"field": field.encode(errors="replace").decode(), "message": message}


def _characters(number: int) -> str:
    return f"{number} {'символа' if number % 10 == 1 and number % 100 != 11 else 'символов'}"


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        extra = {"fields": [{"field": exc.field, "message": exc.message}]} if exc.field else {}
        return JSONResponse(error_body(exc.code, exc.message, **extra), exc.status, exc.headers)

    async def handle_unavailable(_: Request, exc: Exception) -> JSONResponse:
        # One line instead of a traceback: during an outage every request ends up here.
        logger.error("a required service is unavailable", extra={"reason": type(exc).__name__})
        message = "Сервер временно недоступен. Попробуйте ещё раз"
        return JSONResponse(error_body("unavailable", message), 503)

    for unavailable in UNAVAILABLE:
        app.add_exception_handler(unavailable, handle_unavailable)

    @app.exception_handler(ClientDisconnect)
    async def handle_disconnect(_: Request, exc: ClientDisconnect) -> JSONResponse:
        # Nobody will read the answer. It only keeps an interrupted upload out of the error log.
        return JSONResponse(error_body("disconnected", "Соединение прервано"), 400)

    @app.exception_handler(HTTPException)
    async def handle_http_error(_: Request, exc: HTTPException) -> JSONResponse:
        code, message = HTTP_ERRORS.get(exc.status_code, ("http_error", "Запрос не выполнен"))
        return JSONResponse(error_body(code, message), exc.status_code, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default response has an input field, so it would echo the password back.
        fields = [field_error(e) for e in exc.errors()]
        return JSONResponse(
            error_body("validation_error", "Проверьте введённые данные", fields=fields), 422
        )
