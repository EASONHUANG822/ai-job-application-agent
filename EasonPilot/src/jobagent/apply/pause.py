"""Recruiting systems that answer with a whole-page security check: after two employers in a row, leave the system alone.

From 20:10 on every Workday site showed "Security Check / Verify you are human" to the program, and each job was
reported as "no Apply button". More visits only make it worse, and nobody passes such a page for us. The first two are
reported; the others keep their place and their state until the pause is over. Kept in data/ so that the next run, one job
at a time, knows about it too."""
from __future__ import annotations

import fcntl
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .. import config, rules

IN_A_ROW = 2
WITHIN = timedelta(hours=1)  # two checks further apart than this are not "in a row"
_lock = threading.Lock()


def system(row) -> str:
    """workday, greenhouse, ...; for the rest the address: jobs.dover.com is one system, an employer's own site is its own."""
    ats = (row["ats"] or "").lower()
    return ats if ats not in ("", "other", "generic") else urlsplit(row["url"] or "").hostname or ""


def leads_to(db, jid: str) -> str:
    """The system an employer's own address ended up in last time: capitalonecareers.com opens Workday."""
    a = db.conn.execute("SELECT final_url FROM attempts WHERE job_id = ? AND final_url != '' ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    ats = rules.detect_ats(a[0]) if a else ""
    return ats if ats not in ("", "other") else ""


def as_seen(row, ats: str) -> dict:
    """The row under the system it really uses."""
    return {"company": row["company"], "url": row["url"], "ats": ats or row["ats"]}


def _path():
    return config.DATA_DIR / "paused_systems.json"


def _load() -> dict:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(_path())


@contextmanager
def _alone():
    """Trial runs and submissions are two programs writing the same file."""
    with _lock, _path().with_suffix(".lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def hit(row) -> datetime | None:
    """This employer's site showed the check. Returns until when the whole system is left alone, once that is decided."""
    now, name = datetime.now(), system(row)
    with _alone():
        d = _load()
        s = d.setdefault(name, {})
        seen = {c: t for c, t in s.get("seen", {}).items() if now - datetime.fromisoformat(t) < WITHIN}
        seen[row["company"]] = now.isoformat(timespec="seconds")
        s["seen"] = seen
        if len(seen) >= IN_A_ROW:
            hours = config.settings()["applying"].get("security_check_pause_hours", 2)
            s["until"] = (now + timedelta(hours=hours)).isoformat(timespec="seconds")
        _save(d)
        return datetime.fromisoformat(s["until"]) if len(seen) >= IN_A_ROW else None


def opened(row) -> None:
    """The system let us in: whatever it showed before is over."""
    with _alone():
        d = _load()
        if d.pop(system(row), None) is not None:
            _save(d)


def until(row) -> datetime | None:
    t = _load().get(system(row), {}).get("until")
    return t if t and (t := datetime.fromisoformat(t)) > datetime.now() else None


def why(row) -> str:
    """The reason to leave this job alone for now, or ''."""
    if not (t := until(row)):
        return ""
    day = "" if t.date() == datetime.now().date() else f"{t:%m-%d} "
    return f"{system(row)} 连着 {IN_A_ROW} 家要人机验证，这个系统先停到 {day}{t:%H:%M}，之后再试；这个岗位没有打开，状态不变"
