"""An employer's sign-in and registration (ats_tiktok.py) on local pages drawn like lifeattiktok.com: buttons outside
the form, the assistant's introduction over the page, a puzzle after "Create". Nothing outside can be reached."""
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from jobagent import config, rules
from jobagent.apply import accounts, forms, runner
from jobagent.apply.adapters import Blocked, adapter_for
from jobagent.apply.ats_tiktok import TikTok
from playwright.sync_api import sync_playwright

MAIL, SECRET, POSTING = "alex.rivera@example.com", "Tr1cky-Passw0rd", "https://lifeattiktok.com/search/7715247750312544517"
FORM = "/resume/7715247750312544517/apply"
COVER = ('<div class="hire-ai-assistant-guide-tt-mask" style="position:fixed;inset:0;z-index:9"><p>Explore roles</p><button>Try Now</button>'
         '<button onclick="this.parentElement.remove()">Maybe Later</button></div>')
SEND = "<script>function send(to){const f=document.createElement('form');f.method='post';f.action=to;for(const i of ['email','password']){const x=document.createElement('input');x.name=i;x.value=document.getElementById(i).value;f.append(x)}document.body.append(f);f.submit()}</script>"
PUZZLE = '<div role=dialog class=captcha_verify_container style="position:fixed;inset:0;z-index:8">Select 2 objects that are the same shape:<button id=done onclick="this.parentElement.remove();send(\'/createaccount\')">Confirm</button></div>'


class Fake:
    def __init__(self):
        self.users, self.sent, self.user, self.puzzle, self.terms = {}, [], "", False, "I have read and agree to the User Agreement and Candidate Privacy Policy"

    def boxes(self, word):
        return f'<form><input id=email placeholder="{word} email"><input id=password type=password autocomplete=new-password placeholder="{word} password"></form>'

    def page(self, path, error=""):
        if path == "/login":
            return (f'<title>Sign in</title><a href="/login">Sign in</a><div><p>{error}</p><div>{self.boxes("Your")}<button type=button onclick="if(document.getElementById(\'c\').checked)send(\'/login\')">Sign in</button>'
                    f'Need an email account? <a href="/createaccount">Create account</a></div><div><span><input type=checkbox id=c></span><span>{self.terms}</span></div></div>')
        if path == "/createaccount":
            click = "document.getElementById('p').hidden=false" if self.puzzle else "send('/createaccount')"
            return f'<title>Create Account</title><a href="/login">Sign in</a><div><h1>Create Account</h1>{self.boxes("Enter your")}<button type=button onclick="{click}">Create</button></div><div id=p hidden>{PUZZLE}</div>'
        return '<title>Apply</title><label for=n>Name</label><input id=n><button>Submit</button>'

    def handle(self, route):
        u, data = urlsplit(route.request.url), {k: v[0] for k, v in parse_qs(route.request.post_data or "").items()}
        path, error, to = u.path, "", ""
        if u.hostname != "lifeattiktok.com":
            return route.abort()
        if data:
            self.sent.append((path, data))
            if path == "/login" and self.users.get(data["email"]) != data["password"]:
                error = "Incorrect email or password"
            else:
                self.users[data["email"]], self.user, to = data["password"], data["email"], FORM
        elif path == FORM and not self.user:
            to = "/login"
        body = f'<script>location.replace("{to}")</script>' if to else SEND + self.page(path, error) + COVER
        route.fulfill(content_type="text/html; charset=utf-8", body=f"<body>{body}</body>")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        yield b
        b.close()


@pytest.fixture
def site():
    return Fake()


@pytest.fixture
def page(browser, site, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(accounts, "_locks", {})
    context = browser.new_context()
    context.route("**/*", site.handle)
    page = context.new_page()
    page.set_default_timeout(3000)
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 40))
    yield page
    context.close()


def job(**kw):
    return SimpleNamespace(**{"mode": "dry_run", "accounts_in_dry_run": True, "credentials": (MAIL, SECRET), "profile": config.profile(), "headed": False,
                              "row": {"id": "t1", "company": "TikTok", "url": POSTING}, "qa": [], **kw})


def go(page, ctx):
    a = adapter_for(rules.detect_ats(POSTING), POSTING)
    assert isinstance(a, TikTok)
    a.open(page, ctx.row, ctx, forms.snapshot)
    for _ in range(8):
        if not a.handle_auth(page, forms.snapshot(page, None), ctx):
            return page.wait_for_function("document.title === 'Apply'")
    raise AssertionError("sign-in never ended")


def test_signs_in_first_then_registers_and_keeps_a_picture(page, site):
    ctx = job()
    go(page, ctx)
    assert [p for p, _ in site.sent] == ["/login", "/createaccount"] and site.users == {MAIL: SECRET}
    assert [q["basis"] for q in ctx.qa][:1] == ["account"] and accounts.known(accounts.Site("", "tiktok"), MAIL)
    pictures = list((config.DATA_DIR / "registrations").glob("*-tiktok.png"))
    assert len(pictures) == 1 and pictures[0].read_bytes()[:4] == b"\x89PNG"


def test_existing_account_only_signs_in(page, site):
    site.users[MAIL] = SECRET
    go(page, job())
    assert [p for p, _ in site.sent] == ["/login"] and not (config.DATA_DIR / "registrations").exists()


def test_puzzle_is_left_to_the_person(page, site):
    site.puzzle = True
    with pytest.raises(Blocked, match="拼图验证"):
        go(page, job())
    assert [p for p, _ in site.sent] == ["/login"] and site.users == {} and page.locator("#done").is_visible()


def test_program_goes_on_after_the_person_did_the_puzzle(page, site, monkeypatch):
    site.puzzle, asked = True, []

    def person(page, what):
        asked.append(what)
        page.locator("#done").click()
    monkeypatch.setattr(runner, "_call_person", person)
    go(page, job(headed=True))
    assert len(asked) == 1 and "拼图" in asked[0] and site.users == {MAIL: SECRET}


def test_other_terms_than_the_known_ones_are_not_ticked(page, site):
    site.terms = "I agree to receive marketing messages"
    with pytest.raises(Blocked, match="条款变了"):
        go(page, job())
    assert site.sent == [] and not page.locator("#c").is_checked()
