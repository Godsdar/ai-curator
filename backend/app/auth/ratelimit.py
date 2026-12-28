"""Limits failed sign-in attempts.

Two counters in Redis: "email + IP" and "IP". A counter by email alone would let
anyone lock another person out just by entering a wrong password.
"""

import hashlib
import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)


class LoginLimiter:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self._redis = redis
        self._window = settings.login_window_seconds
        self._limits = (
            settings.login_max_failures_per_account,
            settings.login_max_failures_per_ip,
        )

    @staticmethod
    def _keys(email: str, ip: str) -> tuple[str, str]:
        # The email in the key is hashed: Redis must not hold personal data.
        account = hashlib.sha256(f"{email}|{ip}".encode()).hexdigest()
        return f"login:account:{account}", f"login:ip:{ip}"

    async def register_attempt(self, email: str, ip: str) -> None:
        """Counts the attempt BEFORE the password check and rejects the extra one.

        The order matters. If the counter is read first and increased after the check,
        a hundred simultaneous requests all see zero and all get through.
        """
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                for key in self._keys(email, ip):
                    pipe.incr(key)
                    # nx: the expiry is set once, new attempts do not extend the window.
                    pipe.expire(key, self._window, nx=True)
                    pipe.ttl(key)
                results = await pipe.execute()
        except RedisError:
            # Without Redis sign-in keeps working, but without the limit. Decision D17.
            logger.warning("Redis is unavailable, sign-in attempts are not limited")
            return

        counters = zip(results[0::3], results[2::3], self._limits, strict=True)
        waits = [ttl for count, ttl, limit in counters if count > limit]
        if waits:
            raise AppError(
                429,
                "too_many_attempts",
                "Слишком много попыток. Попробуйте позже",
                headers={"Retry-After": str(max(1, *waits))},
            )

    async def forget_success(self, email: str, ip: str) -> None:
        """A successful sign-in does not count: a whole class may share one IP."""
        account_key, ip_key = self._keys(email, ip)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.delete(account_key)
                pipe.decr(ip_key)
                # If the key has expired, decr recreates it without an expiry. Set one.
                pipe.expire(ip_key, self._window, nx=True)
                await pipe.execute()
        except RedisError:
            logger.warning("Redis is unavailable, the sign-in counter was not reset")
