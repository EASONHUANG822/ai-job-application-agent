"""Chromium sees only these local fixtures. No request reaches a job board or a mailbox."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from playwright.sync_api import sync_playwright

from jobagent import code_access, onboard
from jobagent.apply import runner
from jobagent.apply.adapters import Blocked, Greenhouse, Unconfirmed


URL = "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=123"
ADDRESS = "alex.rivera@example.com"
PROMPT = "Please verify your email. Enter the verification code sent to your email."
SINGLE = '<input id="otp" autocomplete="one-time-code" maxlength="6">'
SPLIT = "".join(f'<input maxlength="1" aria-label="Security code {i}">' for i in range(8))
PAGE = """
<form onsubmit="return false">
  <input aria-label="Name" value="Alex">
  <div id="prompt" hidden>
    <p>%s</p><input aria-label="ZIP Code" id="zip">
    <section>%s</section>
  </div>
  <button type="button" id="go">Submit application</button>
</form>
<footer>This site is protected by reCAPTCHA and the Google Privacy Policy applies.</footer>
<script>
  window.clicks = 0;
  const promptBox = document.getElementById('prompt');
  const typed = () => [...document.querySelectorAll('section input')].map(e => e.value).join('');
  const finish = () => {
    window.entered = typed();
    window.zipValue = document.getElementById('zip').value;
    document.body.innerHTML = '<h1>Thank you for applying.</h1>';
  };
  document.getElementById('go').onclick = () => {
    if (++window.clicks == 1) { promptBox.hidden = false; return; }
    %s
  };
</script>
"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        instance = p.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture
def form(browser, monkeypatch, tmp_path):
    page = browser.new_page()
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(20)
    box = SimpleNamespace(address=ADDRESS, wait_for_application_code=Mock(return_value="001234"))
    lookup = Mock(return_value=box)
    monkeypatch.setattr(code_access, "mailbox", lookup)
    open_search = Mock(return_value=True)
    monkeypatch.setattr(runner.webbrowser, "open_new_tab", open_search)
    ctx = SimpleNamespace(profile={"contact": {"email": ADDRESS}}, db_path=None, row={"company": "Acme", "id": "x"},
                          headed=False, mode="submit", mailbox=None, shots_dir=tmp_path)

    shots = []

    def shot(tag):  # like the real one: nothing is saved while a code may be on the page
        if not ctx.code_active:
            shots.append((tag, page.evaluate("typeof entered === 'undefined' ? '' : [...document.querySelectorAll('section input')].map(i => i.value).join('')")))

    def run(prompt=PROMPT, controls=SINGLE, url=URL, finish="finish()", extra=""):
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=PAGE % (prompt, controls, finish)))
        page.goto(url)
        if extra:
            page.evaluate(extra)
        adapter = Greenhouse()
        button = adapter.submit_button(runner.forms.snapshot(page))
        return runner._submit(page, adapter, button, ctx, [], [], shot)
    yield SimpleNamespace(page=page, run=run, ctx=ctx, read=box.wait_for_application_code, lookup=lookup, box=box,
                          open_search=open_search, shots=shots)
    page.close()


@pytest.mark.parametrize("headed,controls,code", [(False, SINGLE, "001234"), (True, SPLIT, "Ab34Cd56")])
def test_code_from_keychain_mailbox_only_goes_to_right_boxes(form, headed, controls, code, caplog):
    form.ctx.headed = headed
    form.read.return_value = code
    out = form.run(controls=controls)
    assert out.status == "submitted" and form.page.evaluate("clicks") == 2
    assert form.page.evaluate("entered") == code and form.page.evaluate("zipValue") == ""
    form.lookup.assert_called_once_with(ADDRESS)
    form.open_search.assert_not_called()
    form.read.assert_called_once()
    company, since = form.read.call_args.args
    assert company == "Acme" and since.tzinfo and 30 <= form.read.call_args.kwargs["timeout"] <= 60
    assert code not in repr(out) + caplog.text


def test_auto_advancing_form_is_not_submitted_twice(form):
    out = form.run(extra="() => { document.querySelector('section input').oninput = finish }")
    assert out.status == "submitted" and form.page.evaluate("clicks") == 1


def test_human_check_code_is_filled_from_the_mailbox_without_a_window(form):
    form.read.return_value = "Ab34Cd56"
    out = form.run(prompt="A verification code was sent to your email. To submit your application, "
                          "enter the 8-character code to confirm you're a human.", controls=SPLIT)
    assert out.status == "submitted"
    assert form.page.evaluate("entered") == "Ab34Cd56" and form.page.evaluate("clicks") == 2
    form.lookup.assert_called_once_with(ADDRESS)
    form.read.assert_called_once()


POSTING = "() => document.body.insertAdjacentHTML('afterbegin', '<p>You will collect human behavior and robot teleoperation data.</p>')"


def test_a_robot_in_the_posting_is_not_a_human_check(form):
    # It went to the user, though Greenhouse had only sent a code
    assert form.run(extra=POSTING).status == "submitted" and form.page.evaluate("entered") == "001234"


@pytest.mark.parametrize("prompt", ["Verify your email. Security code. Prove you're not a robot.", "Verify your email. Security code. Unusual traffic."])
def test_a_check_that_comes_up_after_the_click_still_stops_it(form, prompt):
    with pytest.raises(Blocked, match="--headed"):
        form.run(prompt=prompt, extra=POSTING)
    form.lookup.assert_not_called()


@pytest.mark.parametrize("options", [
    {"prompt": "Verify your email. Security code. Prove you're not a robot."},
    {"prompt": "Access denied. Verify your email. Verification code."},
    {"prompt": "Enter a security code to sign in."},
    {"url": "https://job-boards.greenhouse.io.untrusted.example/jobs"},
    {"url": "http://job-boards.greenhouse.io/jobs"},
    {"controls": ""},
    {"controls": SINGLE + SINGLE},
    {"controls": '<input aria-label="Security code" value="12">'},
])
def test_never_requests_mail_for_untrusted_or_ambiguous_prompt(form, options):
    with pytest.raises(Blocked, match="--headed"):
        form.run(**options)
    form.lookup.assert_not_called()
    assert form.page.evaluate("clicks") == 1


@pytest.mark.parametrize("reason", ["timeout", "error", "wrong-length", "no-mailbox", "other-mailbox"])
def test_no_code_leak_and_no_second_click_on_failure(form, reason, caplog):
    if reason == "error":
        form.read.side_effect = OSError("private exception")
    elif reason == "other-mailbox":
        form.box.address = "different@example.com"
    elif reason == "no-mailbox":
        form.lookup.return_value = None
    else:
        form.read.return_value = None if reason == "timeout" else "Ab34Cd56"
    with pytest.raises(Blocked, match="--headed") as exc:
        form.run()
    assert form.page.evaluate("clicks") == 1 and not form.page.evaluate("typed()")
    assert "private exception" not in str(exc.value) + caplog.text
    if reason == "other-mailbox":
        form.read.assert_not_called()


def test_user_typing_while_waiting_is_never_overwritten(form):
    def type_by_hand(*args, **kw):
        form.page.locator("#otp").fill("012345")
        return "001234"
    form.read.side_effect = type_by_hand
    with pytest.raises(Unconfirmed):
        form.run()
    assert form.page.evaluate("typed()") == "012345" and form.page.evaluate("clicks") == 1


def test_unexpected_error_after_code_does_not_record_it_or_retry(form, caplog):
    with pytest.raises(Unconfirmed) as exc:
        form.run(finish="promptBox.innerHTML += '<p role=alert>Invalid code 001234</p>'")
    assert "001234" not in str(exc.value) + caplog.text and "Invalid code ***" in str(exc.value)
    assert form.page.evaluate("clicks") == 2 and form.read.call_count == 1


WORD = """() => document.body.insertAdjacentHTML('afterbegin', '<p>An <span class="NormalTextRun ContextualSpellingAndGrammarErrorV2Themed SCXW1">equal-opportunity</span> employer with <span class="NormalTextRun SpellingErrorV2Themed">SEO</span></p>%s')"""


def test_a_posting_pasted_from_word_does_not_stop_the_last_click(form):
    """Several employers: Word's marks for doubtful spelling were taken for errors, so the code was
    typed and never sent; three of those stopped the whole line for the night."""
    assert form.run(extra=WORD % "").status == "submitted" and form.page.evaluate("entered") == "001234" and form.page.evaluate("clicks") == 2


def test_red_text_that_was_there_before_the_code_does_not_stop_the_last_click(form):
    assert form.run(extra=WORD % "<p class=error-note>Closing soon</p>").status == "submitted" and form.page.evaluate("clicks") == 2


def test_red_text_that_the_typed_code_brings_up_does(form):
    with pytest.raises(Unconfirmed, match="Expired"):
        form.run(extra="() => { document.querySelector('section input').oninput = () => { promptBox.insertAdjacentHTML('beforeend', '<p role=alert>Expired</p>') } }")
    assert form.page.evaluate("clicks") == 1


def test_red_text_while_the_code_is_still_being_sent_is_waited_out(form):
    """An employer: given up on at the first red text, and nobody could tell afterwards."""
    out = form.run(finish="promptBox.innerHTML += '<p role=alert>Checking</p>'; setTimeout(() => { document.body.innerHTML = '<h1>Thank you for applying</h1>' }, 3000)")
    assert out.status == "submitted"


def test_manual_completion_if_mailbox_unavailable(form, caplog):
    form.ctx.headed = True
    form.ctx.profile["contact"]["email"] = form.box.address = "fictional@gmail.com"
    def unavailable(*args, **kw):
        form.page.evaluate("setTimeout(() => { document.querySelector('#otp').value='654321'; go.click() }, 100)")
        return None
    form.read.side_effect = unavailable
    assert form.run().status == "submitted"
    assert form.page.evaluate("entered") == "654321" and "fictional" not in caplog.text
    link = form.open_search.call_args.args[0]
    assert link.startswith("https://mail.google.com/") and "#search/" in link and "greenhouse" in link


def test_env_fallback_and_read_only_check_use_the_same_address(form, monkeypatch):
    form.lookup.return_value = None
    form.ctx.mailbox = form.box
    assert form.run().status == "submitted"
    monkeypatch.setattr(code_access, "configured", lambda address: False)
    monkeypatch.setenv("GMAIL_ADDRESS", "")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "fictional")
    check = Mock()
    monkeypatch.setattr(code_access, "check_imap", check)
    onboard._env_checks(False, True, ADDRESS)
    assert check.call_args.args[0].address == ADDRESS


def test_the_confirmation_page_is_saved_after_an_emailed_code_without_the_code(form):
    assert form.run().status == "submitted"
    assert [t for t, _ in form.shots] == ["before-submit", "submitted"]  # nothing while the code was on the page
    assert all(shown == "" for _, shown in form.shots)
    assert form.ctx.code_active  # the address and errors of this application stay out of the log


def test_word_marks_are_not_errors_but_a_field_error_is(browser):
    page = browser.new_page()
    page.set_content('<p><span class="ContextualSpellingAndGrammarErrorV2Themed">real</span> <span class="SpellingErrorV2Themed">SEO</span></p>'
                     '<input aria-label="Name"><span class="field-error">Name is required</span>')
    assert runner.forms.snapshot(page, None).errors == ["Name is required"]
    page.close()
