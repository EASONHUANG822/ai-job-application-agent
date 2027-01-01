"""Workday lists what a password needs. An employer, PIMCO, Citi and Blizzard refused the first one without making an account, and the page's
own "Already have an account? Sign In" was read as "there is one": eight applications given up."""
import json
import re
from types import SimpleNamespace

import pytest
from jobagent import config
from jobagent.apply import accounts, adapters, forms
from playwright.sync_api import sync_playwright

FIRST, SECOND = "Short-pw1", "A-much-longer-pw2"
MAIL = "alex@example.com"
JOB = "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/X/apply"
SHARED = "https://wd12.myworkdaysite.com/en-US/recruiting/{}/Jobs/job/X/apply"

# As Workday draws it: the rules above the boxes, the way back to signing in below them. The site itself
# decides what it takes; an account that is made signs the applicant straight in.
PAGE = """<title>Careers</title><div id="app"></div><script>
const LEAST = %d, OLD = %s, made = JSON.parse(sessionStorage.made || 'null'); window.log = [];
const box = (a, t) => `<label>${a} <input type="${t}" data-automation-id="${a}"></label>`;
const of = (a) => document.querySelector(`[data-automation-id="${a}"]`).value;
function signIn(err) { app.innerHTML = `<div data-automation-id="applyFlowPage"><h3>Sign In</h3>${err ? `<div data-automation-id="errorMessage">${err}</div>` : ''}
  ${box('email', 'text')}${box('password', 'password')}<button data-automation-id="signInSubmitButton" onclick="enter()">Sign In</button>
  <button data-automation-id="createAccountLink" onclick="create()">Create Account</button></div>`; }
function create(err) { app.innerHTML = `<div data-automation-id="applyFlowPage"><h3>Create Account</h3>${err ? `<div data-automation-id="errorMessage">${err}</div>` : ''}
  <div>Password Requirements:</div><ul data-automation-id="passwordRulesList"><li>A numeric character</li><li>An uppercase character</li><li>A minimum of ${LEAST} characters</li></ul>
  ${box('email', 'text')}${box('password', 'password')}${box('verifyPassword', 'password')}
  <button data-automation-id="createAccountSubmitButton" onclick="make()">Create Account</button>
  <div>Already have an account? <button data-automation-id="signInLink" onclick="signIn()">Sign In</button></div></div>`; }
function form() { app.innerHTML = '<div data-automation-id="applyFlowPage"><label>First Name <input></label></div>'; }
function enter() { log.push(['in', of('password')]); of('password') === (made || OLD) ? form() : signIn('You may have entered the wrong email address or password or your account might be locked.'); }
function make() { const p = of('password'); log.push(['make', p]);
  if (p !== of('verifyPassword') || p.length < LEAST) return create('Error: The password does not meet the requirements.');
  sessionStorage.made = JSON.stringify(p); form(); }
create();
</script>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def visit(browser, monkeypatch):
    accounts._second_path().unlink(missing_ok=True)
    accounts._second_now.clear()
    monkeypatch.setattr(accounts, "backup_password", lambda: visit.second)
    monkeypatch.setattr(adapters.Workday, "_verify_via_email", lambda self, *a, **kw: pytest.fail("waited for an email"))
    pages = []

    def visit(url=JOB, least=12, old=None):
        """One application: what became of it, and every password the site was given."""
        page = browser.new_page()
        pages.append(page)
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=PAGE % (least, json.dumps(old))))
        wait = page.wait_for_timeout
        page.wait_for_timeout = lambda ms: wait(min(ms, 20))
        page.goto(url)
        ctx = SimpleNamespace(mode="submit", accounts_in_dry_run=False, credentials=(MAIL, FIRST), profile={"contact": {"email": MAIL}}, mailbox=None, qa=[],
                              workday_auth_attempts=0, workday_signin_tried=False, workday_account_created=False, workday_verified=False)
        w, end = adapters.Workday(), "form"
        try:
            while w.handle_auth(page, forms.snapshot(page), ctx):
                pass
        except adapters.Blocked as e:
            end = str(e)
        return end, page.evaluate("window.log")
    visit.second = SECOND
    yield visit
    for page in pages:
        page.close()
    accounts._second_path().unlink(missing_ok=True)


def test_a_password_too_short_for_the_site_gives_way_to_the_second(visit):
    end, given = visit()
    assert end == "form" and given == [["in", FIRST], ["make", SECOND]]
    # the next job there signs in with that one at once
    end, given = visit(old=SECOND)
    assert end == "form" and given == [["in", SECOND]]


def test_the_first_password_stays_where_it_will_do(visit):
    end, given = visit(least=8)
    assert end == "form" and given == [["in", FIRST], ["make", FIRST]]
    assert not accounts._second_path().exists() or not json.loads(accounts._second_path().read_text())
    assert visit(old=FIRST) == ("form", [["in", FIRST]])  # an account from before the site asked for twelve


@pytest.mark.parametrize("second", ["", "Also-short2"])
def test_no_password_that_will_do_stops_at_once_and_makes_none_up(visit, second):
    visit.second = second
    end, given = visit()
    assert "minimum of 12 characters" in end and given == [["in", FIRST]]
    assert FIRST not in end and (not second or second not in end)
    # once a better one is written down, it is used
    visit.second = SECOND
    end, given = visit()
    assert end == "form" and given[-1] == ["make", SECOND]


def test_a_third_password_where_the_second_is_too_short(visit, monkeypatch):
    """International Mission Board: a minimum of 15 characters."""
    third = "x" * len(SECOND) + "-Long3nough"
    monkeypatch.setattr(accounts, "third_password", lambda: third)
    accounts._third_path().unlink(missing_ok=True)
    accounts._third_now.clear()
    try:
        end, given = visit(least=len(SECOND) + 1)
        assert end == "form" and given == [["in", FIRST], ["make", third]]
        end, given = visit(least=len(SECOND) + 1, old=third)
        assert end == "form" and given == [["in", third]]
        assert visit(SHARED.format("beta"))[1] == [["in", FIRST], ["make", SECOND]]  # elsewhere the second will do
    finally:
        accounts._third_now.clear()
        accounts._third_path().unlink(missing_ok=True)


def test_employers_that_share_an_address_are_kept_apart(visit):
    assert visit(SHARED.format("beta"))[0] == "form"
    assert json.loads((config.DATA_DIR / "second_password.json").read_text()) == ["workday:wd12.myworkdaysite.com/beta"]
    assert visit(SHARED.format("gamma"), least=8)[1][0] == ["in", FIRST]


@pytest.mark.parametrize("said, short, long", [
    ("A minimum of 12 characters", True, False), ("At least 12 characters", True, False), ("Minimum length: 12 characters", True, False),
    ("A maximum of 12 characters", False, True), ("At least 1 special character", False, False), ("A minimum of 8 characters", False, False)])
def test_what_the_list_asks_for(said, short, long):
    def refused(password):
        return any(not met(password, m) for rule, met in adapters._PASSWORD_NEEDS for m in rule.finditer(said))
    assert (refused(FIRST), refused(SECOND)) == (short, long)
    assert re.search("character", said)
