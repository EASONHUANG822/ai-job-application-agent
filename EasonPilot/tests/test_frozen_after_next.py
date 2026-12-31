"""The page dies right after "Next". On some sites that very press sends the application, so
the job must not be filled again: it is left for the applicant to look up. Fictional applicant, pages built here."""
import contextlib

import pytest
from playwright.sync_api import Error as PlaywrightError
from test_reuse import LLM, ROW, Site, _own_cache, browser, fill  # noqa: F401

from jobagent.apply import adapters, runner, timing

PAGE = """<h1>About you</h1><form><label for="n">First Name*</label><input id="n" required><button type="button" id="b">%s</button></form>
<script>document.getElementById('b').onclick = () => { document.querySelector('h1').innerText = 'Where you live'; document.querySelector('form').innerHTML =
 '<label for="c">City*</label><input id="c" required><button type="button">Next</button>'; };</script>"""


class Steps(Site):
    def __init__(self):
        self.html = PAGE % "Next"


class LikeWorkday(Steps):
    next_never_sends = True


def _dies(monkeypatch, on=1, really=False):
    """The page breaks down at the `on`th press of "Next"; returns the list of presses."""
    pressed, press = [], runner.press_through

    def go(page, button):
        pressed.append(button["text"])
        if len(pressed) < on:
            return press(page, button)
        if really:
            with contextlib.suppress(PlaywrightError):
                page.goto("chrome://crash", timeout=5000)
            return page.evaluate("1")
        raise PlaywrightError("Page.evaluate: Target crashed")
    monkeypatch.setattr(runner, "press_through", go)
    return pressed


@pytest.mark.parametrize("really", [False, True])
def test_a_page_that_dies_at_next_is_looked_up_and_not_filled_again(fill, monkeypatch, really):
    pressed = _dies(monkeypatch, really=really)
    out, _ = fill(Steps(), LLM(), mode="submit")
    assert out.status == "unconfirmed" and "查邮箱" in out.reason and len(pressed) == 1, (out.status, out.reason)


def test_so_is_one_given_up_for_taking_too_long_there(fill, monkeypatch):
    _dies(monkeypatch)
    monkeypatch.setattr(timing, "given_up", lambda: "「翻页」这一步 5 分钟没有进展")
    assert fill(Steps(), LLM(), mode="submit")[0].status == "unconfirmed"


def test_where_next_never_sends_it_is_tried_again_as_before(fill, monkeypatch):
    _dies(monkeypatch)
    assert fill(LikeWorkday(), LLM(), mode="submit")[0].status == "retry"
    monkeypatch.setattr(timing, "given_up", lambda: "「翻页」这一步 5 分钟没有进展")
    assert fill(LikeWorkday(), LLM(), mode="submit")[0].status == "failed"
    assert adapters.Workday.next_never_sends and not adapters.Adapter.next_never_sends


def test_a_page_that_dies_before_next_or_once_the_following_one_was_seen_is_tried_again(fill, monkeypatch):
    def crash(*a, **k):
        raise PlaywrightError("Page.evaluate: Target crashed")

    with monkeypatch.context() as m:
        m.setattr(runner, "_fill_step", crash)
        assert fill(Steps(), LLM(), mode="submit")[0].status == "retry"
    step, seen = runner._fill_step, []

    def second(*a, **k):
        seen.append(1)
        return step(*a, **k) if len(seen) == 1 else crash()
    monkeypatch.setattr(runner, "_fill_step", second)
    out, _ = fill(Steps(), LLM(), mode="submit")
    assert out.status == "retry" and len(seen) == 2, (out.status, out.reason)
