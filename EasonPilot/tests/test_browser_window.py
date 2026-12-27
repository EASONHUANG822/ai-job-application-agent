"""The visible window: what the person has to click must be inside it."""
import threading
from types import SimpleNamespace

import pytest

from jobagent.apply import browser


@pytest.mark.parametrize("headless", [True, False])
def test_the_page_follows_a_visible_window(monkeypatch, tmp_path, headless):
    # The page was fixed at 1280x900, larger than the window, and the picture check was cut off on the right
    got = {}
    context = SimpleNamespace(set_default_timeout=lambda ms: None, close=lambda: None)
    chromium = SimpleNamespace(launch_persistent_context=lambda **k: got.update(k) or context)
    fake = SimpleNamespace(start=lambda: SimpleNamespace(chromium=chromium, stop=lambda: None))
    monkeypatch.setattr(browser, "sync_playwright", lambda: fake)
    with browser.BrowserSession(tmp_path / "p", headless=headless):
        pass
    assert got["headless"] is headless
    if headless:
        assert got["viewport"] == {"width": 1280, "height": 900} and "no_viewport" not in got
    else:
        assert got["no_viewport"] is True and "viewport" not in got and got["channel"] == "chrome"


def test_the_window_nobody_watches_is_started_hidden_and_says_that_it_is_automated(monkeypatch, tmp_path):
    """Never in front, never on the keyboard; and never pretending: sites are told it is automated, as with any other window."""
    ran, sent, folder = [], [], tmp_path / "p"
    folder.mkdir()

    def run(cmd, **kw):
        ran.append(cmd)
        (folder / "DevToolsActivePort").write_text("9999\n/devtools/browser/x")
    pids = [0, 4711]
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(browser, "subprocess", SimpleNamespace(run=run))
    front, hid = [1], threading.Event()
    monkeypatch.setattr(browser, "front_pid", lambda: front[0])
    monkeypatch.setattr(browser, "hide", lambda pid: (front.__setitem__(0, 1), pid == 4711 and hid.set()))
    monkeypatch.setattr(browser, "chrome_pid", lambda folder: pids.pop(0))
    monkeypatch.setattr(browser, "_quit", lambda pid, wait=0: ran.append(("quit", pid)))

    class Opened:
        value = "page"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass
    context = SimpleNamespace(set_default_timeout=lambda ms: None, expect_page=Opened, new_cdp_session=lambda page: cdp)
    cdp = SimpleNamespace(send=lambda *a: sent.append(a))
    chromium = SimpleNamespace(connect_over_cdp=lambda url: SimpleNamespace(contexts=[context], new_browser_cdp_session=lambda: cdp))
    monkeypatch.setattr(browser, "sync_playwright", lambda: SimpleNamespace(start=lambda: SimpleNamespace(chromium=chromium, stop=lambda: None)))
    with browser.BrowserSession(folder, headless=False, behind=True) as session:
        assert ran[0][:5] == ["open", "-g", "-j", "-n", "-a"] and "--enable-automation" in ran[0] and not any("user-agent" in a for a in ran[0])
        assert session.new_page() == "page" and sent[0] == ("Target.createTarget", {"url": "about:blank", "background": True}) and len(ran) == 1
        assert not hid.is_set()
        front[0] = 4711  # a tab the site opened came forward
        assert hid.wait(3)
    assert sent[-1] == ("Browser.close",) and ran[-1] == ("quit", 4711)


def test_only_an_unwatched_visible_window_is_hidden(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="darwin"))
    hidden = [browser.BrowserSession(tmp_path, headless=h, behind=b).behind for h, b in ((False, True), (True, True), (False, False))]
    assert hidden == [True, False, False]
