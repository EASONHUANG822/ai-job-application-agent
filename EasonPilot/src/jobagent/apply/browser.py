"""Playwright session with a dedicated, persistent browser profile (kept under data/, separate from your Chrome)."""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import BrowserContext, Page, sync_playwright
from playwright.sync_api import Error as PlaywrightError

from .. import config
from . import timing

log = logging.getLogger("jobagent")
STUCK_SECONDS, LOOK_SECONDS, ANSWER_SECONDS = 45, 5, 10
CLOSE_SECONDS = 30
STILL_SECONDS, WHOLE_SECONDS = 290, 900  # Never more than 5 minutes stuck in one place; then the next job
# What Playwright itself starts Chrome with (1.5x), so that a hidden window behaves like a visible one. --enable-automation
# belongs here too: Playwright's own start tells sites that the browser is automated (navigator.webdriver), and so does this.
_AS_PLAYWRIGHT = """--disable-field-trial-config --disable-background-networking --disable-background-timer-throttling
--disable-backgrounding-occluded-windows --disable-back-forward-cache --disable-breakpad --disable-client-side-phishing-detection
--disable-component-extensions-with-background-pages --disable-component-update --no-default-browser-check --disable-default-apps
--disable-extensions
--disable-features=AvoidUnnecessaryBeforeUnloadCheckSync,DestroyProfileOnBrowserClose,DialMediaRouteProvider,GlobalMediaControls,HttpsUpgrades,LensOverlay,MediaRouter,PaintHolding,ThirdPartyStoragePartitioning,Translate,AutoDeElevate,OptimizationHints
--allow-pre-commit-input --disable-hang-monitor --disable-ipc-flooding-protection --disable-popup-blocking --disable-prompt-on-repost
--disable-renderer-backgrounding --force-color-profile=srgb --metrics-recording-only --no-first-run --password-store=basic
--use-mock-keychain --no-service-autorun --disable-search-engine-choice-screen --disable-sync --enable-automation""".split()


shown: set["BrowserSession"] = set()  # windows the person can be called to; hidden until then


class BrowserSession:
    def __init__(self, profile_dir: Path, headless: bool = True, behind: bool = False):
        """`behind`: the installed Chrome, but its window never shows up on the screen and never takes the keyboard. For a
        submission nobody has to watch.
        macOS only; elsewhere the window is an ordinary one."""
        self.profile_dir, self.headless = profile_dir, headless
        self.behind = behind and not headless and sys.platform == "darwin"
        self._pw = self._cdp = None
        self.pid, self._zone, self._over = 0, "", threading.Event()
        self.called = False  # the person has been asked to click in this window
        self._worker = threading.get_ident()
        self.context: BrowserContext | None = None

    def __enter__(self) -> "BrowserSession":
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        zone = config.settings()["applying"].get("timezone") or "America/Chicago"
        if self.behind:
            try:
                self._start_hidden(zone)
            except BaseException:
                self.__exit__()
                raise
        else:
            opts = dict(user_data_dir=str(self.profile_dir), headless=self.headless, locale="en-US", timezone_id=zone)
            if self.headless:
                opts["viewport"] = {"width": 1280, "height": 900}
            else:
                opts["channel"] = "chrome"  # your installed Google Chrome, with this separate profile
                # The page follows the real window. Fixed at 1280x900 it was larger than the window on a laptop, and the part of a
                # human check the person has to click was outside it.
                opts |= {"no_viewport": True, "args": ["--window-size=1500,900"]}
            self.context = self._pw.chromium.launch_persistent_context(**opts)
            if not self.headless and sys.platform == "darwin":
                # "If you don't need me, don't pop up" (the applicant): the window comes forward when they are to click
                self.pid = chrome_pid(self.profile_dir)
                shown.add(self)
                threading.Thread(target=self._stay_hidden, daemon=True).start()
        self.context.set_default_timeout(15000)
        threading.Thread(target=self._end_stuck_pages, args=(self.pid or chrome_pid(self.profile_dir),), daemon=True).start()
        return self

    def _end_stuck_pages(self, browser: int) -> None:
        """A page whose own script never ends answers nothing, and asking it something has no time limit: an employer's stayed at
        full load after Next until the program was killed. End the process of that one page: whatever waited for
        it fails with an error, and the job is tried again or reported like after any other error."""
        seen: dict[int, list[tuple[float, float]]] = {}
        while browser and not self._over.wait(LOOK_SECONDS):
            now, busy = time.monotonic(), page_loads(browser)
            if why := timing.still(self._worker, STILL_SECONDS, WHOLE_SECONDS):
                log.warning("   %s，放下这一份，投下一份", why)
                timing.give_up(self._worker, why)  # said before the pages end: whoever waits for them asks why
                for pid in busy:
                    with contextlib.suppress(OSError):
                        os.kill(pid, signal.SIGKILL)
            seen = {pid: [*(x for x in seen.get(pid, []) if now - x[0] <= STUCK_SECONDS + 2 * LOOK_SECONDS), (now, cpu)] for pid, cpu in busy.items()}
            for pid, looks in seen.items():
                since, before = looks[0]
                if now - since >= STUCK_SECONDS and looks[-1][1] - before >= 0.85 * (now - since) and self._silent():
                    log.warning("   网页自己的脚本空转了 %d 秒，不再等它，断开这一页", now - since)
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass

    def _silent(self) -> bool:
        """One of the pages has been asked something and doesn't answer. Being busy is not enough: a page can compute all the
        time and still answer within 0.03 s. Asked on the worker's own loop, which only runs while the worker waits for a page."""
        asked, waiting = set(), []

        async def ask(page) -> None:
            asked.add(page)
            await page.evaluate("1")

        try:
            own = self.context._impl_obj
            for page in list(own._pages):
                waiting.append((page, asyncio.run_coroutine_threadsafe(ask(page), own._loop)))
            concurrent.futures.wait([f for _, f in waiting], timeout=ANSWER_SECONDS)
            return any(page in asked and not f.done() for page, f in waiting)
        except Exception as e:  # noqa: BLE001 - when it can't be told, no page is ended
            log.debug("没法判断网页还答不答话：%s", e)
            return False
        finally:
            for _, f in waiting:
                f.cancel()

    def _start_hidden(self, zone: str) -> None:
        """`open -g -j`: started in the background and hidden. Without a first window, because Chrome comes forward with it."""
        if (left := chrome_pid(self.profile_dir)):  # its program was killed; the folder is ours now
            _quit(left)
        port_file = self.profile_dir / "DevToolsActivePort"
        port_file.unlink(missing_ok=True)
        subprocess.run(["open", "-g", "-j", "-n", "-a", "Google Chrome", "--args", *_AS_PLAYWRIGHT, "--lang=en-US", "--window-size=1500,900",
                        "--no-startup-window", "--remote-debugging-port=0", f"--user-data-dir={self.profile_dir}"], check=True, timeout=20)
        end = time.time() + 20
        while not (at := port_file.read_text().split() if port_file.exists() else []):
            if time.time() > end:
                raise RuntimeError("Chrome 没有在后台打开")
            time.sleep(0.05)
        self.pid = chrome_pid(self.profile_dir)
        browser = self._pw.chromium.connect_over_cdp(f"ws://127.0.0.1:{at[0]}{at[1]}")
        self.context, self._cdp = browser.contexts[0], browser.new_browser_cdp_session()
        now = datetime.now().astimezone()
        self._zone = "" if now.utcoffset() == now.astimezone(ZoneInfo(zone)).utcoffset() else zone
        threading.Thread(target=self._stay_hidden, daemon=True).start()

    def _stay_hidden(self) -> None:
        """A tab that a site opens by itself brings Chrome forward: hide it again at once."""
        while not self._over.wait(0.1):
            if not self.called and front_pid() == self.pid and not self.called:
                hide(self.pid)
                if self.called:  # called for the person just now, while it was being hidden
                    _in_front(self.pid)

    def new_page(self) -> Page:
        if not self.behind:
            return self.context.new_page()
        with self.context.expect_page() as opened:
            self._cdp.send("Target.createTarget", {"url": "about:blank", "background": True})  # new_page() would come forward
        page = opened.value
        if self._zone:
            self.context.new_cdp_session(page).send("Emulation.setTimezoneOverride", {"timezoneId": self._zone})
        return page

    def __exit__(self, *exc) -> None:
        """Closing has no time limit of its own. Applied Materials' application was in, Chrome was gone, and Playwright's helper
        program never answered: the job stayed "being filled" and kept every other Workday job waiting. After
        CLOSE_SECONDS that helper is ended; nothing on a page depends on it any more."""
        closed, cut = threading.Event(), []
        if helper := _helper_pid(self._pw):
            def end_helper() -> None:
                if not closed.wait(CLOSE_SECONDS):
                    cut.append(helper)
                    log.warning("   浏览器 %d 秒没关掉，直接结束它", CLOSE_SECONDS)
                    with contextlib.suppress(OSError):
                        os.kill(helper, signal.SIGKILL)
            threading.Thread(target=end_helper, daemon=True).start()
        try:
            self._close()
        except Exception as e:  # noqa: BLE001 - what the ended helper leaves behind
            if not cut:
                raise
            log.debug("关浏览器时：%s", e)
        finally:
            closed.set()
            if cut and (pid := chrome_pid(self.profile_dir)):
                _quit(pid, wait=5)

    def _close(self) -> None:
        self._over.set()
        shown.discard(self)
        try:
            if self.behind:
                if self._cdp:
                    try:
                        self._cdp.send("Browser.close")
                    except PlaywrightError:
                        pass  # it is gone before it can answer
            elif self.context:
                self.context.close()
        finally:
            if self._pw:
                self._pw.stop()
            if self.behind and (pid := self.pid or chrome_pid(self.profile_dir)):
                _quit(pid, wait=5)


def _helper_pid(pw) -> int:
    """The program through which Playwright talks to this one browser; 0 when it can't be told."""
    try:
        return int(pw._impl_obj._connection._transport._proc.pid)
    except (AttributeError, TypeError, ValueError):
        return 0


def chrome_pid(folder: Path) -> int:
    """The Chrome running on this folder, not the applicant's own; 0 when there is none. Its helpers have a --type."""
    out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
    mine = re.compile(rf"^\s*(\d+) (?!.*--type=).*--user-data-dir={re.escape(str(folder))}(?: |$)", re.M)
    return int(m.group(1)) if (m := mine.search(out)) else 0


def page_loads(browser: int) -> dict[int, float]:
    """The processes that show this browser's pages, and how many seconds each has computed so far."""
    try:
        out = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,time=,command="], capture_output=True, timeout=10).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return {}
    loads = {}
    for m in re.finditer(rf"^\s*(\d+)\s+{browser}\s+([\d:.-]+)\s.*--type=renderer", out, re.M):
        days, _, clock = m.group(2).rpartition("-")
        loads[int(m.group(1))] = int(days or 0) * 86400 + sum(float(x) * 60 ** i for i, x in enumerate(reversed(clock.split(":"))))
    return loads


def front_pid() -> int:
    """The program in front, asked in a way that needs no permission; 0 when unknown."""
    try:
        front = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=5).stdout.strip()
        info = subprocess.run(["lsappinfo", "info", "-only", "pid", front], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    return int(m.group(1)) if (m := re.search(r"=\s*(\d+)", info)) else 0


def bring_forward() -> None:
    """The window the person has to click in, in front of everything: Burford's stood behind the chat for its two minutes."""
    for window in shown:
        window.called = True
        _in_front(window.pid)


def _in_front(pid: int) -> None:
    subprocess.run(["osascript", "-e", 'tell application "System Events" to set frontmost of '
                    f"(first process whose unix id is {pid}) to true"], capture_output=True, timeout=5)


def put_away() -> None:
    """The click is made: the window goes back behind, and the program does the rest there."""
    for window in shown:
        if window.called:
            window.called = False
            hide(window.pid)


def hide(pid: int) -> None:
    try:
        subprocess.run(["osascript", "-e", 'tell application "System Events" to set visible of '
                        f"(first process whose unix id is {pid}) to false"], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def _quit(pid: int, wait: float = 0) -> None:
    """Give it `wait` seconds to end by itself, then end it."""
    for left, sig in ((wait, signal.SIGTERM), (5, signal.SIGKILL), (2, None)):
        end = time.time() + left
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            if time.time() >= end:
                break
            time.sleep(0.1)
        if sig:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                return
