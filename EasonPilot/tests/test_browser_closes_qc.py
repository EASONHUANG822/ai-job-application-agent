"""What closing must not do: hide a mistake made while filling, or touch another worker's browser. Own pages only."""
import os
import signal
import threading

import pytest

from jobagent.apply import browser


def test_only_this_workers_helper_is_ended(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, "CLOSE_SECONDS", 1)
    ready, go, seen = threading.Event(), threading.Event(), {}

    def other():
        with browser.BrowserSession(tmp_path / "other") as s:
            page = s.new_page()
            page.set_content("<p>still here</p>")
            seen["helper"] = browser._helper_pid(s._pw)
            ready.set()
            go.wait(60)
            seen["text"] = page.inner_text("p")

    t = threading.Thread(target=other)
    t.start()
    assert ready.wait(60)
    with browser.BrowserSession(tmp_path / "p") as s:
        mine = browser._helper_pid(s._pw)
        assert mine != seen["helper"]
        os.kill(mine, signal.SIGSTOP)
    os.kill(seen["helper"], 0)
    go.set()
    t.join(60)
    assert seen["text"] == "still here"


def test_a_mistake_while_filling_is_not_hidden_by_a_hanging_close(monkeypatch, tmp_path):
    monkeypatch.setattr(browser, "CLOSE_SECONDS", 1)
    with pytest.raises(ZeroDivisionError):
        with browser.BrowserSession(tmp_path / "p") as s:
            os.kill(browser._helper_pid(s._pw), signal.SIGSTOP)
            1 / 0
