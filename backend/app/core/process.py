"""Protection of a process from its own children."""

import ctypes
import os
import sys

PR_SET_DUMPABLE = 4


def hide_from_children() -> None:
    """Forbids reading the memory and environment of this process through /proc.

    Processes of one user can normally do that, so an empty environment of a child is not enough
    to keep our passwords from it.
    """
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
