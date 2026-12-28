"""Password hashing (Argon2id)."""

from anyio import to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()
# Checked when there is no such user: otherwise response time reveals which addresses exist.
_DUMMY_HASH = _hasher.hash("no such user")


def _verify(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


async def hash_password(password: str) -> str:
    # Argon2 is slow on purpose. In the main thread it would block every other request.
    return await to_thread.run_sync(_hasher.hash, password)


async def verify_password(stored: str | None, password: str) -> bool:
    matches = await to_thread.run_sync(_verify, stored or _DUMMY_HASH, password)
    return matches and stored is not None
