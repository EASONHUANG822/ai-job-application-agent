"""The clicks only the applicant may make: "I'm not a robot", a whole-page check, a puzzle. Nothing here clicks or solves one.

Several applications can be filled at the same time, each by its own program in its own hidden window. Everything that needs no
person is done first; then one window at a time comes forward, and once the click is made it hides again and the next one comes."""
from __future__ import annotations

import time
from contextlib import contextmanager

from .. import config, shared
from . import timing
from .browser import put_away

AWAY = "前一个窗口 5 分钟内没有点，本人可能不在：这一份的“我是真人”没有弹出来，没有提交"  # 找岗位/together.py and apply_jobs.py know these words


def _file(name: str):
    folder = config.DATA_DIR / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def _when(name: str) -> float:
    try:
        return _file(name).stat().st_mtime
    except OSError:
        return 0


def was_away(ctx) -> bool:
    """A window ran out of time after this application was begun: the others don't come forward one by one for five minutes each."""
    return _when("person.away") > (getattr(ctx, "started", 0) or 0) > 0


def nobody_came() -> None:
    _file("person.away").touch()


def just_clicked(seconds: float = 90) -> bool:
    """They are at it: the next window is enough, without a sound and a notice for each."""
    return time.time() - _when("person.here") < seconds


def came() -> None:
    _file("person.here").touch()


def take(page, ctx) -> None:
    """Wait for this window's turn to come forward. Nothing to wait for when nobody watches, or when the turn is ours already."""
    from .adapters import Blocked
    if not getattr(ctx, "headed", False) or getattr(ctx, "person_turn", None):
        return
    timing.mark("等本人点")
    while True:
        if was_away(ctx):
            raise Blocked(AWAY)
        if (held := shared.hold("person")) is not None:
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
