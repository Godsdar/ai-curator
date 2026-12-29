"""Health checks. live: the process is running. ready: it can take requests."""

import asyncio
import logging

from fastapi import APIRouter, Request, Response
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.db import Db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/health", tags=["Health"])


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request, response: Response, db: Db) -> dict[str, str]:
    checks = {"postgres": "ok", "redis": "ok"}
    try:
        # Shorter than the usual limits: the probe itself waits for only 4 seconds.
        async with asyncio.timeout(3):
            await db.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        logger.error("PostgreSQL is unavailable", extra={"reason": type(exc).__name__})
        checks["postgres"] = "error"
        response.status_code = 503
    try:
        await request.app.state.redis.ping()
    except RedisError:
        # Redis only speeds things up, so its failure does not make the service unready.
        checks["redis"] = "error"
    return checks
