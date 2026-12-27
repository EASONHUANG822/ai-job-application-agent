"""What runs going at the same time must agree on: who is working on which job, employer and browser folder.

Trial runs, background submissions and the window run are separate processes. Each claim is a lock on a small file in
data/locks/. The system drops it when the process ends, so a crash never leaves anything claimed."""
from __future__ import annotations

import fcntl

from . import config


class Held:
    """Names that are ours until release() or the end of the process."""

    def __init__(self, files: list) -> None:
        self._files = files

    def release(self) -> None:
        while self._files:
            self._files.pop().close()  # closing the file drops its lock


class Both(Held):
    def __init__(self, *parts: Held) -> None:
        self._parts = parts

    def release(self) -> None:
        for part in self._parts:
            part.release()


def hold(*names: str) -> Held | None:
    """All of these names for the caller, or None while anyone else (another process or thread) has one. Never waits."""
    folder = config.DATA_DIR / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    held = Held([])
    for name in dict.fromkeys(names):
        f = (folder / f"{name[:120]}.lock").open("a")  # never deleted: a new file of that name would be a second lock
        held._files.append(f)
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            held.release()
            return None
    return held
