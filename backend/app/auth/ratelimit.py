"""Limits failed sign-in attempts.

Two counters in Redis: "email + IP" and "IP". A counter by email alone would let
anyone lock another person out just by entering a wrong password.
"""

import hashlib
import logging
import math

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)


# A plain DECR would recreate an expired key below zero and without an expiry.
_DECREASE = """
for _, key in ipairs(KEYS) do
  if tonumber(redis.call('GET', key) or '0') > 0 then redis.call('DECR', key) end
end
"""


class LoginLimiter:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self._redis = redis
        self._decrease = redis.register_script(_DECREASE)
        self._window = settings.login_window_seconds
        self._limits = (
            settings.login_max_failures_per_account,
            settings.login_max_failures_per_ip,
        )

    @staticmethod
    def _keys(email: str, ip: str) -> tuple[str, str]:
        # The email is hashed: keys show up in Redis tools and logs. The address stays readable
        # to find the source of an attack, and disappears together with the window.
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
            # A refused attempt never reached the password check. If it stayed in the counter,
            # a class signing in at once would lock itself out for the whole window.
            await self._give_back(*self._keys(email, ip))
            seconds = max(1, *waits)
            raise AppError(
                429,
                "too_many_attempts",
                f"Слишком много попыток. Попробуйте через {math.ceil(seconds / 60)} мин",
                headers={"Retry-After": str(seconds)},
            )

    async def forget_success(self, email: str, ip: str) -> None:
        """A successful sign-in does not count: a whole class may share one IP."""
        account_key, ip_key = self._keys(email, ip)
        try:
            await self._redis.delete(account_key)
        except RedisError:
            logger.warning("Redis is unavailable, the sign-in counter was not reset")
            return
        await self._give_back(ip_key)

    async def _give_back(self, *keys: str) -> None:
        try:
            await self._decrease(keys=keys)
        except RedisError:
            logger.warning("Redis is unavailable, the sign-in counter was not reduced")
