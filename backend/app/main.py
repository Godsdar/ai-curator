"""Application assembly."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

import app.models  # noqa: F401  see the comment there
from app import health
from app.analytics.router import router as analytics_router
from app.applications.router import router as applications_router
from app.auth.router import router as auth_router
from app.chat.router import router as chat_router
from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.metrics import serve_metrics
from app.core.middleware import OriginCheckMiddleware, RequestContextMiddleware
from app.courses.router import router as courses_router
from app.crm.router import router as crm_router
from app.homework.router import router as homework_router
from app.llm.models import Models
from app.llm.router import router as llm_router
from app.materials.router import router as materials_router
from app.materials.storage import FileStorage
from app.telegram.router import router as telegram_router
from app.users.router import router as users_router

# Each router declares the full /api/... prefix itself: then the path template in logs
# and metrics is complete, without reaching into FastAPI internals.
ROUTERS = (
    health.router,
    auth_router,
    users_router,
    courses_router,
    materials_router,
    chat_router,
    homework_router,
    llm_router,
    applications_router,
    crm_router,
    telegram_router,
    analytics_router,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        serve_metrics(settings.metrics_port)
        engine = create_engine(str(settings.database_url))
        redis = Redis.from_url(str(settings.redis_url), socket_timeout=1, socket_connect_timeout=1)
        app.state.session_factory = sessions = create_session_factory(engine)
        app.state.redis = redis
        app.state.storage = FileStorage(settings.storage_dir)
        app.state.models = models = Models(settings, sessions)
        yield
        await models.close()
        await redis.aclose()
        await engine.dispose()

    # The API docs are closed in production: only developers need them.
    show_docs = settings.env != "prod"
    app = FastAPI(
        title="AI Curator for an Online School",
        lifespan=lifespan,
        docs_url="/api/docs" if show_docs else None,
        openapi_url="/api/openapi.json" if show_docs else None,
        redoc_url=None,
    )
    app.state.settings = settings
    install_error_handlers(app)

    # The layer added last runs first, so a rejection by Origin is logged too.
    app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.allowed_origins)
    app.add_middleware(RequestContextMiddleware)

    for router in ROUTERS:
        app.include_router(router)
    return app
