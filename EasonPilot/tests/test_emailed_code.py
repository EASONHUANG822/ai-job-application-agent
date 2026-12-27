"""An emailed security-code prompt the automatic path declines (a robot check): in the visible window a person
types it, and the agent only watches. The page is a local copy of the shape Greenhouse shows; the person's typing
is simulated by the page's own script."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import runner
from jobagent.apply.adapters import Blocked, Greenhouse, Unconfirmed

PAGE = """
<form onsubmit="return false">
  <label for="first">First Name</label><input id="first" type="text" value="Alex">
  <div id="code" hidden><p>Enter the 8-character security code sent to your email. Prove you're not a robot.</p></div>
  <button id="go" type="button">Submit application</button><p id="err"></p>
</form>
<script>
  window.clicks = 0;
  const box = i => document.getElementById('c' + i);
  const type = code => [...code].forEach((ch, i) => box(i).value = ch);
  const go = document.getElementById('go');
  go.onclick = () => {
    window.clicks++;
    if (!box(0)) {
      document.getElementById('code').hidden = false;
      for (let i = 0; i < 8; i++)
        document.getElementById('code').insertAdjacentHTML('beforeend', `<input id="c${i}" type="text" aria-label="Security code ${i + 1}">`);
      setTimeout(() => { %s }, 2500);
      return;
    }
    const typed = [...Array(8).keys()].map(i => box(i).value).join('');
    if (typed === 'AB12CD34') document.body.innerHTML = '<h1>Thank you for applying.</h1>';
    else document.getElementById('err').textContent = 'Incorrect security code';
  };
</script>"""


class _NoMailbox:
    def wait_for(self, *a, **k):
        raise AssertionError("the agent read the mailbox")


def _run(person, headed=True, mailbox=None, close_after=None):
    """Submit on the page. Returns (outcome or exception, submit clicks, id of the box that got the cursor)."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(PAGE % person)
        ctx = SimpleNamespace(db_path=None, row={"company": "Acme"}, headed=headed, submit_clicked=False, mailbox=mailbox)
        focus = []

        def shot(tag):
            if tag == "after-submit":
                focus.append(page.evaluate("document.activeElement.id"))
        wait, polls = page.wait_for_timeout, []

        def wait_or_close(ms):
            polls.append(ms)
            if close_after and len(polls) > close_after:
                page.close()
            wait(ms)
        page.wait_for_timeout = wait_or_close
        snap = runner.forms.snapshot(page, None)
        sub = next(b for b in snap.buttons if b["text"] == "Submit application")
        try:
            out = runner._submit(page, Greenhouse(), sub, ctx, [], [], shot)
        except (Blocked, Unconfirmed) as e:
            out = e
        clicks = None if page.is_closed() else page.evaluate("window.clicks")
        browser.close()
    return out, clicks, (focus or [None])[0]


def test_person_types_the_code_and_the_confirmation_is_seen():
    out, clicks, _ = _run("type('AB12CD34'); go.click()", mailbox=_NoMailbox())
    assert out.status == "submitted" and clicks == 2  # the agent's click and the person's


def test_a_wrong_code_can_be_corrected():
    out, clicks, _ = _run("type('WRONG000'); go.click(); setTimeout(() => { type('AB12CD34'); go.click() }, 2500)")
    assert out.status == "submitted" and clicks == 3


def test_nobody_types_so_nothing_was_submitted(monkeypatch):
    monkeypatch.setattr(runner, "CODE_WAIT_SECONDS", 3)
    out, clicks, focus = _run("", mailbox=_NoMailbox())
    assert isinstance(out, Blocked) and "没有提交" in str(out)
    assert clicks == 1 and focus == "c0"  # not clicked again; the cursor was waiting in the first box


def test_typed_but_no_confirmation_is_unconfirmed(monkeypatch):
    monkeypatch.setattr(runner, "CODE_WAIT_SECONDS", 3)
    out, clicks, _ = _run("type('AB12CD34')")
    assert isinstance(out, Unconfirmed) and str(out).startswith("点了提交但") and clicks == 1


def test_closing_the_window_is_unconfirmed():
    out, _, _ = _run("", close_after=1)
    assert isinstance(out, Unconfirmed) and "窗口被关掉" in str(out)


def test_without_a_window_it_stops_and_says_how():
    out, clicks, _ = _run("", headed=False)
    assert isinstance(out, Blocked) and "--headed" in str(out) and "GMAIL" not in str(out) and clicks == 1
