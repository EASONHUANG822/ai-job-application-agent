"""A button under the site's own cookie notice: a finished application was never sent, and a site with a "Create an
account" button passed for one without (CMC).. Local pages only."""
import http.server
import threading
import time
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError

from jobagent import config
from jobagent.apply import accounts, adapters, forms, runner
from test_reuse import ROW, LLM, Site, _own_cache, browser, fill  # noqa: F401

BAR = """<style>#bar{position:fixed;left:0;right:0;bottom:0;height:60%%;background:#fff;z-index:9}</style><div id=bar><div>%s</div>%s</div>
<script>for (const b of document.querySelectorAll('#bar button')) b.onclick = () => { window.hit = b.innerText; bar.remove(); };</script>"""
COOKIES = "We use cookies to improve your experience on our website."
BOTH = "<button type=button>Accept All Cookies</button><button type=button>Reject All Cookies</button>"
FORM = """<form id=f onsubmit="window.sent = (window.sent || 0) + 1; return false"><p style="height:900px">Form</p><button id=go data-ja-id=b1>Apply</button></form>"""


@pytest.fixture
def page(browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(adapters, "click_button", lambda page, btn: page.locator(f'[data-ja-id="{btn["id"]}"]').click(timeout=700))  # ten seconds in earnest
    page = browser.new_page()
    yield page
    page.close()


@pytest.mark.parametrize("buttons, hit", [(BOTH, "Reject All Cookies"), ("<button type=button>Accept All</button><button type=button>Use necessary cookies only</button>", "Use necessary cookies only"),
                                          ("<button type=button>Settings</button><button type=button>Accept</button>", "Accept"), ("<button type=button>OK</button>", "OK")])
def test_a_cookie_notice_over_the_button_is_closed_and_the_button_pressed(page, buttons, hit):
    page.set_content(FORM + BAR % (COOKIES, buttons))
    adapters.press_through(page, {"id": "b1", "text": "Apply"})
    assert page.evaluate("[window.hit, window.sent]") == [hit, 1]


def test_a_button_an_adapter_finds_itself_too(page):
    """Mayo Clinic, on Oracle: "I AGREE" / "I DECLINE" over Next."""
    page.set_content(FORM + BAR % ("We and our partners use technologies such as cookies to deliver relevant advertising.", "<button type=button>I AGREE</button><button type=button>I DECLINE</button>"))
    page.evaluate("document.getElementById('go').removeAttribute('data-ja-id')")
    adapters.click_through(page, page.get_by_role("button", name="Apply"), 700)
    assert page.evaluate("[window.hit, window.sent]") == ["I DECLINE", 1]
    page.set_content(FORM + BAR % ("Are you sure?", "<button type=button>OK</button>"))
    with pytest.raises(PlaywrightError, match="intercepts pointer events"):
        adapters.click_through(page, page.get_by_role("button", name="Apply"), 700)


@pytest.mark.parametrize("words, buttons", [
    ("Are you sure you want to leave? Your changes are lost.", "<button type=button>OK</button>"),
    (COOKIES, "<label>Email<input></label><button type=button>Accept</button>"),
    (COOKIES, "<button type=button>Cookie settings</button><button type=button>Apply with LinkedIn</button>")], ids=["no-cookies", "a-form", "no-way-out"])
def test_anything_else_over_it_stays_and_is_said(page, words, buttons):
    page.set_content(FORM + BAR % (words, buttons))
    with pytest.raises(PlaywrightError, match="intercepts pointer events"):
        adapters.press_through(page, {"id": "b1", "text": "Apply"})
    assert page.evaluate("[window.hit, window.sent, !!document.getElementById('bar')]") == [None, None, True]


@pytest.mark.parametrize("way", ["<button type=button aria-label=Close>×</button>", "<button type=button>Accept</button><button type=button>Decline</button>"])
def test_the_applications_own_window_is_no_cookie_notice(page, way):
    """The form in a window fixed to the screen, something of its own over the button: its × throws the application away."""
    page.set_content(f"""<div role=dialog style="position:fixed;inset:0;overflow:auto;background:#fff">{way}<p>Our privacy and cookies statement applies.</p>
      <div style="position:relative;display:inline-block"><button data-ja-id=b1>Apply</button><div style="position:absolute;inset:0;background:#ccc"></div></div></div>
      <script>document.querySelectorAll('button').forEach((b) => b.onclick = () => {{ window.hit = b.innerText; }});</script>""")
    with pytest.raises(PlaywrightError, match="intercepts pointer events"):
        adapters.press_through(page, {"id": "b1", "text": "Apply"})
    assert page.evaluate("window.hit") is None


@pytest.mark.parametrize("words", ["By clicking you accept our Terms of Use, including binding arbitration, and our use of cookies.", "Get job alerts and marketing emails from us. We also use cookies."])
def test_more_than_cookies_is_never_agreed_to(page, words):
    page.set_content(FORM + BAR % (words, "<button type=button>I agree</button><button type=button>Accept all</button><button type=button>OK</button>"))
    with pytest.raises(PlaywrightError, match="intercepts pointer events"):
        adapters.press_through(page, {"id": "b1", "text": "Apply"})
    assert page.evaluate("[window.hit, window.sent]") == [None, None]
    for way in ("Decline", "×"):  # refused or closed it may be
        page.set_content(FORM + BAR % (words, f"<button type=button>I agree</button><button type=button>{way}</button>"))
        page.evaluate("window.sent = 0")
        adapters.press_through(page, {"id": "b1", "text": "Apply"})
        assert page.evaluate("[window.hit, window.sent]") == [way, 1]


@pytest.mark.parametrize("words, pressed", [(COOKIES, True), (COOKIES + " See our Terms of Use.", True), ("By using this site you agree to binding arbitration and to our use of cookies.", False),
                                            ("Get our newsletter and job alerts. We also use cookies.", False)])
def test_on_opening_a_page_only_cookies_are_agreed_to(page, words, pressed):
    page.set_content(BAR % (words, "<button type=button data-ja-id=b7>I accept</button>") + "<h1>Data Intern</h1><p>Sign up for job alerts</p>")
    adapters.dismiss_cookies(page, SimpleNamespace(buttons=[{"id": "b7", "text": "I accept"}]))
    assert (page.evaluate("window.hit") == "I accept") is pressed


def test_a_button_that_may_have_been_pressed_is_not_pressed_again(page, monkeypatch):
    for said, again in (("Timeout 10000ms exceeded.", False), ("<div> intercepts pointer events\n performing click action", False), ("<div> intercepts pointer events", True)):
        assert adapters.landed_elsewhere(PlaywrightError(said)) is again
    page.set_content(FORM + BAR % (COOKIES, BOTH))
    pressed = []

    def click(page, btn):
        pressed.append(btn)
        raise PlaywrightError("Timeout 10000ms exceeded.")
    monkeypatch.setattr(adapters, "click_button", click)
    with pytest.raises(PlaywrightError):
        adapters.press_through(page, {"id": "b1", "text": "Apply"})
    assert len(pressed) == 1 and page.evaluate("window.hit") is None


WINDOW = """<div id=%s></div><script>const r = document.getElementById('%s').attachShadow({mode: 'open'});
  r.innerHTML = '<div style="position:fixed;inset:0;background:#fff;z-index:9">Privacy Information. We use cookies.%s</div>';
  r.querySelectorAll('button').forEach((x) => x.onclick = () => { window.hit = x.innerText; r.innerHTML = ''; });</script>"""


@pytest.mark.parametrize("where, buttons, hit", [("usercentrics-root", "<button>Accept All</button><button>Deny</button>", "Deny"),
                                                 ("usercentrics-cmp-ui", "<button>More</button><button>OK</button>", "OK"), ("usercentrics-root", "<button>OK</button><button>Deny</button>", "Deny")])
def test_usercentrics_is_closed_whatever_it_offers(page, where, buttons, hit):
    page.set_content(FORM + WINDOW % (where, where, buttons))
    assert adapters.deny_usercentrics(page) is True and page.evaluate("window.hit") == hit
    assert adapters.deny_usercentrics(page) is False
    page.set_content(FORM + WINDOW.replace("const r", "var r") % (where, where, buttons))
    adapters.press_through(page, {"id": "b1", "text": "Apply"})
    assert page.evaluate("window.sent") == 1


# The first window has no way to say no, the one behind "More" saves only what is switched on
BEHIND_MORE = """<div id=usercentrics-root></div><script>{ const r = document.getElementById('usercentrics-root').attachShadow({mode: 'open'}); window.hits = [];
  const first = '<button>More</button><button>Accept All</button>', second = '<button role=switch aria-checked=true aria-disabled=true>Necessary</button>%s<button data-testid=uc-close-button aria-label=Close></button><button>Accept All</button>%s';
  const show = (inner) => { r.innerHTML = inner && '<div style="position:fixed;inset:0;background:#fff;z-index:9">' + inner + '</div>'; r.querySelectorAll('button').forEach((x) => x.onclick = () => {
    if (x.getAttribute('role')) { if (!x.hasAttribute('stuck')) x.setAttribute('aria-checked', x.getAttribute('aria-checked') !== 'true'); return; }
    const on = [...r.querySelectorAll('[role=switch]')].filter((e) => e.getAttribute('aria-checked') === 'true').map((e) => e.innerText);
    window.hits.push(x.innerText || 'Close'); if (x.innerText === 'More') setTimeout(() => show(second), 500); else if (!x.innerText) show(first); else { window.kept = on; show(''); } }); }; show(first); }</script>"""
SWITCH = "<button role=switch aria-checked=%s%s>Marketing</button>"


@pytest.mark.parametrize("switches, last, hits, kept", [
    ("", "<button>Save Services</button>", ["More", "Save Services"], ["Necessary"]),
    (SWITCH % ("true", ""), "<button>Save Settings</button>", ["More", "Save Settings"], ["Necessary"]),
    (SWITCH % ("true", ""), "<button>Save Services</button><button>Deny</button>", ["More", "Deny"], None),
    (SWITCH % ("true", " stuck"), "<button>Save Services</button>", ["More", "Close"], None),  # it stays on: nothing is saved
    ("", "", ["More", "Close"], None)])
def test_only_what_is_needed_is_saved_behind_more(page, switches, last, hits, kept):
    page.set_content(FORM + BEHIND_MORE % (switches, last))
    went = hits[-1] != "Close"
    assert adapters.deny_usercentrics(page) is went and page.evaluate("window.hits") == hits
    assert kept is None or page.evaluate("window.kept") == kept
    assert adapters.deny_usercentrics(page) is False and page.evaluate("window.hits") == hits  # once on a page
    if went:
        adapters.press_through(page, {"id": "b1", "text": "Apply"})
        assert page.evaluate("window.sent") == 1


TRUSTARC = """<div id="truste-consent-track" role="dialog" aria-modal="true" aria-label="Cookie Consent Banner" style="position:fixed;inset:0;background:#0008;z-index:9">
  Continued use of this website means you consent to all cookies. %s</div><script>
  document.querySelectorAll('#truste-consent-track button').forEach((x) => x.onclick = () => { window.hit = x.id; x.parentElement.style.display = 'none'; });</script>"""


@pytest.mark.parametrize("buttons, hit", [
    ('<button id="truste-consent-button" style="display:none">Accept All</button><button id="truste-consent-required" style="display:none">Only Strictly Necessary</button>'
     '<button id="truste-show-consent">Cookies Settings</button><button id="truste-consent-close">Close</button>', "truste-consent-close"),
    ('<button id="truste-consent-button">Accept All</button><button id="truste-consent-required">Only Strictly Necessary</button><button id="truste-consent-close">×</button>',
     "truste-consent-required")])
def test_trustarcs_banner_is_closed_too(page, buttons, hit):
    page.set_content("<button onclick='window.made = 1'>Create an account</button>" + TRUSTARC % buttons)
    accounts._click(page, page.locator("button", has_text="Create"), timeout=700)
    assert page.evaluate("[window.hit, window.made]") == [hit, 1]
    assert adapters.deny_usercentrics(page) is False
    page.set_content("<button onclick='window.made = 1'>Create an account</button>" + TRUSTARC % '<button id="truste-consent-button">Accept All</button>')
    with pytest.raises(PlaywrightError):  # nothing but yes: not ours to press here
        accounts._click(page, page.locator("button", has_text="Create"), timeout=700)


# Nothing in sight says no. The × is "accept all", and "Decline All" comes with "Cookies Settings"
SETTINGS = TRUSTARC % ('<button id="truste-consent-button" class="trustarc-acceptall-btn" aria-label="close">×</button><button id="truste-consent-reject-all" style="display:none">Reject All</button>'
                       '<button id="truste-show-consent">Cookies Settings</button>') + """<div id=prefs style="display:none;position:fixed;inset:0;background:#fff;z-index:10">
  <button class="submit">Submit Preferences</button>%s</div><script>
  document.getElementById('truste-show-consent').onclick = () => setTimeout(() => { document.getElementById('prefs').style.display = 'block'; }, 300);
  document.querySelectorAll('#prefs button').forEach((x) => x.onclick = () => { window.hit = x.innerText; for (const i of ['prefs', 'truste-consent-track']) document.getElementById(i).style.display = 'none'; });</script>"""


def test_no_is_said_behind_cookies_settings(page):
    page.set_content("<button onclick='window.made = 1'>Create an account</button>" + SETTINGS % '<button class="btn trustarc-declineall-btn submit">Decline All</button>')
    accounts._click(page, page.locator("button", has_text="Create"), timeout=700)
    assert page.evaluate("[window.hit, window.made]") == ["Decline All", 1]
    page.set_content("<button onclick='window.made = 1'>Create an account</button>" + SETTINGS % "" + "<script>window.hit = null</script>")
    assert adapters.deny_usercentrics(page) is False  # no way to say no: nothing is agreed to
    assert page.evaluate("window.hit") is None


def test_create_an_account_under_it_is_pressed_too(page):
    page.set_content("<button onclick='window.made = 1'>Create an account</button>" + WINDOW % ("usercentrics-cmp-ui", "usercentrics-cmp-ui", "<button>OK</button>"))
    accounts._click(page, page.locator("button", has_text="Create"), timeout=700)
    assert page.evaluate("[window.hit, window.made]") == ["OK", 1]
    page.set_content("<button onclick='window.made = 1'>Create an account</button><div style='position:fixed;inset:0;background:#fff'>One moment</div>")
    with pytest.raises(PlaywrightError):
        accounts._click(page, page.locator("button", has_text="Create"), timeout=700)


@pytest.mark.parametrize("on_first", [True, False])
def test_a_whole_application_gets_past_it(browser, tmp_path, monkeypatch, on_first):  # noqa: F811
    """Over Next on the first page, and over Submit on the last."""
    first, last = [(BAR % (COOKIES, BOTH)).replace("`", "")] * 2
    html = f"""<form id=f onsubmit="return false"><p style="height:900px">Tell us.</p><label for=n>First Name*</label><input id=n required><button type=button id=next>Next</button></form>{first if on_first else ''}
<script>document.getElementById('next').onclick = () => {{ document.getElementById('f').innerHTML = '<p style="height:900px">More</p><label for=c>City*</label><input id=c required><label for=r>Resume/CV*</label><input id=r type=file required><button type=submit>Submit Application</button>'; }};</script>"""

    class A(Site):
        def __init__(self): self.html = html
    pressed = []
    monkeypatch.setattr(adapters, "click_button", lambda page, btn: (pressed.append(btn["text"]), page.locator(f'[data-ja-id="{btn["id"]}"]').click(timeout=700)) and None)
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{"City": "Springfield"}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db")
    out = runner.apply_job(browser, ROW, ctx)
    assert out.status == "dry_run", out.reason
    assert pressed == ["Next", "Next"] if on_first else pressed == ["Next"]


@pytest.mark.parametrize("words, buttons, said", [(COOKIES, BOTH, "submitted"), ("Please wait while we check your files.", "<button type=button>OK</button>", None)])
def test_submit_goes_through_it_too(page, words, buttons, said):
    """An employer: the last page's Apply lies at the very end, where no scrolling brings it out from under the notice."""
    html = FORM.replace("window.sent = (window.sent || 0) + 1", "document.body.innerHTML = '<h1>Thank you for applying</h1>We have received your application.'").replace("<p ", "<label for=n>Name</label><input id=n><p ")
    page.set_content(html + BAR % (words, buttons))
    a = adapters.Lever()
    ctx = runner.ApplyContext(llm=None, profile=config.profile(), mode="submit", mailbox=None, credentials=None, shots_dir=None)
    ctx.row, sub = ROW, {"id": "b1", "text": "Apply"}
    if said:
        assert runner._submit(page, a, sub, ctx, [], [], lambda tag: None).status == said and page.evaluate("window.hit") == "Reject All Cookies"
    else:
        with pytest.raises((PlaywrightError, adapters.Failed)):
            runner._submit(page, a, sub, ctx, [], [], lambda tag: None)
        assert "Thank you" not in page.inner_text("body")


def test_the_sign_in_page_drawn_anew_is_no_page_of_questions():
    """Agropur: "Password" was asked as a question of the application."""
    w, waited = adapters.Workday(), []
    w._auth_page = lambda page: False
    page = SimpleNamespace(wait_for_timeout=waited.append)
    ask = lambda *fields: w.handle_auth(page, SimpleNamespace(fields=list(fields)), None)  # noqa: E731
    assert ask({"label": "Email Address"}, {"label": "Password", "secret": True}) is True and waited
    assert ask({"label": "Email Address"}, {"label": "Legal Name"}) is False


AGREE = "Any dispute goes to final and binding arbitration, and you waive a jury trial."


@pytest.mark.parametrize("html, button, pressed", [
    (f"<p>Applicant agreement. {AGREE}</p><button>I accept</button>", "I accept", False),
    (f"<div role=dialog><h2>Welcome</h2><p>{AGREE}</p><footer><span>Please read this carefully before you go on with your application at our company.</span><button>Agree</button></footer></div>", "Agree", False),
    ("<div id=root><div><span>We use cookies.</span><button>OK</button></div><main>Data Intern. Sign up for job alerts and our newsletter.</main></div>", "OK", True),
    ("<div id=root><button>Accept all cookies</button><main>Data Intern. Sign up for job alerts and our newsletter.</main></div>", "Accept all cookies", True)])
def test_a_notice_is_what_stands_around_its_button(page, html, button, pressed):
    page.set_content(html + "<label>Name<input></label>")
    page.evaluate("() => { document.querySelector('button').onclick = (e) => { window.hit = e.target.innerText; }; }")
    adapters.dismiss_cookies(page, forms.snapshot(page, None))
    assert page.evaluate("window.hit || ''") == (button if pressed else "")


def test_a_page_that_is_slow_to_come_was_asked_for_all_the_same(browser, monkeypatch):  # noqa: F811
    """Koch registers the applicant behind Continue and takes over ten seconds: the click counted as failed, and the form was given up."""
    asked = []

    class Slow(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self._say("<form method=post action=/next><button data-ja-id=b1>Continue</button><button type=button data-ja-id=b2 disabled>Later</button></form>")

        def do_POST(self):
            asked.append(self.path)
            time.sleep(1.5)
            self._say("<h1>Questions</h1>")

        def _say(self, html):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode())

        def log_message(self, *a):
            pass

    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    monkeypatch.setattr(adapters, "_PRESS_MS", 500)
    page = browser.new_page()
    try:
        for press in (lambda: adapters.press_through(page, {"id": "b1", "text": "Continue"}),
                      lambda: adapters.click_through(page, page.get_by_role("button", name="Continue"), 500)):
            page.goto(f"http://127.0.0.1:{site.server_port}/")
            press()
            page.get_by_role("heading", name="Questions").wait_for(timeout=5000)
        assert asked == ["/next"] * 2  # pressed once each time
        page.goto(f"http://127.0.0.1:{site.server_port}/")
        with pytest.raises(PlaywrightError, match="Timeout"):  # one that can't be pressed is still an error
            adapters.press_through(page, {"id": "b2", "text": "Later"})
    finally:
        page.close()
        site.shutdown()


def test_where_a_browser_step_broke_is_kept_without_what_was_typed(browser, tmp_path, monkeypatch):  # noqa: F811
    """An employer stopped three times with "Locator.click: Timeout 5000ms exceeded" and nothing told which click."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    page = browser.new_page()
    page.close()
    with pytest.raises(PlaywrightError) as e:
        forms.click_option(page, 0)
    runner._keep_broken("7", e.value)
    assert "forms.py" in _kept(tmp_path, "7") and "click_option" in _kept(tmp_path, "7") and "closed" in _kept(tmp_path, "7")


def _kept(folder, job):
    return "".join(p.read_text(encoding="utf-8") for p in (folder / "debug").glob(f"broken-{job}-*.txt"))


@pytest.mark.parametrize("said", ["ZQ one", 'ZQ ("ZQ") ZQ, end', 'ZQ"\n") ZQ', "ZQ's\n- ZQ line\n- ZQ line", "密码「ZQ」"])
def test_nothing_typed_stays_in_the_note(browser, tmp_path, monkeypatch, said):  # noqa: F811
    """Not only behind fill(): the box a click found is printed with its value="…", a school with get_by_text("…"), a page's own error with what it was given."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    page = browser.new_page()
    page.set_content("<input id=a disabled><input id=b class=box><div id=over style='position:fixed;inset:0'></div>")
    page.evaluate("(v) => { b.setAttribute('value', v); over.title = v; }", said)
    ways = {"fill": lambda: page.locator("#a").fill(said, timeout=200), "covered": lambda: page.locator("#b").click(timeout=300), "text": lambda: page.get_by_text(said).click(timeout=200),
            "evaluate": lambda: page.evaluate("(v) => { throw new Error(v); }", said), "press": lambda: page.keyboard.press(said)}
    try:
        for name, way in ways.items():
            with pytest.raises(PlaywrightError) as e:
                way()
            runner._keep_broken(name, e.value)
            assert _kept(tmp_path, name) and "ZQ" not in _kept(tmp_path, name), name
        assert "Timeout 300ms" in _kept(tmp_path, "covered") and "<div id=over> intercepts pointer events" in _kept(tmp_path, "covered")
    finally:
        page.close()


def test_a_note_that_cannot_be_written_changes_nothing(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "file")
    runner._keep_broken("9", PlaywrightError("Locator.click: Timeout 5000ms exceeded."))


CHAT = """<style>#c{position:fixed;right:10px;bottom:10px;width:%s;height:70%%;background:#fff;z-index:9} #f{text-align:right}</style>
<div id=c class="%s"><h3>%s</h3><p>Before I can assist you, please review and accept our Terms and Conditions.</p><a href="#" onclick="window.hit = 'terms'; return false">Review Terms and Conditions</a>%s</div>"""


@pytest.mark.parametrize("cls, title", [("", "Career Coach"), ("oda-chat-widget", "Hello"), ("site-chat open", "Ask me"), ("", "Chat with us")])
def test_a_chat_window_over_the_button_is_put_out_of_sight(page, cls, title):
    """Pike's Oracle site. Nothing in it is pressed or agreed to."""
    page.set_content(FORM + CHAT % ("300px", cls, title, "<textarea></textarea>"))
    adapters.click_through(page, page.locator("#go"), 700)
    assert page.evaluate("[window.hit, window.sent, getComputedStyle(document.querySelector('#c')).display]") == [None, 1, "none"]


@pytest.mark.parametrize("width, cls, title, more", [("300px", "", "Your application", "<textarea></textarea>"), ("90%", "chat", "Career Coach", ""), ("300px", "chat", "Career Coach", "<input type=file>"),
                                                     ("300px", "coachella purchase", "Finish your profile", "<input type=email>")])
def test_the_applications_own_window_stays(page, width, cls, title, more):
    page.set_content(FORM + CHAT % (width, cls, title, more))
    with pytest.raises(PlaywrightError):
        adapters.click_through(page, page.locator("#go"), 700)
    assert page.evaluate("[window.sent || 0, getComputedStyle(document.querySelector('#c')).display]") == [0, "block"]
