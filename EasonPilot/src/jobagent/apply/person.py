"""The clicks only the applicant may make: "I'm not a robot", a whole-page check, a puzzle. Nothing here clicks or solves one.

Several applications can be filled at the same time, each by its own program in its own hidden window. Everything that needs no
person is done first; then one window at a time comes forward, and once the click is made it hides again and the next one comes."""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager, suppress

from .. import config, shared
from . import timing
from .browser import put_away

# 找岗位/together.py and apply_jobs.py know the words of these: put back, and on the list again next time
AWAY = "前一个窗口 5 分钟内没有点（或者你说了先停）：这一份的“我是真人”没有弹出来，没有提交"
STOPPED = "你说了先停，窗口收起来了，申请没有提交；这份要你本人点（我是真人、提交）"
SESSION = "JOBAGENT_CALLED_AT"  # in the environment: when 找岗位/together.py began to call him, in clock time


def _file(name: str):
    folder = config.DATA_DIR / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def _when(name: str) -> float:
    try:
        return _file(name).stat().st_mtime
    except OSError:
        return 0


def away_since(at: float) -> bool:
    """Since then a window ran out of time with nobody at it, or he said "stop"."""
    return _when("person.away") > at > 0


def was_away(ctx) -> bool:
    """The others don't come forward one by one for five minutes each, and the one in front goes away when he says "stop". An application whose
    program was only just starting when he said so was begun a moment later: what counts is when the calling began."""
    began = getattr(ctx, "started", 0) or 0
    return began > 0 and away_since(min(began, float(os.environ.get(SESSION) or began)))


def nobody_came() -> None:
    """Also what "stop" does (找岗位/together.py stop, or `touch data/locks/person.away`)."""
    _file("person.away").touch()


def just_clicked(seconds: float = 90) -> bool:
    """They are at it: the next window is enough, without a sound and a notice for each."""
    return time.time() - _when("person.here") < seconds


def came() -> None:
    _file("person.here").touch()


ALIVE = 5  # seconds since a waiting window's last sign: longer, and its program has ended


@contextmanager
def _in_line():
    """Who has waited longest comes forward next. Taken by whoever looked first, Narrative Strategies' window stood ready for over five
    minutes while eight that were filled after it came and went. Gives a function: is it this one's turn?"""
    line = _file("person.line")
    line.mkdir(exist_ok=True)
    mine = line / f"{time.time_ns():020d}-{os.getpid()}-{threading.get_ident()}"

    def first() -> bool:
        mine.touch()
        for other in sorted(line.iterdir()):
            if other.name >= mine.name:
                break
            with suppress(OSError):  # it is gone just now
                quiet = time.time() - other.stat().st_mtime
                if quiet < ALIVE:
                    return False
                if quiet > 3600:
                    other.unlink()
        return True
    try:
        yield first
    finally:
        with suppress(OSError):
            mine.unlink()


def take(page, ctx) -> None:
    """Wait for this window's turn to come forward. Nothing to wait for when nobody watches, or when the turn is ours already."""
    from .adapters import Blocked
    if not getattr(ctx, "headed", False) or getattr(ctx, "person_turn", None):
        return
    timing.mark("等本人点")
    with _in_line() as first:
        while True:
            if was_away(ctx):
                raise Blocked(AWAY)
            if first() and (held := shared.hold("person")) is not None:
                break
            page.wait_for_timeout(250)
    if was_away(ctx):
        held.release()
        raise Blocked(AWAY)
    ctx.person_turn = held


def leave(ctx) -> None:
    """The window hides again and the next one may come."""
    if held := getattr(ctx, "person_turn", None):
        ctx.person_turn = None
        put_away()
        held.release()


@contextmanager
def turn(page, ctx):
    take(page, ctx)
    try:
        yield
    finally:
        leave(ctx)
