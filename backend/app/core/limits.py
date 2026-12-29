"""Counts requests in Redis and refuses the extra ones."""

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import AppError

logger = logging.getLogger(__name__)


async def check_limit(redis: Redis, key: str, *, limit: int, seconds: int, message: str) -> None:
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            # nx: the window starts with the first request and is not extended by the others.
            pipe.expire(key, seconds, nx=True)
            pipe.ttl(key)
            count, _, ttl = await pipe.execute()
    except RedisError:
        # Without Redis there is no limit, but everything else works. Decision D17.
        logger.warning("Redis is unavailable, requests are not limited")
        return
    if count > limit:
        raise AppError(429, "too_many_requests", message, headers={"Retry-After": str(max(1, ttl))})
