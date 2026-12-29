"""Password hashing (Argon2id)."""

import os
import secrets

from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()
# Checked when there is no such user: otherwise response time reveals which addresses exist.
_DUMMY_HASH = _hasher.hash("no such user")
# One check takes 64 MB. Without the limit forty people signing in at once would take 2.5 GB.
_slots = CapacityLimiter(min(4, os.cpu_count() or 1))


# Without characters that look alike: people copy the first password by hand.
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


def new_password() -> str:
    """About 69 random bits."""
    return "".join(secrets.choice(_ALPHABET) for _ in range(14))


def _verify(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


async def hash_password(password: str) -> str:
    # Argon2 is slow on purpose. In the main thread it would block every other request.
    return await to_thread.run_sync(_hasher.hash, password, limiter=_slots)


async def verify_password(stored: str | None, password: str) -> bool:
    matches = await to_thread.run_sync(_verify, stored or _DUMMY_HASH, password, limiter=_slots)
    return matches and stored is not None
