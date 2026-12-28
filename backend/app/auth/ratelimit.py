"""Ограничение неудачных попыток входа.

Два счётчика в Redis: «адрес почты + IP» и «IP». Счётчик только по почте позволил бы
кому угодно закрыть вход чужому человеку, просто вводя неверный пароль.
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
        # Почта в ключе хэшируется: Redis не должен хранить персональные данные.
        account = hashlib.sha256(f"{email}|{ip}".encode()).hexdigest()
        return f"login:account:{account}", f"login:ip:{ip}"

    async def register_attempt(self, email: str, ip: str) -> None:
        """Считает попытку ДО проверки пароля и отклоняет лишнюю.

        Порядок важен. Если сначала читать счётчик, а увеличивать после проверки пароля,
        сотня одновременных запросов увидит ноль и пройдёт вся.
        """
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                for key in self._keys(email, ip):
                    pipe.incr(key)
                    # nx: срок ставится один раз, новые попытки окно не продлевают.
                    pipe.expire(key, self._window, nx=True)
                    pipe.ttl(key)
                results = await pipe.execute()
        except RedisError:
            # Без Redis вход продолжает работать, но без ограничения. Решение Р17.
            logger.warning("Redis недоступен, попытки входа не ограничены")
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
        """Удачный вход не считается: за одним IP может сидеть целый класс."""
        account_key, ip_key = self._keys(email, ip)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.delete(account_key)
                pipe.decr(ip_key)
                # Если ключ успел истечь, decr создаст его заново без срока. Ставим срок.
                pipe.expire(ip_key, self._window, nx=True)
                await pipe.execute()
        except RedisError:
            logger.warning("Redis недоступен, счётчик входа не сброшен")
