"""Dayforce's own account, one for all its employers. Local copies of its pages: the buttons and the
box for the terms are drawn inside web components."""
import json
from types import SimpleNamespace

import pytest
from jobagent import config
from jobagent.apply import accounts, adapters, forms
from playwright.sync_api import sync_playwright

MAIL, SECRET = "alex.rivera@example.com", "Tr1cky-Passw0rd"
JOB, IDENTITY = "https://jobs.dayforcehcm.com/en-US/acme/CANDIDATEPORTAL/jobs/7/apply", "https://dfid.dayforcehcm.com/globalidentity/account/"
PARTS = """<script>customElements.define('evr-button', class extends HTMLElement { connectedCallback() {
  this.attachShadow({mode: 'open'}).innerHTML = `<button type=button>${this.getAttribute('label')}</button>`;
  this.addEventListener('click', () => window.pressed(this.getAttribute('label'))); } });
customElements.define('evr-checkbox', class extends HTMLElement { connectedCallback() {
  this.attachShadow({mode: 'open'}).innerHTML = `<input type=checkbox aria-label="${this.getAttribute('arialabelcheckbox')}">`; } });</script>"""
CHOOSE = f'<p>Already Have an Account?</p><a href="{IDENTITY}login">Sign In</a><p>Don\'t have an account?</p><a href="{IDENTITY}register">Create one now.</a>'
SIGNIN = f"""{PARTS}<h1>Sign In</h1><p id=no></p><form><label for=email>Email</label><input id=email><label for=password>Password</label><input id=password type=password>
  <evr-button label="Sign In" type=submit></evr-button></form><a href="{IDENTITY}register">Create one now.</a>
  <script>window.pressed = () => fetch('/in', {{method: 'POST', body: JSON.stringify([email.value, password.value])}}).then((r) => r.text()).then((t) => t ? location.href = t : no.textContent = 'The email or password is incorrect.')</script>"""
REGISTER = PARTS + """<h1>Create Account</h1><p id=no></p><form><label for=firstName>First Name</label><input id=firstName required><label for=lastName>Last Name</label><input id=lastName required>
  <label for=emailAddress>Email</label><input id=emailAddress required><label for=confirmEmailAddress>Confirm Email</label><input id=confirmEmailAddress required>
  <label for=password>Password</label><input id=password type=password required><label for=confirmPassword>Confirm Password</label><input id=confirmPassword type=password required>
  <evr-checkbox arialabelcheckbox="I agree to Dayforce's Global Privacy Statement and Terms of Use"></evr-checkbox><evr-button label="Next"></evr-button></form>
  <script>window.pressed = () => { if (!document.querySelector('evr-checkbox').shadowRoot.querySelector('input').checked) { no.textContent = 'Agree first'; return; }
    fetch('/new', {method: 'POST', body: JSON.stringify([...document.querySelectorAll('input')].map((e) => e.value))}).then((r) => r.text()).then((t) => location.href = t); }</script>"""


@pytest.fixture
def dayforce(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(accounts, "_locks", {})
    allowed = config.settings()
    monkeypatch.setattr(config, "settings", lambda: {**allowed, "applying": {**allowed["applying"], "dayforce_account": True}})
    site = SimpleNamespace(users={}, sent=[], signed_in=False)

    def answer(route):
        path, body = route.request.url.split(".com", 1)[1], route.request.post_data
        if body:
            data = json.loads(body)
            site.sent.append((path, data))
            if path == "/new":
                site.users[data[2]] = data[4]
            site.signed_in = path == "/new" or site.users.get(data[0]) == data[1]
            return route.fulfill(content_type="text/plain", body=JOB if site.signed_in else "")
        page = SIGNIN if path.endswith("login") else REGISTER if path.endswith("register") else "<label for=x>Phone</label><input id=x><button>Submit</button>" if site.signed_in else CHOOSE
        route.fulfill(content_type="text/html; charset=utf-8", body=f"<title>t</title><body>{page}</body>")
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        context = browser.new_context()
        context.route("**/*", answer)
        site.page = context.new_page()
        site.page.set_default_timeout(3000)
        wait = site.page.wait_for_timeout
        site.page.wait_for_timeout = lambda ms: wait(min(ms, 60))
        yield site
        browser.close()


def go(site, **kw):
    ctx = SimpleNamespace(**{"mode": "dry_run", "accounts_in_dry_run": True, "credentials": (MAIL, SECRET), "profile": config.profile(), "headed": False,
                             "row": {"id": "j1", "company": "Acme", "url": JOB}, "qa": [], "guest_tried": False, **kw})
    site.page.goto(JOB)
    for _ in range(8):
        if not adapters.Dayforce().handle_auth(site.page, forms.snapshot(site.page, None), ctx):
            return ctx
    raise AssertionError("sign-in never ended")


def test_the_one_account_is_made_once_and_then_signed_in_to(dayforce):
    ctx = go(dayforce)
    assert dayforce.page.url == JOB and dayforce.page.locator("text=Submit").count() == 1
    assert [p for p, _ in dayforce.sent] == ["/in", "/new"]
    assert dayforce.sent[1][1] == ["Alex", "Rivera", MAIL, MAIL, SECRET, SECRET]
    assert [q["basis"] for q in ctx.qa] == ["account"] and "Terms of Use" in ctx.qa[0]["label"]
    assert list(json.loads((config.DATA_DIR / "accounts.json").read_text())) == ["dayforce"]
    dayforce.signed_in = False
    go(dayforce, row={"id": "j2", "company": "Other", "url": JOB})
    assert [p for p, _ in dayforce.sent] == ["/in", "/new", "/in"]


def test_a_dry_run_that_may_not_make_accounts_stops_before_signing_in(dayforce):
    with pytest.raises(adapters.Blocked, match="登录/注册页"):
        go(dayforce, accounts_in_dry_run=False)
    assert not dayforce.sent


def test_a_form_for_guests_is_left_as_it_is(dayforce):
    dayforce.signed_in = True
    go(dayforce)
    assert not dayforce.sent


def test_another_employers_advert_box_is_left_alone(dayforce, monkeypatch):
    page = REGISTER.replace("I agree to Dayforce's Global Privacy Statement and Terms of Use", "Send me marketing e-mails and job alerts").replace(
        "if (!document.querySelector('evr-checkbox').shadowRoot.querySelector('input').checked)", "if (document.querySelector('evr-checkbox').shadowRoot.querySelector('input').checked)")
    monkeypatch.setitem(globals(), "REGISTER", page)
    assert not go(dayforce).qa and dayforce.sent[-1][0] == "/new"


def test_the_terms_stay_ticked_when_the_second_password_is_tried(dayforce, monkeypatch):
    monkeypatch.setattr(accounts, "backup_password", lambda: "An0ther-Longer-Pass!")
    monkeypatch.setitem(globals(), "REGISTER", REGISTER.replace("fetch('/new'", "if (document.getElementById('password').value.length < 18) "
                        "{ no.className = 'error'; no.setAttribute('role', 'alert'); no.textContent = 'Password must be at least 18 characters'; return; } fetch('/new'"))
    go(dayforce)
    assert dayforce.sent[-1][0] == "/new"


def test_a_registration_with_a_second_step_is_not_an_account_yet(dayforce, monkeypatch):
    """Its button says "Next". Written down as made, the one account for all employers would shut out every one of them."""
    start = REGISTER.index("fetch('/new'")
    page = REGISTER[:start] + "document.querySelector('form').innerHTML = '<label for=phone>Mobile Phone</label><input id=phone required>'; }</script>"
    monkeypatch.setitem(globals(), "REGISTER", page)
    with pytest.raises(adapters.Blocked, match="没见过的一步"):
        go(dayforce)
    assert not (config.DATA_DIR / "accounts.json").exists() and dayforce.page.locator("#phone").input_value() == ""


def test_pictures_after_the_click_stop_it(dayforce, monkeypatch):
    """The real page has the reCAPTCHA badge."""
    monkeypatch.setitem(globals(), "REGISTER", REGISTER.replace("window.pressed = () => {", "window.pressed = () => { const f = document.createElement('iframe'); "
                        "f.src = 'https://www.google.com/recaptcha/api2/bframe?x'; f.width = 400; f.height = 580; document.body.append(f); return;"))
    with pytest.raises(adapters.Blocked, match="人机验证"):
        go(dayforce)
    assert not (config.DATA_DIR / "accounts.json").exists()


@pytest.mark.parametrize("host", ["dfid.dayforcehcm.com.example.com", "example.com/dfid.dayforcehcm.com"])
def test_the_password_goes_to_dayforce_only(dayforce, monkeypatch, host):
    typed = []
    dayforce.page.expose_function("heard", lambda said: typed.append(said))
    dayforce.page.add_init_script("addEventListener('input', (e) => window.heard(e.target.value), true)")
    monkeypatch.setitem(globals(), "CHOOSE", CHOOSE.replace(f"{IDENTITY}login", f"https://{host}/login"))
    with pytest.raises(adapters.Blocked):
        go(dayforce)
    assert not dayforce.sent and not typed


def test_no_account_is_made_until_the_person_allows_it(dayforce, monkeypatch):
    """The terms of use hold the applicant liable for others' claims. An account that is there already is used."""
    allowed = config.settings()
    monkeypatch.setattr(config, "settings", lambda: {**allowed, "applying": {k: v for k, v in allowed["applying"].items() if k != "dayforce_account"}})
    with pytest.raises(adapters.Blocked, match="赔偿条款"):
        go(dayforce)
    assert not dayforce.sent and not (config.DATA_DIR / "accounts.json").exists()
    dayforce.users[MAIL] = SECRET
    accounts.remember(accounts.Site("Dayforce", "dayforce", ("dayforcehcm.com",)), MAIL, "本人注册")
    go(dayforce)
    assert [p for p, _ in dayforce.sent] == ["/in"]


@pytest.mark.parametrize("late", [0, 700])
@pytest.mark.parametrize("allowed", [True, None])
def test_where_no_account_is_needed_none_is_made(dayforce, monkeypatch, allowed, late):
    """The employers applied to so far offer it on the same page: nothing to sign in to, nothing to agree to."""
    have = config.settings()
    monkeypatch.setattr(config, "settings", lambda: {**have, "applying": {**have["applying"], "dayforce_account": allowed}})
    dayforce.page.wait_for_timeout = lambda ms, wait=type(dayforce.page).wait_for_timeout: wait(dayforce.page, min(ms, 1500))
    monkeypatch.setitem(globals(), "CHOOSE", CHOOSE + f"""<div id=third></div><script>setTimeout(() => {{ third.innerHTML = '<button>Apply Without an Account</button>';
      third.firstChild.onclick = () => document.body.innerHTML = '<label for=x>Phone</label><input id=x><button>Submit</button>'; }}, {late})</script>""")
    go(dayforce)
    assert not dayforce.sent and dayforce.page.locator("#x").count() == 1 and not (config.DATA_DIR / "accounts.json").exists()


@pytest.mark.parametrize("said", ["false", "不同意", 1, None])
def test_only_a_plain_true_is_a_yes(dayforce, monkeypatch, said):
    have = config.settings()
    monkeypatch.setattr(config, "settings", lambda: {**have, "applying": {**have["applying"], "dayforce_account": said}})
    with pytest.raises(adapters.Blocked, match="赔偿条款"):
        go(dayforce)
    assert not dayforce.sent


def test_an_account_whose_password_fails_is_not_made_again(dayforce, monkeypatch):
    have = config.settings()
    monkeypatch.setattr(config, "settings", lambda: {**have, "applying": {**have["applying"], "dayforce_account": False}})
    accounts.remember(accounts.Site("Dayforce", "dayforce", ("dayforcehcm.com",)), MAIL, "本人注册")
    with pytest.raises(adapters.Blocked, match="忘记密码"):
        go(dayforce)
    assert [p for p, _ in dayforce.sent] == ["/in"]
