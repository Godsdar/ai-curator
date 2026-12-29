"""Files on disk, in a volume shared by the API and the worker. Decision D14."""

import hashlib
import os
from collections.abc import AsyncIterable
from dataclasses import dataclass
from pathlib import Path

from anyio import to_thread


class FileTooLarge(Exception):
    pass


@dataclass(frozen=True)
class Saved:
    size: int
    sha256: bytes


class FileStorage:
    """Keys are made by the server (a random hex string), so they are safe as file names."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def path(self, key: str) -> Path:
        return self._root / key

    async def save(self, key: str, body: AsyncIterable[bytes], *, limit: int) -> Saved:
        """Writes the stream as it arrives. The limit works without trusting Content-Length."""
        digest, size = hashlib.sha256(), 0
        path = self.path(key)
        file = await to_thread.run_sync(path.open, "xb")
        try:
            async for part in body:
                size += len(part)
                if size > limit:
                    raise FileTooLarge
                digest.update(part)
                await to_thread.run_sync(file.write, part)
            # The database will promise that the file exists, so it must survive a power cut.
            await to_thread.run_sync(file.flush)
            await to_thread.run_sync(os.fsync, file.fileno())
        except BaseException:
            file.close()
            path.unlink(missing_ok=True)
            raise
        file.close()
        return Saved(size=size, sha256=digest.digest())

    async def delete(self, key: str) -> None:
        await to_thread.run_sync(lambda: self.path(key).unlink(missing_ok=True))
