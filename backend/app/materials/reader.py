"""Reads one file: python -m app.materials.reader FILE KIND SECONDS. Prints fragments as JSON.

A file comes from outside and the libraries that read it are large. In a process of its own
a harmful file can be stopped by time and memory, and has no access to our passwords.
Decision D27.
"""

import json
import resource
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.materials.chunks import split
from app.materials.extract import ExtractError, extract

MEMORY_LIMIT = 1024 * 1024 * 1024
# Three million characters make about two thousand full fragments. Many more means a file of tiny
# sections, and saving them would lock the material for too long.
MAX_FRAGMENTS = 10_000


def read(path: Path, kind: str) -> dict[str, Any]:
    try:
        fragments = split(extract(path, kind))
        if len(fragments) > MAX_FRAGMENTS:
            raise ExtractError("too_much_text")
        return {"fragments": [asdict(fragment) for fragment in fragments]}
    except ExtractError as exc:
        return {"error": exc.code}
    except MemoryError:
        return {"error": "too_much_text"}
    except Exception as exc:
        # Broken files make the libraries fail in many ways. The type goes to the log, the
        # message does not: it may quote the document.
        return {"error": "broken_file", "reason": type(exc).__name__}


def main() -> None:
    path, kind, seconds = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds + 1))
    if sys.platform == "linux":  # macOS does not support this limit
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT, MEMORY_LIMIT))
    sys.stdout.write(json.dumps(read(path, kind)))


if __name__ == "__main__":
    main()
