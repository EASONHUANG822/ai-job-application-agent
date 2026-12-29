"""Getting in at UKG, Taleo, Avature and ADP. Chromium sees only these local pages, never the sites themselves."""
import json
import shutil
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import accounts, adapters, forms, runner
from jobagent.apply import ats_adp, ats_avature, ats_taleo, ats_ukg

ADDRESS, PASSWORD, TEMPORARY = "alex.rivera@example.com", "Correct-Horse-9", "tmp-Secret-77"
UKG_JOB = "https://recruiting.ultipro.com/ACM1001ACME/JobBoard/1/OpportunityDetail?opportunityId=2"
UKG_IN = "https://signin-us.ultipro.com/u/login"
UKG_NEW = "https://signin-us.ultipro.com/u/signup"
UKG_LAST = "https://recruiting.ultipro.com/AuthCode/Register?x=1"
TALEO_JOB = "https://acme.taleo.net/careersection/2/jobapply.ftl?job=1"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        instance = p.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture
def site(browser, monkeypatch):
    """`site.run(adapter, url, pages)`: pages are {address without its query: html}. Returns "form" or what it stopped at."""
    accounts._path().unlink(missing_ok=True)
    shutil.rmtree(config.DATA_DIR / "registrations", ignore_errors=True)  # DATA_DIR is the tests' own (conftest)
    monkeypatch.setattr(accounts, "_mailbox", lambda ctx: SimpleNamespace(address=ADDRESS))
    called = []
    monkeypatch.setattr(runner, "_call_person", lambda page, what: called.append(what))
    page = browser.new_page()
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 30))

    def context(url, headed=False, allowed=True):
        row = {"id": "job1", "company": "Acme Commonwealth", "url": url, "ats": "other"}
        return SimpleNamespace(mode="dry_run", accounts_in_dry_run=allowed, credentials=(ADDRESS, PASSWORD), profile=config.profile(), row=row,
                               headed=headed, qa=[], mailbox=None, guest_tried=False, workday_auth_attempts=0, workday_signin_tried=False)

    def run(url, pages, **kw):
        def answer(route):
            path = route.request.url.split("?")[0]
            route.fulfill(content_type="text/html", body=pages.get(path, "<h1>not in this test</h1>"))
        page.unroute_all()
        page.route("**/*", answer)
        adapter, ctx = adapters.adapter_for("other", url), context(url, **kw)
        page.goto(url)
        try:
            for _ in range(10):
                if not adapter.handle_auth(page, forms.snapshot(page, adapter.root), ctx):
                    return "form", ctx
        except adapters.Blocked as e:
            return str(e), ctx
        return "went round in circles", ctx
    yield SimpleNamespace(page=page, run=run, called=called, saved=lambda: accounts.accounts())
    page.close()
    accounts._path().unlink(missing_ok=True)


def pictures(name):
    return list((config.DATA_DIR / "registrations").glob(f"*-{name}.png"))


def go(url):
    return f"location.href='{url}'"


# ------------------------------------------------------------------ which adapter

@pytest.mark.parametrize("url,cls", [
    (UKG_JOB, ats_ukg.UKG), ("https://recruiting2.ultipro.ca/MAS5000MSTR/JobBoard/1", ats_ukg.UKG), ("https://acme.rec.pro.ukg.net/x", ats_ukg.UKG),
    (TALEO_JOB, ats_taleo.Taleo), ("https://careers.twosigma.com/careers/JobDetail/1", ats_avature.Avature),
    ("https://myjobs.adp.com/acme/cx/job-details?reqId=1", ats_adp.ADP),
    ("https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html?cid=1&jobId=2", ats_adp.ADP),
    ("https://phf.tbe.taleo.net/phf02/ats/careers/v2/viewRequisition?org=ACME", adapters.Adapter),
    ("https://nottaleo.net/careersection/1", adapters.Adapter), ("https://acme.avature.net/careers/1", ats_avature.Avature)])
def test_system_is_recognised_by_its_address(url, cls):
    assert type(adapters.adapter_for("other", url)) is cls


def test_a_system_with_its_own_name_keeps_its_adapter():
    assert adapters.adapter_for("workday", TALEO_JOB) is adapters.ADAPTERS["workday"]


@pytest.mark.parametrize("text", ["NEXTchevron_right", "Next chevron_right", "keyboard_arrow_left Next", "Next →", "NEXT \u1433"])
def test_icon_words_are_not_part_of_the_caption(text):
    assert adapters.caption({"text": text}).lower() == "next"


# ------------------------------------------------------------------ UKG

LOGIN = """<form onsubmit="return false"><h1>Sign in</h1><label>Email<input name="username" type="email"></label>
<label>Password<input name="password" type="password"></label><p id="e"></p><button type="button" onclick="%s">Sign in</button>
<a href="https://signin-us.ultipro.com/u/signup">Sign up</a></form>"""
WRONG = "document.getElementById('e').innerText='Wrong email or password'"
SIGNUP = """<form onsubmit="return false"><h1>Sign up</h1><label>Email<input name="email" type="email"></label>
<label>Password<input name="password" type="password" autocomplete="new-password"></label>
<button type="button" onclick="%s">Continue</button></form>""" % go(UKG_LAST)
LAST = """<h1>Almost there!</h1>
<div data-automation="registrationDetails-firstName-input"><input></div><div data-automation="registrationDetails-lastName-input"><input></div>
<div data-automation="registrationDetails-phoneNumber-input"><input></div>
<div role="checkbox" aria-checked="true" data-automation="registrationDetails-candidateMatch-checkbox" onclick="flip(this)">Score me with AI</div>
<div role="checkbox" aria-checked="true" data-automation="registrationDetails-sms-checkbox" onclick="flip(this)">Text me</div>
<div role="checkbox" aria-checked="false" data-automation="registrationDetails-privacy-checkbox" onclick="flip(this)">I accept</div>
<input type="hidden" name="cf-turnstile-response" value="%s">
<button data-automation="registrationDetails-submit-button" onclick="save()">Create account</button>
<script>const typed = {}; document.querySelectorAll('div input').forEach((i, n) => { typed[n] = ''; i.addEventListener('keydown', (e) => { if (e.key.length === 1) typed[n] += e.key }) });
function flip(e){e.setAttribute('aria-checked', String(e.getAttribute('aria-checked') !== 'true'))}
function save(){ const v = Object.values(typed), t = [...document.querySelectorAll('[role=checkbox]')].map(e => e.getAttribute('aria-checked'));
  sessionStorage.setItem('sent', JSON.stringify([...v, ...t])); location.href = 'https://recruiting.ultipro.com/form' }</script>"""
FORM = '<label>First Name<input></label>'


def ukg(token="", signin=WRONG):
    return {UKG_JOB.split("?")[0]: LOGIN % signin, UKG_IN: LOGIN % signin, UKG_NEW: SIGNUP, UKG_LAST.split("?")[0]: LAST % token,
            "https://recruiting.ultipro.com/form": FORM}


def test_ukg_without_a_window_does_not_start_an_account_nobody_can_finish(site):
    said, _ = site.run(UKG_JOB, ukg())
    assert "人机验证" in said and "register.py --headed job1" in said
    assert "signup" not in site.page.url and not site.saved() and not site.called


def test_ukg_with_a_window_leaves_the_human_check_to_the_person(site, monkeypatch):
    def person(page, what):
        site.called.append(what)
        page.evaluate("document.querySelector('[name=cf-turnstile-response]').value = 'ticked by the person'")
    monkeypatch.setattr(runner, "_call_person", person)
    said, ctx = site.run(UKG_JOB, ukg(), headed=True)
    assert said == "form" and len(site.called) == 1
    sent = json.loads(site.page.evaluate("sessionStorage.getItem('sent')"))
    assert sent == ["Alex", "Rivera", "5550100199", "false", "false", "true"]  # typed; no AI scoring or text messages; the policy accepted
    assert list(site.saved()) == ["ukg:acm1001acme"]
    assert any("Privacy Policy" in q["label"] for q in ctx.qa)
    assert len(pictures("ukg_acm1001acme")) == 2  # the address and password; the last page, before the person is called


def test_ukg_never_presses_create_account_before_the_human_check(site, monkeypatch):
    monkeypatch.setattr(runner, "PERSON_WAIT", 1)
    said, _ = site.run(UKG_JOB, ukg(), headed=True)
    assert "没有点人机验证" in said and site.page.url == UKG_LAST and not site.saved()


def test_ukg_signs_in_where_the_account_exists(site):
    said, _ = site.run(UKG_JOB, ukg(signin=go("https://recruiting.ultipro.com/form")))
    assert said == "form" and list(site.saved()) == ["ukg:acm1001acme"]


def test_ukg_accounts_are_kept_per_employer():
    other = "https://recruiting2.ultipro.ca/MAS5000MSTR/JobBoard/9/OpportunityDetail"
    assert ats_ukg.site(UKG_JOB).key != ats_ukg.site(other).key


# ------------------------------------------------------------------ Taleo

T = "https://acme.taleo.net/careersection/"
AGREE = f"<h1>Privacy Agreement</h1><p>Read the Privacy Agreement.</p><button onclick=\"{go(T + 'login')}\">I Accept</button>"
T_LOGIN = """<h1>Login</h1><label>User Name<input type="text" id="u"></label><label>Password<input type="password" id="p"></label><p id="e"></p>
<button onclick="if (document.getElementById('p').value === '%s') { location.href = '%s' } else { document.getElementById('e').innerText = 'You have entered an invalid user name or password' }">Login</button>
<button onclick="location.href='%s'">New User</button>"""
T_NEW = f"""<h1>New User Registration</h1><label>User Name<input type="text"></label><label>Email Address<input type="text"></label>
<label>Re-enter Email Address<input type="text"></label>
<button onclick="sessionStorage.setItem('new', [...document.querySelectorAll('input')].map(i => i.value).join()); {go(T + 'made')}">Register</button>"""
T_CHANGE = f"""<h1>Change Password</h1><label>Old<input type="password"></label><label>New<input type="password"></label><label>Again<input type="password"></label>
<button onclick="const v = [...document.querySelectorAll('input')].map(i => i.value); sessionStorage.setItem('ok', v[0] === '{TEMPORARY}' && v[1] === '{PASSWORD}' && v[2] === '{PASSWORD}'); {go(T + 'after')}">OK</button>"""
QUESTIONS = """<h1>Security Questions</h1><p>You must type a security question and its answer.</p>
<label>Question 1<input type="text"></label><label>Answer 1<input type="password"></label><label>Answer 2<input type="password"></label><button>OK</button>"""


def taleo(password=PASSWORD, inside=T + "form", after=FORM):
    return {TALEO_JOB.split("?")[0]: AGREE, T + "login": T_LOGIN % (password, inside, T + "new"), T + "new": T_NEW,
            T + "made": "<p>Your account has been created. Check your inbox to validate your email.</p>",
            T + "change": T_CHANGE, T + "after": after, T + "form": FORM, T + "changeQuestionsAnswers.jsf": QUESTIONS}


def mail(monkeypatch, body):
    asked = []
    monkeypatch.setattr(accounts, "_site_mail", lambda box, since, domains, words: asked.append((since, domains)) or [("Your account", body)])
    return asked


def test_taleo_new_user_with_the_mailed_password_then_ours(site, monkeypatch, caplog):
    caplog.set_level("INFO")
    asked = mail(monkeypatch, f"<p>Temporary password: {TEMPORARY}</p><a href='https://acme.taleo.net/'>Log in</a>")
    said, ctx = site.run(TALEO_JOB, taleo(TEMPORARY, T + "change"))
    assert said == "form"
    assert site.page.evaluate("sessionStorage.getItem('new')") == ",".join([ADDRESS] * 3)
    assert site.page.evaluate("sessionStorage.getItem('ok')") == "true"
    assert list(site.saved()) == ["taleo:acme"]
    assert asked and asked[0][1] == ("taleo.net",)
    assert any("Privacy Agreement" in q["label"] for q in ctx.qa)
    everything = caplog.text + json.dumps(site.saved()) + repr(ctx.qa)
    assert PASSWORD not in everything and TEMPORARY not in everything
    assert len(pictures("taleo_acme")) == 1  # the registration page as it was before the click


@pytest.mark.parametrize("twice", ["Re-enter Email Address", "Re-enter Password"])
def test_taleo_registration_that_sets_the_password_itself(site, twice):
    """HDR asks for the address twice, D.R. Horton and Zions only for the password twice: no temporary one comes by email."""
    page_ = f"""<h1>New User Registration</h1><label>User Name<input type="text"></label><label>Password<input type="password"></label><label>Re-enter Password<input type="password"></label>
<label>Email Address<input type="text"></label>{'<label>Re-enter Email Address<input type="text"></label>' if 'Email' in twice else ''}
<button onclick="sessionStorage.setItem('new', [...document.querySelectorAll('input')].map(i => i.value).join()); {go(T + 'form')}">Register</button>"""
    said, _ = site.run(TALEO_JOB, {**taleo("another"), T + "new": page_})
    assert said == "form" and list(site.saved()) == ["taleo:acme"]
    want = [ADDRESS, PASSWORD, PASSWORD, ADDRESS] + [ADDRESS] * ("Email" in twice)
    assert site.page.evaluate("sessionStorage.getItem('new')") == ",".join(want)
    page_ = page_.replace(go(T + "form"), "document.body.insertAdjacentHTML('beforeend', '<div role=alert>That user name is taken</div>')")
    accounts._path().unlink()
    said, _ = site.run(TALEO_JOB, {**taleo("another"), T + "new": page_})
    assert "没有注册成功" in said and PASSWORD not in said and not site.saved()


def test_taleo_signs_in_first_when_there_is_an_account(site):
    said, _ = site.run(TALEO_JOB, taleo())
    assert said == "form" and site.page.evaluate("sessionStorage.getItem('new')") is None and list(site.saved()) == ["taleo:acme"]


@pytest.mark.parametrize("first_time", [True, False])
def test_taleo_security_questions_are_the_persons(site, monkeypatch, first_time):
    mail(monkeypatch, f"<p>Temporary password: {TEMPORARY}</p> https://acme.taleo.net/")
    questions = T + "changeQuestionsAnswers.jsf"
    pages = taleo(TEMPORARY, T + "change", QUESTIONS) if first_time else taleo(PASSWORD, questions)
    if not first_time:
        accounts.remember(ats_taleo.site(TALEO_JOB), ADDRESS, "程序注册")
    said, _ = site.run(TALEO_JOB, pages)
    assert "密保问题" in said and "忘记密码" not in said
    assert site.page.evaluate("[...document.querySelectorAll('input')].every(i => !i.value)")


def test_taleo_does_not_take_a_password_from_someone_elses_email(site, monkeypatch):
    mail(monkeypatch, f"<p>Temporary password: {TEMPORARY}</p> https://taleo.example.org/")
    monkeypatch.setattr(accounts, "MAIL_WAIT", 0.2)
    said, _ = site.run(TALEO_JOB, taleo(TEMPORARY, T + "change"))
    assert "临时密码邮件" in said


def test_taleo_accepts_nothing_in_a_plain_dry_run(site):
    said, ctx = site.run(TALEO_JOB, taleo(), allowed=False)
    assert "试运行" in said and site.page.url == TALEO_JOB and not ctx.qa


# ------------------------------------------------------------------ Avature, ADP

A = "https://careers.twosigma.com/careers/"
A_LOGIN = """<form onsubmit="return false"><label>Email<input type="email"></label><label>Password<input type="password"></label><p id="e"></p>
<button type="button" onclick="%s">Login</button><a href="https://careers.twosigma.com/careers/Register">Create profile</a></form>"""
A_NEW = f"""<form onsubmit="return false"><h2>Register</h2>{''.join(f'<label>{x}<input required></label>' for x in ('First Name', 'Last Name', 'Email', 'Phone'))}
<label>Password<input type="password" required></label><label>Confirm Password<input type="password" required></label>
<button type="button">Previous</button><button type="button" onclick="sessionStorage.setItem('new', [...document.querySelectorAll('input')].slice(0, 4).map(i => i.value).join()); {go(A + 'ApplicationMethods')}">Next</button></form>"""


def test_avature_registers_after_the_sign_in_fails(site):
    said, _ = site.run(A + "Login?jobId=1", {A + "Login": A_LOGIN % WRONG, A + "Register": A_NEW, A + "ApplicationMethods": FORM})
    assert said == "form" and site.page.evaluate("sessionStorage.getItem('new')") == f"Alex,Rivera,{ADDRESS},5550100199"
    assert list(site.saved()) == ["avature:careers.twosigma.com"]


def test_avature_does_not_register_twice(site):
    said, _ = site.run(A + "Login?jobId=1", {A + "Login": A_LOGIN % go(A + "ApplicationForm"), A + "Register": A_NEW, A + "ApplicationForm": FORM})
    assert said == "form" and site.page.evaluate("sessionStorage.getItem('new')") is None


K = "https://acme.avature.net/en_US/careers/"
K_LOGIN = """<form onsubmit="return false"><label>Username<input type="text" name="username"></label><label>Password<input type="password"></label><p id="e"></p>
<button type="button" onclick="%s">Log in</button></form><h2>First time applicant</h2><a href="https://acme.avature.net/en_US/careers/ApplicationMethods?jobId=1">Create an account</a>
<h2>Employee Sign In</h2><a href="https://acme.avature.net/internalcareers">Sign in</a>"""
K_START = '<form id="manualRegisterMethodsForm"><label>From Device<input type="file" required></label></form>'


def test_avature_account_made_with_the_application_starts_after_the_sign_in_fails(site):
    said, _ = site.run(K + "Login?jobId=1", {K + "Login": K_LOGIN % WRONG, K + "ApplicationMethods": K_START})
    assert said == "form" and site.page.url == K + "ApplicationMethods?jobId=1"
    assert not site.saved()  # nothing was registered yet


def test_avature_signs_in_where_the_account_exists_already(site):
    said, _ = site.run(K + "Login?jobId=1", {K + "Login": K_LOGIN % go(K + "ApplicationForm"), K + "ApplicationForm": FORM})
    assert said == "form" and site.page.url == K + "ApplicationForm" and list(site.saved()) == ["avature:acme.avature.net"]


def test_avature_known_account_with_another_password_is_the_persons(site):
    accounts.remember(ats_avature.site(K), ADDRESS, "程序注册")
    said, _ = site.run(K + "Login?jobId=1", {K + "Login": K_LOGIN % WRONG, K + "ApplicationMethods": K_START})
    assert "忘记密码" in said and "ApplicationMethods" not in site.page.url


def test_avature_password_boxes_in_the_application_are_not_a_registration_page(site):
    form = """<form onsubmit="return false"><label>First Name<input></label><label>Password<input type="password"></label><label>Confirm Password<input type="password"></label>
    <button type="button" onclick="sessionStorage.setItem('sent', '1')">Submit</button></form>"""
    said, _ = site.run(K + "ApplicationForm?jobId=1", {K + "ApplicationForm": form})
    assert said == "form" and site.page.evaluate("sessionStorage.getItem('sent')") is None  # ats_avature_form fills them with the rest


def test_avature_sign_in_box_beside_the_ways_to_apply_is_not_needed(site):
    beside = """<form><h2>Log In</h2><label>Email Address<input></label><label>Password<input type="password"></label>
    <button type="button" onclick="sessionStorage.setItem('sent', '1')">Log in</button></form>"""  # An employer
    said, _ = site.run(K + "ApplicationMethods?jobId=1", {K + "ApplicationMethods": beside + K_START})
    assert said == "form" and site.page.evaluate("sessionStorage.getItem('sent')") is None and not site.saved()


def test_avature_without_a_sign_in_is_left_alone(site):
    assert site.run(K + "ApplicationMethods?jobId=1", {K + "ApplicationMethods": K_START})[0] == "form"


def test_adp_sign_in_is_the_persons(site):
    url = "https://myjobs.adp.com/acme/auth"
    said, _ = site.run(url, {url: '<label>Email<input type="email"></label><button>Continue</button><button>Use phone number</button>'})
    assert "一次性验证码" in said and site.page.evaluate("document.querySelector('input').value") == ""
    job = "https://myjobs.adp.com/acme/cx/job-details"
    assert site.run(job, {job: "<h1>Internship</h1>"})[0] == "form"


ADP_JOBS = ("https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html", "https://myjobs.adp.com/acme/cx/job-details")
ADP_APPLY = """<h1>Data Intern</h1><p>Summer 2027</p><button id="recruitment_jobDescription_candidateApply" onclick="sent()">Apply</button>
<sdf-button role="button" onclick="sent()">Apply</sdf-button><script>function sent() { document.title = 'SENT' }</script>"""


def _open(site, url, pages):
    """What opening this job ends with, and the page's title: ADP's Apply would set it to SENT."""
    page, row = site.page, {"id": "job1", "company": "Acme", "url": url, "ats": "other"}
    page.unroute_all()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=pages.get(r.request.url.split("?")[0], "")))
    ctx = SimpleNamespace(posting="", profile=config.profile(), row=row, qa=[])
    with pytest.raises((adapters.Blocked, adapters.Skip)) as stop:
        adapters.adapter_for("other", url).open(page, row, ctx, forms.snapshot)
    return stop, page.title(), ctx


@pytest.mark.parametrize("url", ADP_JOBS)
def test_apply_is_never_clicked_at_adp(site, url):
    # at myjobs.adp.com the click is the application itself, in a dry run too
    stop, title, ctx = _open(site, url + "?cid=1&jobId=2", {url: ADP_APPLY})
    assert stop.type is adapters.Blocked and "自己投" in str(stop.value) and title != "SENT"
    assert "Summer 2027" in ctx.posting


@pytest.mark.parametrize("url", ADP_JOBS)
def test_apply_is_never_clicked_when_an_employers_page_leads_to_adp(site, url):
    own = "https://careers.acme.com/jobs/7"
    stop, title, _ = _open(site, own, {own: f'<h1>Data Intern</h1><a href="{url}?cid=1">Apply Now</a>', url: ADP_APPLY})
    assert stop.type is adapters.Blocked and "自己投" in str(stop.value) and title != "SENT"
    assert site.page.url.startswith(url)


def test_a_closed_posting_at_adp_is_skipped(site):
    # An employer; OceanFirst's sentence can also be a passing fault, so that one is left for the applicant to look at
    stop, _, _ = _open(site, ADP_JOBS[0], {ADP_JOBS[0]: "<p>We are no longer accepting applications for this position.</p>"})
    assert stop.type is adapters.Skip
    stop, _, _ = _open(site, ADP_JOBS[1], {ADP_JOBS[1]: "<p>Problem with the service. Please try again after sometime</p>"})
    assert stop.type is adapters.Blocked and "多半已经关闭" in str(stop.value)


# ------------------------------------------------------------------ reading a page that is not there yet

def test_a_page_without_a_body_is_read_again(site):
    site.page.set_content(FORM)
    real, tries = site.page.evaluate, []

    def evaluate(js, root=None):
        tries.append(1)
        if len(tries) == 1:
            raise forms.PlaywrightError("Page.evaluate: TypeError: Cannot read properties of null (reading 'querySelectorAll')")
        return real(js, root)
    page = SimpleNamespace(evaluate=evaluate, wait_for_timeout=lambda ms: None)
    assert [f["label"] for f in forms.snapshot(page).fields] == ["First Name"] and len(tries) == 2
