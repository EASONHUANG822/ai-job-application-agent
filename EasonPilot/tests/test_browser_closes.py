"""Closing the browser ends, whatever Playwright's helper program does."""
import os
import signal
import time

import pytest

from jobagent.apply import browser


def _gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.mark.parametrize("when", ["before closing", "after the browser is closed"])
def test_a_helper_that_never_answers_is_ended(monkeypatch, tmp_path, when):
    # Sent, Chrome gone, and the program waited until it was ended by hand
    monkeypatch.setattr(browser, "CLOSE_SECONDS", 1)
    session = browser.BrowserSession(tmp_path / "p")
    began = None
    with session:
        session.new_page().set_content("<p>sent</p>")
        helper, chrome = browser._helper_pid(session._pw), browser.chrome_pid(tmp_path / "p")
        assert helper and chrome
        if when == "before closing":
            os.kill(helper, signal.SIGSTOP)
        else:
            stop = session._pw.stop
            session._pw.stop = lambda: (os.kill(helper, signal.SIGSTOP), stop())
        began = time.time()
    assert time.time() - began < 15
    assert _gone(helper) and browser.chrome_pid(tmp_path / "p") == 0
    with browser.BrowserSession(tmp_path / "p") as again:  # the same worker goes on with the next job
        page = again.new_page()
        page.set_content("<p>next</p>")
        assert page.inner_text("p") == "next"


def test_an_ordinary_close_is_left_alone(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(browser, "CLOSE_SECONDS", 5)
    with browser.BrowserSession(tmp_path / "p") as session:
        helper = browser._helper_pid(session._pw)
    assert _gone(helper) and "没关掉" not in caplog.text


def test_an_error_while_filling_still_comes_through(tmp_path):
    with pytest.raises(ZeroDivisionError):
        with browser.BrowserSession(tmp_path / "p"):
            1 / 0
