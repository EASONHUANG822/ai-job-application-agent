"""Signing in and registering on hiring sites (accounts.py, ats_successfactors.py). Every page is local: the fake employer
below answers for career5.successfactors.eu and jobs.acme.example, and nothing else can be reached."""
import base64
import json
import logging
import traceback
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from jobagent import config, rules, shared
from jobagent.apply import accounts, adapters, ats_successfactors, forms
from jobagent.apply.adapters import Blocked, Failed
from jobagent.apply.ats_successfactors import SuccessFactors
from playwright.sync_api import sync_playwright

MAIL, SECRET = "alex.rivera@example.com", "Tr1cky-Passw0rd"
SF, POSTING = "https://career5.successfactors.eu/careers?company=acme", "https://jobs.acme.example/job/1"
ROBOT = '<div style="height:80px"><textarea name="g-recaptcha-response" style="display:none"></textarea><iframe src="https://www.google.com/recaptcha/api2/anchor?k=x" width=304 height=78></iframe></div>'
OPTIONS = "<option value=''>Select</option><option>Canada</option><option>United States</option><option>United States Minor Outlying Islands</option>"
TENANT = '<input type=hidden name=career_company value=acme>'  # the address of these pages doesn't name the employer


class Employer:
    """A SuccessFactors tenant: its pages, its accounts, and what was sent to it."""
    def __init__(self):
        self.users, self.seen, self.applied, self.user = {}, [], 0, ""
        self.error, self.robot, self.extra, self.combined, self.jump = "", "", "", False, False
        self.passcode, self.waiting = "", {}  # the one emailed before the account is made
        self.words = "The passcode entered is incorrect. Please try again."  # about a wrong one
        self.after_code = SF
        self.broken = 0  # how many visits get only "An error occurred"
        self.loading = 0  # how long the form stays under its "Loading..." cover, in ms
        self.slow = 0  # how long it takes to answer a sign-in or a registration, in ms
        self.accept = "Accept"
        self.words_on_signin = ""
        self.inactive, self.resent = False, 0  # the account's activation link hasn't been opened
        self.refuse = ""  # what the registration page answers instead of making the account
        self.forgets = False  # which job it was about: after signing in it shows the search, or the address given here
        self.lists, self.drops = 0, False  # visits to the employer's own list of jobs, and whether one is signed out there

    def signin(self):
        jump = "onblur=\"document.getElementById('need').style.height='60px'\"" if self.jump else ""
        return (f'<title>Career Opportunities: Sign In</title><p>{self.words_on_signin}</p><p role="alert">{self.error}</p><form method=post action="/signin">{TENANT}<h2>Already have an account?</h2>'
                f'<label for=u>Email Address:*</label><input id=u name=username {jump}><div id=need></div><label for=p>Password:*</label><input id=p type=password name=password>'
                f'{self.robot}<input type=button value=Show><button>Sign In</button></form><h2>Not a registered user yet?</h2><a href="/create">Create an account</a> to apply')

    def create(self):
        return (f'<title>Create an Account</title><p>Already a registered user? <a href="/signin">Please sign in</a></p><p role="alert">{self.error}</p>'
                f'<form method=post action="/create">{TENANT}<ul><li>Password must be at least 8 characters long.</li></ul>'
                '<label for=a>Email Address:*</label><input id=a name=mail><label for=b>Retype Email Address:*</label><input id=b name=mail2>'
                '<label for=c>Choose Password:*</label><input id=c type=password name=pw><label for=d>Retype Password:*</label><input id=d type=password name=pw2>'
                '<label for=e>First Name:*</label><input id=e name=first><label for=f>Last Name:*</label><input id=f name=last>'
                f'<label for=g>Country/Region of Residence:*</label><select id=g name=country>{OPTIONS}</select>'
                '<table><tr><td>Make My Profile Visible to:*</td><td><input type=radio name=seen value=1 aria-label="Any company recruiter worldwide">'
                '<input type=radio name=seen value=2 aria-label="Only recruiters managing jobs I apply to"></td></tr></table>'
                '<label for=n>Notification:</label><input type=checkbox id=n name=alerts checked> Receive new job posting notifications'
                f'<input type=checkbox id=m name=adverts checked><label for=m>Hear more about career opportunities</label>{self.extra}'
                '<label for=t>Terms of Use:*</label><a id=dataPrivacyId role=button tabindex=0 onclick="document.getElementById(\'dlg\').style.display=\'block\'">Read and accept the data privacy statement.</a>'
                '<input type=hidden id=ok name=terms><button id=fbclc_createAccountButton>Create Account</button></form>'
                '<div id=dlg role=dialog style="display:none">Data Privacy Consent Statement of Acme <button onclick="document.getElementById(\'ok\').value=\'yes\';'
                f'document.getElementById(\'dlg\').style.display=\'none\'">{self.accept}</button><button>Decline</button></div>')

    def form(self):
        new = "" if self.user else ('<a href="/signin">Please sign in</a><label for=a>Email Address:*</label><input id=a><label for=c>Choose Password:*</label>'
                                    '<input id=c type=password><label for=d>Retype Password:*</label><input id=d type=password>')
        if self.user and self.loading:
            return ('<title>Career Opportunities: Intern (1)</title><div id=c class=sfloadingIcon style="position:fixed;inset:0">Loading...</div><div id=f></div><script>'
                    f'setTimeout(() => {{ document.getElementById("c").remove(); document.getElementById("f").innerHTML = "<input aria-label=Phone><span id=9:_submitBtn>Apply</span>"; }}, {self.loading})</script>')
        return f'<title>Career Opportunities: Intern (1)</title><form method=post action="/apply">{new}<label for=ph>Mobile Phone:*</label><input id=ph><button id=fbqa_apply>Apply</button></form>'

    def handle(self, route):
        req, u = route.request, urlsplit(route.request.url)
        data = {k: v[0] for k, v in parse_qs(req.post_data or "", keep_blank_values=True).items()}
        show = lambda body: route.fulfill(content_type="text/html; charset=utf-8", body=f"<body>{body}</body>")  # noqa: E731
        # not a 302: Playwright doesn't route where a redirect leads, so it would go out to the real site
        go = lambda to: show(f'<script>location.replace("{to}")</script>')  # noqa: E731
        if u.hostname == "jobs.acme.example" and u.path == "/search/":
            self.lists, self.user = self.lists + 1, "" if self.drops else self.user
            return show('<title>All jobs</title><input aria-label="Search by keyword"><a href="/job/2">Another job</a>')
        if u.hostname == "jobs.acme.example":
            return show(f'<input aria-label="Search by keyword"><h1>Intern</h1><a href="{SF}">Apply now »</a>')
        if u.hostname == "www.google.com":
            return show("robot?")
        if u.hostname != "career5.successfactors.eu":
            return route.abort()
        if u.path == "/search":
            return show("<title>Career Opportunities</title><h2>Search for Openings</h2><label for=k>Keywords</label><input id=k><button>Search</button>")
        after = SF if not self.forgets else self.forgets if isinstance(self.forgets, str) else "https://career5.successfactors.eu/search?career_ns=job_listing_summary"
        if data:
            self.seen.append((u.path, data))
            if self.slow:
                self.wait(self.slow)
        if u.path == "/apply":
            self.applied += 1
        if u.path == "/signin" and data:
            if self.users.get(data["username"]) == data["password"]:
                if self.inactive:
                    return go("https://career5.successfactors.eu/inactive")
                self.user, self.error = data["username"], ""
                return go(after)
            self.error = "Invalid email address or password. Please re-enter your login info."
        elif u.path == "/create" and data:
            if data["mail"] in self.users:
                self.error = "An account with this email already exists."
            elif self.refuse:
                self.error = self.refuse
            elif self.passcode:
                self.waiting = data
                return go("https://career5.successfactors.eu/passcode")
            else:
                self.users[data["mail"]], self.user, self.error = data["pw"], data["mail"], ""
                return go(after)
        elif u.path == "/passcode" and data:
            if data["pc"] == self.passcode:
                self.users[self.waiting["mail"]], self.user = self.waiting["pw"], self.waiting["mail"]
                return go(self.after_code)
            self.error = self.words
        elif not data:
            self.error = ""
        if u.path == "/passcode":
            return show(f'<title>Create an Account</title><a href="/signin">Please sign in</a><form method=post action="/passcode">{TENANT}<p>We’ve sent a one-time password to your email address.</p>'
                        f'<label for=pc>*Passcode:</label><input id=pc type=password name=pc><p role="alert">{self.error}</p><button>Continue</button></form>')
        if u.path == "/resend":
            self.resent += 1
        if u.path == "/activate":
            self.inactive = False
            return show("<h1>Your account is active.</h1>")
        if u.path in ("/inactive", "/resend"):
            return show("<h1>Career Opportunities: Create an Account</h1><h2>Activation Email Sent</h2><p>You've successfully created your account, but it's not activated yet.</p>"
                        "<p>To send the activation link to your email again, click the Resend button.</p><button onclick=\"location.href='/resend'\">Resend</button>")
        if u.path == "/careers" and self.broken:
            self.broken -= 1
            return show("<h1>SuccessFactors</h1><p>An error occurred while processing your request. Please go back to your original page and check the URL.</p>")
        if u.path == "/create":
            return show(self.create())
        if u.path == "/signin" or not (self.user or self.combined):
            return show(self.signin())
        return show(self.form())


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])  # whatever slips past the routes stays here
        yield b
        b.close()


@pytest.fixture
def acme():
    return Employer()


@pytest.fixture
def page(browser, acme, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(accounts, "_locks", {})
    context = browser.new_context()
    context.route("**/*", acme.handle)
    page = context.new_page()
    page.set_default_timeout(3000)
    wait = acme.wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 30))
    yield page
    context.unroute_all(behavior="ignoreErrors")  # a test may end while the fake employer still thinks
    context.close()


def job(**kw):
    return SimpleNamespace(**{"mode": "dry_run", "accounts_in_dry_run": True, "credentials": (MAIL, SECRET), "profile": config.profile(), "headed": False,
                              "row": {"id": "j1", "company": "Acme", "url": POSTING}, "qa": [], "guest_tried": False, **kw})


def go(page, ctx, passes=8):
    a = SuccessFactors()
    a.open(page, ctx.row, ctx, forms.snapshot)
    for _ in range(passes):
        if not a.handle_auth(page, forms.snapshot(page, None), ctx):
            page.wait_for_function("document.title && document.readyState === 'complete'")
            return
    raise AssertionError("sign-in never ended")


@pytest.mark.parametrize("button,made", [("Acknowledge", True), ("Accept all marketing", False)])
def test_the_privacy_statement_is_acknowledged_at_netapp_and_nothing_else_is_pressed(page, acme, button, made):
    acme.accept, ctx = button, job()
    if made:
        go(page, ctx)
    else:
        with pytest.raises(adapters.Blocked, match="隐私声明"):
            go(page, ctx)
    assert bool(acme.users) == made and [p for p, _ in acme.seen] == ["/signin", "/create"][:1 + made]


def test_new_employer_signs_in_first_then_registers_with_the_least(page, acme, caplog):
    caplog.set_level(logging.DEBUG)
    ctx = job()
    go(page, ctx)
    assert page.title().endswith("Intern (1)") and not accounts.on_auth_page(page) and acme.applied == 0
    assert [p for p, _ in acme.seen] == ["/signin", "/create"]
    sent = acme.seen[1][1]
    assert (sent["mail"], sent["mail2"], sent["pw"], sent["pw2"]) == (MAIL, MAIL, SECRET, SECRET)
    assert (sent["first"], sent["last"], sent["country"], sent["terms"]) == ("Alex", "Rivera", "United States", "yes")
    assert sent["seen"] == "2" and "alerts" not in sent and "adverts" not in sent  # fewest recruiters, no job alerts, no marketing
    assert [q["basis"] for q in ctx.qa] == ["account"] and "Data Privacy Consent Statement of Acme" in ctx.qa[0]["label"]
    kept = (config.DATA_DIR / "accounts.json").read_text(encoding="utf-8")
    assert list(json.loads(kept)) == ["successfactors:acme"]
    assert SECRET not in kept + caplog.text + json.dumps(ctx.qa)


def test_known_employer_only_signs_in(page, acme):
    acme.users[MAIL] = SECRET
    go(page, job())
    assert [p for p, _ in acme.seen] == ["/signin"] and accounts.known(SuccessFactors().site(page, job()), MAIL)


def test_link_that_moves_when_the_email_box_is_left_is_pressed_again(page, acme):
    acme.jump = True
    go(page, job())
    assert acme.users == {MAIL: SECRET}


@pytest.mark.parametrize("has_account", [True, False])
def test_slow_answer_is_waited_for_and_nothing_is_sent_twice(page, acme, has_account):
    acme.slow = 2500  # An employer took over 15 s; the old page stays on the screen until then
    if has_account:
        acme.users[MAIL] = SECRET
    go(page, job())
    assert [p for p, _ in acme.seen] == (["/signin"] if has_account else ["/signin", "/create"]) and acme.users == {MAIL: SECRET}


def test_site_that_never_answers_is_not_taken_for_signed_in(page, acme, monkeypatch):
    monkeypatch.setattr(accounts, "ANSWER_WAIT", 1)
    acme.users[MAIL], acme.slow = SECRET, 3000
    with pytest.raises(Failed, match="没有回应"):
        go(page, job())
    assert [p for p, _ in acme.seen] == ["/signin"] and not (config.DATA_DIR / "accounts.json").exists()


def test_form_under_its_loading_cover_is_not_the_form_yet(page, acme, monkeypatch):
    acme.users[MAIL], acme.loading = SECRET, 2500
    go(page, job())
    assert page.get_by_label("Phone").is_visible() and acme.applied == 0
    monkeypatch.setattr(ats_successfactors, "FORM_WAIT", 1)
    acme.loading = 60000
    page.goto(SF)
    with pytest.raises(Failed, match="Loading"):
        SuccessFactors().handle_auth(page, forms.snapshot(page, None), job())


@pytest.mark.parametrize("mailed, made", [("482913", True), ("111111", False)])
def test_emailed_passcode_comes_before_the_account(page, acme, monkeypatch, mailed, made):
    """Its Passcode box is of type password; the account's password must not go in there."""
    acme.passcode = "482913"
    monkeypatch.setattr(accounts, "_mailbox", lambda ctx: SimpleNamespace(address=MAIL))
    monkeypatch.setattr(accounts, "_site_mail", lambda *a: [("One-Time Password for Candidate Account Verification", f"Your passcode for account verification is {mailed} Enter this passcode on the page.")])
    if made:
        go(page, job())
    else:
        with pytest.raises(Blocked, match="验证码不对"):
            go(page, job())
    assert [d["pc"] for p, d in acme.seen if p == "/passcode"] == [mailed]
    assert (acme.users == {MAIL: SECRET}) == made == accounts.known(accounts.Site("", "successfactors:acme"), MAIL)


def mailed(monkeypatch, code):
    monkeypatch.setattr(accounts, "_mailbox", lambda ctx: SimpleNamespace(address=MAIL))
    monkeypatch.setattr(accounts, "_site_mail", lambda *a: [("One-Time Password for Candidate Account Verification", f"Your passcode for account verification is {code} Enter this passcode on the page.")])


@pytest.mark.parametrize("said", ["Invalid passcode.", "Incorrect passcode. Please try again.", "The value you entered does not match our records.",
                                  "Verification failed.", "Your one-time password has expired.", "Too many attempts.", ""])
def test_a_refused_code_leaves_no_account_whatever_the_site_says(page, acme, monkeypatch, said):
    acme.passcode, acme.words = "482913", said
    mailed(monkeypatch, "111111")
    with pytest.raises(Blocked, match="验证码"):
        go(page, job())
    assert [d["pc"] for p, d in acme.seen if p == "/passcode"] == ["111111"] and acme.users == {}
    assert not accounts.known(accounts.Site("", "successfactors:acme"), MAIL)


@pytest.mark.parametrize("then", [SF, "https://career5.successfactors.eu/signin"])
def test_an_accepted_code_is_an_account_once_its_box_is_gone(page, acme, monkeypatch, then):
    """Also where the site then asks to sign in: the "Password" box there is not the box for the code."""
    acme.passcode, acme.after_code = "482913", then
    mailed(monkeypatch, "482913")
    go(page, job())
    assert acme.users == {MAIL: SECRET} and accounts.known(accounts.Site("", "successfactors:acme"), MAIL)
    assert [p for p, _ in acme.seen].count("/create") == [p for p, _ in acme.seen].count("/passcode") == 1


def test_two_employers_on_one_system_are_registered_at_one_after_the_other(page, acme, monkeypatch):
    monkeypatch.setattr(accounts, "TURN_WAIT", 0.5)
    other = shared.hold("register-successfactors")  # another window is waiting for its code
    with pytest.raises(Failed, match="正在 successfactors 上注册"):
        go(page, job())
    assert [p for p, _ in acme.seen] == ["/signin"]  # signing in needs no turn
    other.release()
    go(page, job(row={"id": "j2", "company": "Acme", "url": POSTING}))
    assert MAIL in acme.users
    assert (held := shared.hold("register-successfactors"))
    held.release()


def test_an_account_made_while_waiting_for_the_turn_is_signed_in_to(page, acme, monkeypatch):
    """Two jobs at one employer, in two windows."""
    real = shared.hold

    def hold(name):
        acme.users[MAIL] = SECRET  # the other window has just finished
        accounts.remember(accounts.Site("Acme", "successfactors:acme"), MAIL, "程序注册")
        return real(name)
    monkeypatch.setattr(shared, "hold", hold)
    go(page, job())
    assert page.title().endswith("Intern (1)") and [p for p, _ in acme.seen] == ["/signin", "/signin"]


@pytest.mark.parametrize("times,opens", [(1, True), (2, False)])
def test_a_site_that_answers_with_an_error_is_opened_once_more(page, acme, times, opens):
    """An employer."""
    acme.broken = times
    if opens:
        go(page, job())
        assert page.title().endswith("Intern (1)") and MAIL in acme.users
    else:
        with pytest.raises(Failed, match="两次报错"):
            go(page, job())
        assert acme.seen == [] and acme.applied == 0


def test_wrong_password_on_an_existing_account_never_makes_a_second_one(page, acme):
    acme.users[MAIL] = "another"
    with pytest.raises(Blocked, match="忘记密码"):
        go(page, job())
    tries = len(acme.seen)
    with pytest.raises(Blocked, match="忘记密码|登录不上"):  # the next job there: one sign-in, no registration
        go(page, job(row={"id": "j2", "company": "Acme", "url": POSTING}))
    assert [p for p, _ in acme.seen[tries:]] == ["/signin"] and acme.users == {MAIL: "another"}


@pytest.mark.parametrize("change, why", [
    ({"credentials": ("old@example.com", SECRET)}, "不一样"), ({"credentials": None}, "没有找到"), ({"accounts_in_dry_run": False}, "试运行"),
])
def test_nothing_is_typed_without_the_right_address_and_permission(page, acme, change, why):
    with pytest.raises(Blocked, match=why):
        go(page, job(**change))
    assert acme.seen == [] and page.locator("#p").input_value() == ""


def test_human_check_on_the_sign_in_page_is_left_to_the_person(page, acme):
    acme.robot = ROBOT
    with pytest.raises(Blocked, match="人机验证"):
        go(page, job())
    assert acme.seen == [] and page.locator("#u").input_value() == ""


@pytest.mark.parametrize("extra, refuse, why", [
    ("<label for=q>Security Question: your first pet?*</label><input id=q name=q>", "", "密保问题"),
    ("<label for=q>Employee badge number:*</label><input id=q name=q>", "", "资料里没有.*badge"),
    ("", "Password must contain at least one special character such as #. You typed " + SECRET, "不自己换密码"),
])
def test_registration_stops_at_what_only_the_applicant_can_give(page, acme, extra, refuse, why):
    acme.extra, acme.refuse = extra, refuse
    with pytest.raises(Blocked, match=why) as e:
        go(page, job())
    assert acme.users == {} and SECRET not in str(e.value) and accounts.accounts() == {}


def test_form_that_starts_with_account_boxes_goes_through_its_sign_in_link(page, acme):
    acme.combined, acme.users[MAIL] = True, SECRET
    go(page, job())
    assert acme.user == MAIL and not accounts.on_auth_page(page)


def test_signed_in_visitor_lands_on_the_form_and_its_apply_button_is_not_pressed(page, acme):
    acme.user = MAIL
    go(page, job())
    page.goto(SF)
    SuccessFactors().open(page, {"url": SF}, job(), forms.snapshot)
    assert acme.applied == 0 and page.title().endswith("Intern (1)")


def test_password_is_never_read_from_the_page(page):
    page.set_content(f'<label for=p>Password</label><input id=p type=password value="{SECRET}"><input name=x value=shown>')
    snap = forms.snapshot(page, None)
    assert SECRET not in json.dumps(snap.fields) and [f["value"] for f in snap.fields] == ["••••", "shown"]


@pytest.mark.parametrize("html, kinds", [
    ("<form><h1>Create your account</h1><input name=email><input type=password name=password><button>Continue</button></form>", {"register"}),  # UKG
    ("<form><input name=email><input type=password autocomplete=new-password><button>Next</button></form>", {"register"}),
    ("<form><h2>Sign up for news</h2><input name=email><input type=password name=password><button>Log in</button></form>", {"signin"}),
    ("<form><input name=email><input type=password name=password><button>Sign in</button></form>"  # HireTrue: a dialog over the page
     "<form><h1>Create Account</h1><input name=email><input type=password name=new><button>Next</button></form>", {"signin", "register"}),
    ("<form><input name=email><input type=password name=pw><input type=password name=again><button>Register</button></form>", {"register"}),
])
def test_which_password_boxes_are_for_a_new_account(page, html, kinds):
    page.set_content(html)
    got = page.evaluate(accounts._FORMS_JS)
    assert {k for k in ("signin", "register") if k in got} == kinds and got.get("register_button", True) and got.get("signin", True)


def test_account_that_exists_only_after_a_later_page_is_not_noted_yet(page, acme):
    ctx, site = job(), accounts.Site(name="X", key="x", kept_later=True, accept_terms=lambda p: [])
    acme.extra = '<script>document.addEventListener("submit", () => { document.getElementById("ok").value = "yes"; })</script>'
    page.goto(SF)
    while accounts.handle(page, ctx, site):
        pass
    assert acme.users == {MAIL: SECRET} and accounts.accounts() == {} and accounts.signin_failed(ctx, site)


HOSTS = ("successfactors.eu", "acme.example")


@pytest.mark.parametrize("body, link", [
    ('<a href="https://career5.successfactors.eu/verify?t=1">Confirm your email</a><a href="https://acme.example/unsubscribe?verify=1">Unsubscribe</a>',
     "https://career5.successfactors.eu/verify?t=1"),
    ('<a href="https://successfactors.eu.evil.example/verify?t=1">Confirm your email</a>', None),
    ('<a href="http://acme.example/verify?t=1">Confirm</a><a href="https://jobs.acme.example/privacy/verify">Privacy</a>', None),
    ('<a href="https://acme.example/activate/1">Activate</a><a href="https://acme.example/activate/2">Activate</a>', None),  # which one?
    ("Open https://jobs.acme.example/activate/9 to finish.", "https://jobs.acme.example/activate/9"),
])
def test_only_this_sites_own_verification_link_is_opened(body, link):
    assert accounts.read_verification([("Verify your account", body)], HOSTS, "link") == link


def test_verification_code_from_the_newest_email():
    read = lambda *m: accounts.read_verification(list(m), HOSTS, "code")  # noqa: E731
    # An employer, SuccessFactors: a long name between the word and the code, and " :" after "is"
    assert read(("One Time Passcode for Brightstar Lottery Account creation",
                 "Dear\xa0,\nYour One Time Passcode for the Brightstar Lottery \xa0Account creation is :\xa0 482913")) == "482913"
    assert read(("Your code", "<p>Your verification code is: <b>482913</b></p>"), ("Your code", "Your code is 111111")) == "482913"
    assert read(("Hello", "Reference number 482913")) is None
    assert read(("Code", "This code was requested for the position with requisition number: 445566")) is None
    assert read(("Code", "Your code is 482913. If you did not ask for this code please call our help desk on this number: 5551234")) == "482913"
    assert read(("Code", "Your code is 111111. Old code: 222222")) is None


def test_emailed_code_is_typed_and_a_texted_one_is_left_to_the_person(page, monkeypatch):
    ctx, site = job(), accounts.Site(name="X", key="x")
    st = accounts._state(ctx, site)
    st.created, st.since = True, datetime.now(timezone.utc)
    asked = []
    monkeypatch.setattr(accounts, "_mailbox", lambda ctx: SimpleNamespace(address=MAIL))
    monkeypatch.setattr(accounts, "_site_mail", lambda box, since, domains, words: asked.append((since, domains, words)) or [("Code", "Your code is 482913")])
    page.goto("https://career5.successfactors.eu/signin")
    page.set_content("<p>We sent a code by text message to your phone.</p><label for=k>Verification code</label><input id=k><button>Verify</button>")
    with pytest.raises(Blocked, match="短信"):
        accounts.handle(page, ctx, site)
    assert asked == []
    page.set_content("<p>We sent an email.</p><label for=k>Verification code</label><input id=k><button type=button onclick=\"document.title='in ' + k.value; document.body.innerHTML='<p>Thank you</p>'\">Verify</button>")
    assert accounts.handle(page, ctx, site) and page.title() == "in 482913"
    assert asked[0] == (st.since, ("successfactors.eu", "acme.example"), ["acme"])


def test_an_account_that_was_never_activated_gets_its_link_again(page, acme, monkeypatch):
    """An employer: registered in the morning, its email missed; in the evening signing in led to this page, and "no form was found"."""
    acme.users[MAIL], acme.inactive = SECRET, True
    monkeypatch.setattr(accounts, "_mailbox", lambda ctx: SimpleNamespace(address=MAIL))
    monkeypatch.setattr(accounts, "_site_mail", lambda box, since, domains, words: [("Welcome", 'To activate your account, <a href="https://career5.successfactors.eu/activate?k=1">Click Here</a>')] if acme.resent else [])
    go(page, job())
    assert acme.user == MAIL and acme.resent == 1 and not acme.inactive


def test_a_sign_in_page_that_explains_activation_doesnt_stop_a_new_applicant(page, acme):
    acme.words_on_signin = "If your account is not yet activated, please check your email."
    go(page, job())
    assert acme.user == MAIL and MAIL in acme.users


def test_without_a_mailbox_the_person_verifies(page, monkeypatch):
    monkeypatch.setattr(accounts, "_mailbox", lambda ctx: None)
    page.goto("https://career5.successfactors.eu/signin")
    with pytest.raises(Blocked, match="请本人在邮箱里完成验证"):
        accounts._wait_for_mail(page, job(), accounts.Site(name="X", key="x"), accounts._State(), "link")


def test_successfactors_addresses_have_their_own_adapter():
    for url in ("https://career41.sapsf.com/careers?company=x", "https://career5.successfactors.eu/careers?company=x"):
        assert adapters.adapter_for(rules.detect_ats(url)).name == "successfactors"
    assert rules.detect_ats("https://www.notsapsf.com/careers") == "other"


def test_account_is_kept_under_the_employers_name_even_where_a_page_leaves_it_out(page):
    ctx, a = job(), SuccessFactors()
    page.goto(POSTING)
    with pytest.raises(Blocked, match="认不出"):  # never one account for all employers
        a.site(page, ctx)
    page.goto(SF)
    assert a.site(page, ctx).key == "successfactors:acme"
    page.goto(POSTING)
    assert a.site(page, ctx).key == "successfactors:acme"
    with pytest.raises(Blocked, match="认不出"):  # another job doesn't inherit it
        a.site(page, job(row={"id": "j2", "company": "Other", "url": POSTING}))


NEWER = """<title>Career Opportunities: Create an Account</title><form onsubmit="return false"><input name=email placeholder="Email *"><input type=password name=password placeholder="Password *">
<input type=password name=passwordRetype placeholder="Retype Password: *"><input name=profile.firstName placeholder="First Name *"><input name=profile.lastName placeholder="Last Name *">
<label for=c>Country/Region of Residence *</label><select id=c required><option value="">- Select -</option><option>Canada</option><option>United States</option></select>
<p>Make my profile visible to: *</p><input type=radio id=v1 name=data.visibility value=1><label for=v1>Any recruiter within the Group worldwide</label>
<input type=radio id=v2 name=data.visibility value=2><label for=v2>Only recruiters managing jobs I apply to.</label>
<input type=checkbox id=n name=data.newJobPosting checked><label for=n>Receive new job posting notifications</label>
<input type=checkbox id=m name=data.marketing checked><label for=m>Hear more about career opportunities</label>
<input type=checkbox id=gigya-checkbox-terms disabled><label for=gigya-checkbox-terms><a name=dpcs-link role=button onclick="if(document.getElementById('c').value)document.getElementById('d').hidden=false">Read and acknowledge the data privacy statement.</a> *</label>
<input type=submit value=Submit onclick="window.sent=true"></form>
<div id=d class="globalContentBackground sfoverlaycontainer" hidden>Data Privacy Consent Statement <button onclick="document.getElementById('d').hidden=true;document.getElementById('gigya-checkbox-terms').disabled=false">Accept</button><button>Decline</button></div>"""


def test_newer_registration_page_is_filled_with_the_least(page):
    """The statement only opens once the country is chosen, and its box is dead until then."""
    ctx = job()
    page.goto(SF)
    site = SuccessFactors().site(page, ctx)
    assert site.create_link.match("Don't have an account yet?") and site.create_link.match("Create an account")
    assert site.create_link.match("Apply here") and not site.create_link.match("Current Employees Apply Here") and not site.create_link.match("Apply")  # CalPortland
    page.set_content(NEWER)
    assert not SuccessFactors().account_in_form(page)  # two password boxes, but this is the registration, not the application
    accounts.fill_new_account(page, ctx, site, MAIL, SECRET)
    assert site.accept_terms(page)[0].startswith("Data Privacy Consent Statement")
    on = page.evaluate("() => [...document.querySelectorAll('input:checked')].map((e) => e.id)")
    assert on == ["v2", "gigya-checkbox-terms"] and page.locator("#c").input_value() == "United States"
    assert page.locator("[name=passwordRetype]").input_value() == SECRET and page.evaluate("window.sent") is None


@pytest.mark.parametrize("moved", [True, False])
def test_a_slow_next_page_is_not_left_for_the_buttons_own_link(page, acme, moved):
    """The next page had no body for 6 s, and the program went to the button's link, the home page."""
    page.goto(POSTING)
    before, home = page.url, "https://jobs.acme.example/home"

    def slow(p, root=None):
        if moved:
            p.goto(SF)
        raise forms.PlaywrightError("Page.evaluate: TypeError: Cannot read properties of null (reading 'querySelectorAll')")
    snap = forms.snapshot(page, None)
    apply = next(b for b in snap.buttons if b["text"].startswith("Apply now"))
    page.locator(f'[data-ja-id="{apply["id"]}"]').first.evaluate("e => e.removeAttribute('href')")  # a script opens the form
    SuccessFactors()._press(page, {**apply, "href": home}, snap, slow, set())
    assert page.url != before and (page.url == home) == (not moved)


@pytest.mark.parametrize("href,clicks", [("https://jobs.acme.example/home", 2), ("", 1)])
def test_a_click_is_repeated_before_the_buttons_link_leads_away(page, acme, href, clicks):
    """An employer swallows an early click. A button without a link of its own is left to `enter()`."""
    page.goto(POSTING)
    page.set_content('<button onclick="document.title += 1">Apply now</button>')
    snap = forms.snapshot(page, None)
    was, titles = page.goto, []
    page.goto = lambda *a, **k: (titles.append(page.title()), was(*a, **k))
    SuccessFactors()._press(page, {**snap.buttons[0], "href": href}, snap, forms.snapshot, set())
    page.goto = was
    assert (titles or [page.title()]) == ["1" * clicks] and page.url == (href or POSTING)


@pytest.mark.parametrize("url,ours", [
    ("https://career2.successfactors.eu/verify?x=1", True), ("https://successfactors.eu/verify", True),
    ("https://evil.example\\@career2.successfactors.eu/verify?x=1", False),  # a browser goes to evil.example
    ("https://evil.example\\.successfactors.eu/verify", False),
    ("https://someone@career2.successfactors.eu/verify", False), ("https://career2.successfactors.eu:pw@evil.example/verify", False),
    ("https://evil.example\t@career2.successfactors.eu/verify", False), ("https://career2.successfactors.eu/ver\nify", False),
    (" https://career2.successfactors.eu/verify", False), ("https://career2.successfactors.eu/verify\x7f", False),
    ("http://career2.successfactors.eu/verify", False), ("https://successfactors.eu.evil.example/verify", False),
])
def test_only_the_sites_own_links_are_opened(url, ours):
    assert accounts._own_host(url, ("successfactors.eu",)) == ours
    mail = [("Verify your account", f'<a href="{url}">Verify your account</a>')]
    assert (accounts.read_verification(mail, ("successfactors.eu",), "link") is not None) <= ours


def test_a_kept_page_and_a_picture_do_not_have_the_password(page, tmp_path):
    page.goto(POSTING)
    page.set_content(f'''<body style="margin:0;background:#fff"><input id=a type=password value="{SECRET}" style="position:absolute;left:0;top:0;width:200px;height:40px">
        <input id=b name=password type=text value="{SECRET}" style="position:absolute;left:0;top:60px;width:200px;height:40px">
        <input id=c name=city value="Ann Arbor" style="position:absolute;left:0;top:120px;width:200px;height:40px"><script>var state = {{"pw": "{SECRET}"}}</script>''')
    source = accounts.page_source(page, (MAIL, SECRET))
    assert SECRET not in source and "Ann Arbor" in source and source.lower().startswith("<!doctype html>\n<html")
    assert page.locator("#a").input_value() == page.locator("#b").input_value() == SECRET  # the page itself is untouched
    accounts.keep_picture(page, accounts.Site("Acme", "x:acme"))
    (picture,) = (tmp_path / "registrations").iterdir()
    colours = page.evaluate("""async (png) => { const i = new Image(); i.src = png; await i.decode();
        const c = document.createElement('canvas'); c.width = i.width; c.height = i.height; const g = c.getContext('2d'); g.drawImage(i, 0, 0);
        return [20, 80, 140].map((y) => [...g.getImageData(180, y, 1, 1).data].slice(0, 3)); }""", "data:image/png;base64," + base64.b64encode(picture.read_bytes()).decode())
    assert colours[0] == colours[1] == [255, 0, 255] != colours[2]  # covered, also while shown as text


def test_workdays_password_box_error_does_not_quote_the_password(page, monkeypatch):
    page.goto(POSTING)
    page.set_content('''<input data-automation-id=email><input data-automation-id=password type=password readonly>
        <button data-automation-id=signInSubmitButton>Sign In</button>''')
    page.set_default_timeout(300)
    ctx = job(workday_auth_attempts=0, workday_signin_tried=False, workday_account_created=False, mailbox=None)
    with pytest.raises(forms.PlaywrightError, match="填不进去") as e:
        adapters.ADAPTERS["workday"].handle_auth(page, forms.snapshot(page, None), ctx)
    assert SECRET not in "".join(traceback.format_exception(e.value))


def test_the_narrowest_use_of_the_profile():
    """Its talent pool, or only the jobs applied for."""
    for own in ("exclusively for positions for which I am actively applying.", "Only recruiters managing jobs I apply to", "This application only",
                "Only L&P recruiters managing jobs I apply to (this section is not recommended and limits your chances of being considered for other L&P jobs)"):  # Leggett & Platt
        assert accounts.narrowest(own), own
    for wide in ("in addition for other suitable positions and inclusion in the BMW Group Talent Pool", "exclusively for positions for which I am applying and for the Talent Pool",
                 "not exclusively for positions for which I am actively applying, but also for the Talent Pool", "not only for the position I applied to, but also for other positions",
                 "Exclusively for positions within the Group, including those I have not applied for", "exclusively for positions I applied for and future openings", "Any recruiter worldwide",
                 "Any L&P recruiters worldwide (choosing this option is highly recommended by the company)", "Only recruiters managing jobs I apply to (and other jobs in the Group)",
                 "Only recruiters managing jobs I apply to, and future openings (not recommended)"):
        assert not accounts.narrowest(wide), wide


@pytest.mark.parametrize("known", [True, False])
def test_a_site_that_forgets_the_job_while_signing_in_is_led_back_to_it(page, acme, known):
    """Freeman: signed in, it stood on "Search for Openings", and "no application form" was the end."""
    acme.forgets = True
    if known:
        acme.users[MAIL] = SECRET
    go(page, job())
    assert acme.user == MAIL and page.url == SF and page.title().endswith("Intern (1)") and acme.applied == 0


@pytest.mark.parametrize("known", [True, False])
def test_an_employer_s_own_list_of_jobs_after_signing_in_leads_back_to_the_job(page, acme, known):
    """Belden: the account was made, careers.belden.com/search/?q= came up, and "no next or submit button" was the end."""
    acme.forgets = "https://jobs.acme.example/search/?q="
    if known:
        acme.users[MAIL] = SECRET
    go(page, job())
    assert acme.user == MAIL and page.url == SF and page.title().endswith("Intern (1)") and (acme.lists, acme.applied) == (1, 0)


def test_the_job_is_opened_again_only_once(page, acme):
    acme.forgets, acme.drops = "https://jobs.acme.example/search/?q=", True  # the account is made, signed out at once, and the next sign-in ends there too
    with pytest.raises(Failed, match="两次把人带回公司自己的岗位列表"):
        go(page, job())
    assert acme.lists == 2 and acme.applied == 0


HEADER = '''<form><a href="#top" id=head>Sign In</a><label for=u>Email</label><input id=u name=username><label for=p>%s</label><input id=p type=password name=pw>
  <button type=button id=below>%s</button></form>'''


@pytest.mark.parametrize("html, go", [
    (HEADER % ("Password", "Sign In"), "below"),
    (HEADER.replace("Sign In", "Register") % ("Choose password", "Create Account"), "below"),
    ("<form><button type=button id=only>Log in</button><label for=u>Email</label><input id=u><label for=p>Password</label><input id=p type=password></form>", "only"),  # none below it
    # Schneider: "Login" in the header, "Returning user" and "New user" under the boxes
    ("<form><a href='#' id=head>Login</a><p>Returning user</p><label for=u>Username</label><input id=u><label for=p>Password</label><input id=p type=password>"
     "<input type=button id=own value='Returning user'><a href='#'>Forgot your password?</a><input type=button id=new value='New user'></form>", "own"),
    ("<form><a href='#' id=tab>Returning user</a><label for=u>Username</label><input id=u><label for=p>Password</label><input id=p type=password>"
     "<input type=button id=own value='Log in'></form>", "own"),
])
def test_the_link_in_the_header_is_not_the_forms_own_button(page, html, go):
    """One form around the whole page. Its header's "Sign In" only opened the page again: "wrong password"."""
    page.set_content(html)
    page.evaluate(accounts._FORMS_JS)
    assert page.locator('[data-ja-acc="in-go"], [data-ja-acc="new-go"]').evaluate_all("es => es.map(e => e.id)") == [go]


def test_an_apply_button_under_a_chat_window_is_pressed_by_the_page_itself(page, acme):
    """The "Career Bot" lies over Apply, whose link leads to the search for jobs."""
    page.goto(POSTING)
    page.set_content('''<a href="https://jobs.acme.example/home" onclick="event.preventDefault(); document.title = 'the form'; document.body.insertAdjacentHTML('beforeend', '<input aria-label=Phone>')">Apply now</a>
      <iframe title="Career Bot" style="position:fixed;inset:0;width:100%;height:100%;opacity:.5" srcdoc="Hello!"></iframe>''')
    snap = forms.snapshot(page, None)
    SuccessFactors()._press(page, next(b for b in snap.buttons if b["text"] == "Apply now"), snap, forms.snapshot, set())
    assert page.title() == "the form" and page.url == POSTING
