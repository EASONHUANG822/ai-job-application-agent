"""How long each step of an application takes. It only measures: nothing here may change, slow down or break one.

The runner says mark("读表单") where a step begins, and the step lasts until the next mark, so the steps always add up to
the whole application. One stopwatch per worker thread: each works on one job at a time.
`sink` is set by the program that keeps the records (找岗位/clerk.py). Without one, nothing is stored.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime

log = logging.getLogger("jobagent")
sink = None  # called with the record when a job starts, at each new step and when it ends; must return quickly
_worker = threading.local()
PATIENT = {"等本人点"}  # the applicant is at the window: that step has its own limit
_beats: dict[int, list] = {}  # worker thread → [last sign of progress, step, start of the application, why it was given up]


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _tell(always: bool = False) -> None:
    """Hand the record over. After one failure only the final record is tried again, so a stuck store can't add up."""
    if sink is None or (_worker.muted and not always):
        return
    try:
        sink({**_worker.job, "steps": dict(_worker.job["steps"])})
    except Exception as e:  # noqa: BLE001 - a lost measurement is fine, a lost application is not
        _worker.muted = True
        log.debug("计时没记下来：%s", e)


def _switch(step: str) -> None:
    now, job = time.monotonic(), _worker.job
    job["steps"][job["step"]] = round(job["steps"].get(job["step"], 0) + now - _worker.since, 1)
    _worker.since, job["step"], job["step_at"] = now, step, _now()


def start(row, mode: str) -> None:
    """A worker takes a job. A record left open by a crash stays without an end."""
    _beats[threading.get_ident()] = [time.monotonic(), "打开网页", time.monotonic(), ""]
    try:
        at = _now()
        _worker.job = {"job_id": row["id"], "company": row["company"], "title": row["title"], "ats": row["ats"], "mode": mode, "pid": os.getpid(),
                       "start": at, "step": "打开网页", "step_at": at, "steps": {}, "end": "", "status": "", "reason": ""}
        _worker.since, _worker.muted = time.monotonic(), False
        _tell()
    except Exception as e:  # noqa: BLE001
        _worker.job = None
        log.debug("计时没开始：%s", e)


def mark(step: str) -> None:
    """From here on the time counts for `step`. Saying the same step again is a sign of progress within it."""
    if (beat := _beats.get(threading.get_ident())) is not None:
        now = time.monotonic()
        if beat[1] in PATIENT and step not in PATIENT:
            beat[2] += now - beat[0]  # the applicant's own time doesn't count toward the whole
        beat[:2] = now, step
    try:
        if getattr(_worker, "job", None) and _worker.job["step"] != step:
            _switch(step)
            _tell()
    except Exception as e:  # noqa: BLE001
        log.debug("计时出错：%s", e)


def still(worker: int, step_limit: float, whole_limit: float) -> str:
    """Why this worker's application should be given up now, or "": no sign of progress for `step_limit` seconds, or
    `whole_limit` for all of it. Asked from another thread."""
    if (beat := _beats.get(worker)) is None or beat[1] in PATIENT:
        return ""
    now = time.monotonic()
    if now - beat[0] >= step_limit:
        return f"「{beat[1]}」这一步 {round((now - beat[0]) / 60)} 分钟没有进展"
    return f"整份已经 {round((now - beat[2]) / 60)} 分钟，停在「{beat[1]}」" if now - beat[2] >= whole_limit else ""


def give_up(worker: int, why: str) -> None:
    if (beat := _beats.get(worker)) is not None:
        beat[3] = why


def given_up() -> str:
    """Why the application of this thread was given up from outside, or ""."""
    return (_beats.get(threading.get_ident()) or [0, "", 0, ""])[3]


def stop(status: str, reason: str = "") -> None:
    _beats.pop(threading.get_ident(), None)
    try:
        if getattr(_worker, "job", None):
            _switch("")
            _worker.job.update(end=_worker.job["step_at"], status=status, reason=(reason or "")[:300])
            _tell(always=True)
    except Exception as e:  # noqa: BLE001
        log.debug("计时没收尾：%s", e)
    finally:
        _worker.job = None
