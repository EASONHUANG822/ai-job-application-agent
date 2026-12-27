"""Shared HTTP session with retries and a browser-like User-Agent.

Workday sites share one rate limit: five parallel readers got 429 on half of the postings (2026-12). They are read one
at a time, with a pause in between; after a 429, no more Workday requests are sent until the pause it asks for is over."""
from __future__ import annotations

import re
import threading
import time
from functools import lru_cache
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config, site_pace

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
TIMEOUT = 25

_WORKDAY = re.compile(r"\.myworkday(jobs|site)\.com$")
WORKDAY_COOLDOWN = 900.0      # seconds without Workday requests after a 429 that doesn't say how long
WORKDAY_PATIENCE = 60.0       # seconds a reader waits while an application is being filled there
workday_interval = 6.0        # seconds between two Workday requests (settings.yaml screening.workday_interval)
_workday_lock = threading.Lock()
_workday_next = 0.0           # time.monotonic() before which no request may start
_workday_blocked_until = 0.0  # ... after a 429


class RateLimited(Exception):
    """The site asked us to slow down: leave the job for a later run, it isn't the job's fault."""


@lru_cache
def session(retry_429: bool = True) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})
    retry = Retry(total=2, backoff_factor=1.0, status_forcelist=[*([429] if retry_429 else []), 500, 502, 503, 504],
                  respect_retry_after_header=retry_429)  # else urllib3 retries any 429 that has the header
    adapter = HTTPAdapter(max_retries=retry, pool_maxsize=16)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


def _get_workday(url: str, **kw) -> requests.Response:
    global _workday_next, _workday_blocked_until
    with _workday_lock:  # held during the request too: one at a time
        if time.monotonic() < _workday_blocked_until:
            raise RateLimited("Workday 限流中，稍后再读")
        time.sleep(max(0.0, _workday_next - time.monotonic()))
        end = time.monotonic() + WORKDAY_PATIENCE
        while (visit := site_pace.enter(url, gap=workday_interval)) is None:  # an application, or another reader, is there
            if (until := site_pace.resting(url)) or time.monotonic() > end:
                raise RateLimited(f"Workday {f'要休息到 {until}' if until else '上正有别的申请在填'}，稍后再读")
            time.sleep(1)
        try:
            resp = session(retry_429=False).get(url, timeout=TIMEOUT, **kw)
        finally:
            _workday_next = time.monotonic() + workday_interval
            visit.release()
        if resp.status_code == 429:
            check = resp.headers.get("cf-mitigated") == "challenge"  # not about speed: it wants a human
            asked = resp.headers.get("Retry-After", "")
            _workday_blocked_until = time.monotonic() + (max(1, int(asked)) if asked.isdigit() else WORKDAY_COOLDOWN)
            site_pace.rest(url, "读 JD 时被限流", None if check or not asked.isdigit() else max(1, int(asked)))
            raise RateLimited("Workday 要人机验证，程序不读" if check else "Workday 限流，稍后再读")
    resp.raise_for_status()
    return resp


def get(url: str, **kw) -> requests.Response:
    if _WORKDAY.search((urlsplit(url).hostname or "").lower()):
        if not (config.settings().get("screening") or {}).get("workday_direct", True):
            # The first page a program read was answered with "verify you are human", and the rest that
            # follows (two hours, all of Workday) kept the applications out too. Not asking is what the site wants.
            raise RateLimited("Workday 官网不让程序读说明，freehire 上也没有")
        return _get_workday(url, **kw)
    resp = session().get(url, timeout=TIMEOUT, **kw)
    resp.raise_for_status()
    return resp


_public_lock = threading.Lock()
_public_next = 0.0
PUBLIC_INTERVAL = 0.5  # its guests get 300 requests a minute


def get_public_json(url: str, **kw):
    """A public API that asks programs to say what they are (freehire.me)."""
    global _public_next
    with _public_lock:
        time.sleep(max(0.0, _public_next - time.monotonic()))
        _public_next = time.monotonic() + PUBLIC_INTERVAL
    resp = requests.get(url, headers={"User-Agent": "jobagent/1.0 (personal job search)", "Accept": "application/json"},
                        timeout=TIMEOUT, **kw)
    if resp.status_code == 429:
        raise RateLimited("freehire 限流，稍后再读")
    resp.raise_for_status()
    return resp.json()


def get_json(url: str, **kw):
    return get(url, headers={"Accept": "application/json"}, **kw).json()


def get_text(url: str, **kw) -> str:
    return get(url, **kw).text
