"""How often all of our programs together visit one recruiting system.

Trial runs, submissions, the window run, job-description readers and the working copies of the code are separate
processes that know nothing of each other. they were on Workday at the same time, and three employers' sites
put up a security check. Each visit is therefore entered here first, in a folder they all share (settings.yaml
applying.site_visits; default data/site_visits). This is for bothering a site less. It is no way around a check: when one
appears, nobody visits that system again until its rest is over.
"""
from __future__ import annotations

import fcntl
import json
import logging
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import config
from .shared import Held

log = logging.getLogger("jobagent")


@dataclass
class Limit:
    at_once: int = 3    # visits at the same time, all programs together
    gap: float = 5      # seconds from the last start of a visit to the next start; from its end too when there is one at a time
    rest: float = 3600  # seconds nobody visits after a security check
    first: float = 0    # the same for a check that comes alone (0: rest); see rest_after_check


# configure() replaces these; the numbers in use are in 找岗位/总管计划.yaml
LIMITS: dict[str, Limit] = {"myworkdayjobs.com": Limit(1, 120, 7200), "": Limit()}
_SAME = {"myworkdaysite.com": "myworkdayjobs.com"}


def configure(limits: dict[str, Limit]) -> None:
    LIMITS.update(limits)


def system(url: str) -> str:
    """The recruiting system behind an address: every *.myworkdayjobs.com is one. An employer's own site is its own."""
    host = (urlsplit(url or "").hostname or "").lower()
    if host and "/hcmui/candidateexperience/" in urlsplit(url).path.lower():
        return "oraclecloud.com"  # An employer and Stanford have it on their own address
    parts = host.split(".")
    name = ".".join(parts[-3:] if len(parts) > 2 and len(parts[-1]) == 2 and len(parts[-2]) <= 3 else parts[-2:])
    return _SAME.get(name, name)


def _limit(name: str) -> Limit:
    return LIMITS.get(name) or LIMITS[""]


def _folder() -> Path:
    set_to = (config.settings().get("applying") or {}).get("site_visits")
    path = Path(set_to).expanduser() if set_to else config.DATA_DIR / "site_visits"
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def _notes(name: str):
    """The system's own small file, for one program at a time: {"last": …, "rest_until": …, "why": …}, in clock time."""
    with (_folder() / f"{name}.json").open("a+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        try:
            notes = json.loads(f.read() or "{}")
        except ValueError:
            notes = {}
        before = dict(notes)
        yield notes
        if notes != before:
            f.seek(0)
            f.truncate()
            f.write(json.dumps(notes, ensure_ascii=False))


CALM = 86400  # so long after a check we go slower


class Visit(Held):
    """A place on the system, until release() or the end of the process."""

    def __init__(self, name: str, files: list) -> None:
        super().__init__(files)
        self.name = name

    def release(self) -> None:
        if self._files:
            with _notes(self.name) as n:
                # Two at a time: each one's end held up the other, and the 60 s between two employers on Workday had become 95
                # . In the day after a check the pause after the end is back.
                if _limit(self.name).at_once < 2 or time.time() < n.get("check_until", 0) + CALM:
                    n["last"] = time.time()
        super().release()


def enter(url: str, gap: float | None = None) -> Visit | None:
    """A visit that may start right now, or None: too many there, too soon after the last one, or the system is resting."""
    if not (name := system(url)):
        return Visit("", [])
    limit = _limit(name)
    with _notes(name) as n:
        now = time.time()  # read once the file is ours: a visit that ended while we waited is not "in the future"
        if now < n.get("rest_until", 0) or now < n.get("last", 0) + (limit.gap if gap is None else gap):
            return None
        for i in range(max(1, limit.at_once)):
            f = (_folder() / f"{name}-{i}.lock").open("a")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                f.close()
                continue
            n["last"] = now
            return Visit(name, [f])
    return None


def resting(url: str) -> str:
    """Until when nobody may visit ("22:15"), or ""."""
    if not (name := system(url)):
        return ""
    with _notes(name) as n:
        until = n.get("rest_until", 0)
    return f"{datetime.fromtimestamp(until):%H:%M}" if until > time.time() else ""


def rest(url: str, why: str, seconds: float | None = None) -> None:
    """The system asked for a security check or refused us: nobody goes there for a while. Never shortens a rest."""
    if not (name := system(url)):
        return
    with _notes(name) as n:
        n["rest_until"] = max(n.get("rest_until", 0), time.time() + (_limit(name).rest if seconds is None else seconds))
        n["why"] = why[:200]
        log.warning("   %s：全公司停到 %s 再去（%s）", name, f"{datetime.fromtimestamp(n['rest_until']):%H:%M}", why[:60])


AGAIN = 3600  # a check this soon after a rest was over is "again"


def rest_after_check(url: str, why: str) -> None:
    """A whole-page check: a short rest when it comes alone, the long one when the last check's rest was over less than an
    hour ago. Of the six and 26 some were followed by a normal visit minutes later, others by another check."""
    if not (name := system(url)):
        return
    limit = _limit(name)
    with _notes(name) as n:
        again = time.time() < n.get("check_until", 0) + AGAIN
    rest(url, why, limit.rest if again or not limit.first else limit.first)
    with _notes(name) as n:
        n["check_until"] = n["rest_until"]


# a check or a refusal that covers the whole page, not a puzzle inside a form
_CHECK = re.compile(r"(?i)just a moment|verify(ing)? (that )?you are (a )?human|checking your browser|security (check|verification)|"
                    r"access (is temporarily restricted|denied)|unusual activity from your|automated \(bot\) activity|too many requests|"
                    r"\b(403|429)\b|\bforbidden\b")


def is_check(title: str, text: str) -> bool:
    return bool(_CHECK.search(f"{title} {text[:800]}"))
