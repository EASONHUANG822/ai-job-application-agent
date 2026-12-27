"""After "Apply" the newer SuccessFactors opens a window "Success" over Review and leaves everything under it as it was."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import forms, runner
from jobagent.apply.adapters import Unconfirmed
from jobagent.apply.ats_successfactors import SuccessFactors
from test_successfactors_wizard import PAGE

SAYS = "Your application for MRSGM NA Finance Intern has been submitted. Additionally, your profile has been updated with this information."
URL = "https://career55.sapsf.eu/portalcareer?x=1"


@pytest.fixture
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        page.goto(URL)
        page.evaluate("""says => { const d = document.createElement('div'); d.id = 'ok'; d.setAttribute('ui5-dialog', ''); d.open = false; d.textContent = says; document.body.append(d);
          at = 5; go(5); }""", SAYS)
        yield page
        browser.close()


def press(page, opens):
    page.evaluate("""opens => document.querySelector('#foot').addEventListener('click', (e) => { if (e.target.textContent !== 'Apply') return;
      window.presses = (window.presses || 0) + 1; if (opens) setTimeout(() => { const d = document.querySelector('#ok'); d.open = true; d.setAttribute('open', ''); }, 700); }, true)""", opens)
    a = SuccessFactors()
    snap = forms.snapshot(page, a.root)
    assert snap.wizard["at"] == snap.wizard["of"] and not a.is_success(snap) and not a.is_success(forms.snapshot(page, None))
    ctx = SimpleNamespace(code_active=False, db_path=None, row={"id": "1", "company": "X"}, submit_clicked=False, part_sent=False, headed=False, credentials=None)
    return runner._submit(page, a, a.submit_button(snap), ctx, [], [], lambda tag: None)


def test_the_success_window_over_review_is_a_sent_application(page):
    assert press(page, True).status == "submitted"
    assert page.evaluate("window.presses") == 1


def test_a_closed_window_says_nothing(page, monkeypatch):
    real = runner.time.time
    start = real()
    monkeypatch.setattr(runner.time, "time", lambda: start + (real() - start) * 6)  # the 30 s go by in 5
    with pytest.raises(Unconfirmed):
        press(page, False)
    assert page.evaluate("window.presses") == 1
