"""From a company's own posting page to its Greenhouse form. Made-up pages; nothing goes online."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import adapters, forms
from jobagent.apply.adapters import Blocked, Failed, Greenhouse

HOME, EMBED = "https://acme.example/jobs/listing?gh_jid=42", "https://job-boards.greenhouse.io/embed/job_app?for=acmeinc&token=42"
ROW = {"url": HOME, "company": "Acme", "screen_json": None}
APPLY, NEXT = "<h1>Intern</h1><a href='/apply/42'>Apply now</a>", "https://acme.example/apply/42"
LETTER = "<footer><form><label for=n>Work email</label><input id=n type=email><button type=button onclick='window.sent=1'>Continue</button></form></footer>"
FORM = "<form id=application-form><label for=f>First Name</label><input id=f><label for=e>Email</label><input id=e><label for=r>Resume</label><input id=r type=file></form>"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def visit(browser, monkeypatch):
    """visit(pages): open the posting with these pages online; Greenhouse's job feed has nothing for it."""
    page = browser.new_page()
    wait = page.wait_for_timeout
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: wait(min(ms, 50)))

    def go(pages: dict):
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=pages.get(r.request.url.split("#")[0], "nothing here")))
        monkeypatch.setattr(adapters, "_greenhouse_board", lambda url, row: None)
        Greenhouse().open(page, ROW, SimpleNamespace(posting=""), forms.snapshot)
    yield page, go
    page.close()


def test_an_embedded_form_is_opened_itself(visit):
    page, go = visit
    go({HOME: f"<h1>Intern</h1><iframe src='{EMBED}'></iframe>" + LETTER, EMBED: FORM})
    assert page.url == EMBED


def test_apply_is_pressed_when_the_board_is_unknown(visit):
    page, go = visit
    go({HOME: APPLY + LETTER, NEXT: f"<iframe src='{EMBED}'></iframe>", EMBED: FORM})
    assert page.url == EMBED


def test_a_newsletter_box_is_not_an_application(visit):
    page, go = visit
    with pytest.raises(Failed, match="没找到 Greenhouse 申请表"):
        go({HOME: "<h1>Intern</h1>" + LETTER})
    assert page.locator("#n").input_value() == "" and not page.evaluate("window.sent")


def test_a_site_that_refuses_is_not_called_a_missing_form(visit):
    page, go = visit
    with pytest.raises(Blocked, match="网站拒绝访问"):  # An employer
        go({HOME: "<h1>403 Forbidden</h1>"})
    assert page.url == HOME


def test_a_form_on_the_companys_own_page_still_counts(visit):
    page, go = visit
    go({HOME: "<h1>Intern</h1>" + FORM + LETTER})
    assert page.url == HOME


def test_apply_is_left_alone_when_the_form_is_already_there(visit):
    """Its Apply reloads the part of the page that holds the form, which then says "Content missing"."""
    page, go = visit
    form = FORM.replace("</form>", "<button>Submit your application</button></form>")
    go({HOME: "<a href='#' onclick=\"document.querySelector('#application-form').remove()\">Apply now</a><button type=button>Next</button>" + form})
    assert page.locator("#application-form").count() == 1


def test_a_human_check_is_left_to_the_runner(visit):
    page, go = visit
    challenge = "<iframe style='width:400px;height:400px' src='https://geo.captcha-delivery.com/captcha/?x=1'></iframe><iframe style='width:400px;height:400px' src='https://www.google.com/recaptcha/api2/bframe'></iframe>"
    go({HOME: APPLY + challenge, NEXT: FORM})  # Apply is not pressed with the check in front of it
    assert page.url == HOME


def test_a_human_check_that_comes_up_late_is_left_to_the_runner(visit):
    page, go = visit
    late = APPLY + """<script>setTimeout(() => document.body.insertAdjacentHTML('beforeend',
      "<iframe style='width:400px;height:400px' src='https://www.google.com/recaptcha/api2/bframe'></iframe>"), 150)</script>"""
    go({HOME: late, NEXT: FORM})
    assert page.url == HOME


def test_a_bare_thank_you_where_the_form_was():
    """没确认 at first, and its email came a minute later."""
    snap = lambda text, *buttons: SimpleNamespace(text=text, url=HOME, errors=[], fields=[], buttons=[{"id": "b", "text": t} for t in buttons])  # noqa: E731
    asks = "Ready to Apply? Applications beyond this limit will not be considered."
    assert Greenhouse().is_success(snap(asks + "\nThank you", "Search jobs"))
    assert not Greenhouse().is_success(snap(asks + " First Name")) and not Greenhouse().is_success(snap(asks + " Thank you", "Submit your application"))
    assert not Greenhouse().is_success(snap("Thank you for reading. Content missing")) and not Greenhouse().is_success(snap(asks + " Thank you for your patience. There was a problem"))


def test_a_talent_community_beside_apply_is_not_the_application(visit):
    page, go = visit
    community = "<h2>Join our talent community</h2>" + FORM.replace("application-form", "tc").replace("</form>", "<button>Submit</button></form>")
    go({HOME: APPLY + community, NEXT: f"<iframe src='{EMBED}'></iframe>", EMBED: FORM})
    assert page.url == EMBED


def test_usercentrics_window_is_denied_inside_its_shadow_root(browser):
    """An employer: it lay over Apply, some seconds after the page had loaded."""
    from jobagent.apply import adapters
    page = browser.new_page()
    page.set_content("""<div id=usercentrics-root></div><script>const r = document.getElementById('usercentrics-root').attachShadow({mode: 'open'});
      r.innerHTML = '<div id=w><button>Save Settings</button><button>Deny</button><button>Accept All</button></div>';
      r.querySelectorAll('button').forEach((x) => x.onclick = () => { window.hit = x.innerText; r.getElementById('w').remove(); });</script>""")
    adapters.deny_usercentrics(page)
    assert page.evaluate("window.hit") == "Deny"
    adapters.deny_usercentrics(page)
    page.close()
