"""Сборка приложения."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from app import health
from app.auth.router import router as auth_router
from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import OriginCheckMiddleware, RequestContextMiddleware
from app.users.router import router as users_router

# Каждый роутер объявляет полный префикс /api/... сам: тогда шаблон пути в журнале
# и метриках полный, без обращения к внутренним полям FastAPI.
ROUTERS = (health.router, auth_router, users_router)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(str(settings.database_url))
        redis = Redis.from_url(str(settings.redis_url), socket_timeout=1, socket_connect_timeout=1)
        app.state.session_factory = create_session_factory(engine)
        app.state.redis = redis
        yield
        await redis.aclose()
        await engine.dispose()

    # Описание API в production закрыто: оно нужно только разработчику.
    show_docs = settings.env != "prod"
    app = FastAPI(
        title="ИИ-куратор онлайн-школы",
        lifespan=lifespan,
        docs_url="/api/docs" if show_docs else None,
        openapi_url="/api/openapi.json" if show_docs else None,
        redoc_url=None,
    )
    app.state.settings = settings
    install_error_handlers(app)

    # Последний добавленный слой выполняется первым: отказ по Origin тоже попадёт в журнал.
    app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.allowed_origins)
    app.add_middleware(RequestContextMiddleware)

    for router in ROUTERS:
        app.include_router(router)
    return app
