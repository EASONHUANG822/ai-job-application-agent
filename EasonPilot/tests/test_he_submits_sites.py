"""The person presses Submit himself at each recruiting system whose windows come forward for him: what its button says, where it stands, and what comes
after it. Small local copies with a fictional applicant; nothing goes online."""
import re
import threading
import time

import pytest
from test_he_submits import browser_, site  # noqa: F401
from test_successfactors_wizard import PAGE as WIZARD

from jobagent import config, shared
from jobagent.apply import forms, person, runner
from jobagent.apply.adapters import Adapter, Ashby, Blocked, Dayforce, Failed, Unconfirmed
from jobagent.apply.ats_avature import Avature
from jobagent.apply.ats_clearcompany import ClearCompany
from jobagent.apply.ats_eightfold import Eightfold
from jobagent.apply.ats_successfactors import SuccessFactors

BOXES = "<label>First name <input name=a value=Alex></label><label>Last name <input name=b value=Rivera></label><label>City <input name=c value=Austin></label>"
PICTURES = "document.body.insertAdjacentHTML('beforeend', '<iframe id=big src={0} width=400 height=580></iframe>')"
GOOGLE, HCAPTCHA = "https://www.google.com/recaptcha/api2/bframe?k=1", "https://newassets.hcaptcha.com/captcha/v1/x/static/hcaptcha.html"
DWR = "/xi/ajax/remoting/call/plaincall/{0}.dwr"
SF = f"""<title>Career Opportunities: Intern (1)</title><body><div id=rcmJobApplicationCtr><div id=e></div>{BOXES}
  <span role=button tabindex=0 id="9:_submitBtn">Apply</span></div><script>
  const post = (what) => fetch('/xi/ajax/remoting/call/plaincall/' + what + '.dwr', {{method: 'POST', body: '1'}});
  const sends = () => post('rcmHybridJobApplicationControllerProxy.applyJob').then(() => {{ document.title = 'Career Opportunities: Successfully Applied to Intern'; document.body.innerHTML = '<h1>Your application has been submitted.</h1>'; }});
  document.getElementById('9:_submitBtn').onclick = () => {{ CLICK }}</script></body>"""


def on(selector):
    return lambda page: page.locator(selector).click()


APPLY = on("[id='9:_submitBtn']")


def solves(then, after=0):
    """He picks the pictures, `after` seconds long; then the site goes on by itself."""
    return lambda page: page.evaluate("([ms, then]) => setTimeout(() => { document.querySelector('#big').remove(); eval(then); }, ms)", [after * 1000, then])


def test_successfactors_calls_its_button_apply(site):  # noqa: F811
    site.html = SF.replace("CLICK", "sends()")
    site.do = [APPLY]
    assert site.go(SuccessFactors()).status == "submitted" and len(site.said) == 1 and "自己点「Apply」（就是提交）" in site.said[0] and site.hidden == 1


@pytest.mark.parametrize("who, adapter, html", [
    (GOOGLE, SuccessFactors, SF.replace("CLICK", "post('rcmHybridJobApplicationControllerProxy.validate'); " + PICTURES.format(GOOGLE))),
    (HCAPTCHA, Dayforce, f"<body><form>{BOXES}<button type=button id='9:_submitBtn' onclick=\"" + PICTURES.format(HCAPTCHA).replace('"', "&quot;") + "\">Submit</button></form></body>")])
def test_pictures_after_his_press_are_left_to_him(site, who, adapter, html):  # noqa: F811
    """It takes him longer than BACK_AFTER: nobody tells him meanwhile that the form came back, and no file is put in again (Google's pictures
    come from www.google.com, a name without "captcha" in it)."""
    site.html = html
    thanks = "sends()" if adapter is SuccessFactors else "fetch('/apply', {method: 'POST', body: '1'}).then(() => { document.body.innerHTML = '<h1>Thank you for your application!</h1>' })"
    site.do = [APPLY, solves(thanks, 7)]
    assert site.go(adapter()).status == "submitted" and len(site.said) == 2 and "人机验证" in site.said[1] and site.hidden == 1


def test_successfactors_shows_a_privacy_statement_after_the_press(site):  # noqa: F811
    """Nothing has left but the question for it. He may read it as long as he likes, and isn't told that the application may be in."""
    site.html = SF.replace("CLICK", "post('rcmDpcsControllerProxy.getDpcs2Config'); document.getElementById('e').innerHTML = '<div role=dialog>Data privacy statement<button id=yes onclick=sends()>Accept</button></div>'")
    site.do = [APPLY, on("#yes")]
    assert site.go(SuccessFactors()).status == "submitted" and len(site.said) == 2 and "没交上" in site.said[1] and "不确定" not in site.said[1]


def test_successfactors_newer_form(site):  # noqa: F811
    """A <ui5-button-…> whose words are not on the button inside it; the window "Success" opens over the step that stays as it was."""
    site.html = WIZARD + """<script>window.addEventListener('load', () => { const d = document.createElement('div'); d.id = 'ok'; d.setAttribute('ui5-dialog', ''); d.open = false; d.textContent = 'Your application for Intern has been submitted. Additionally, your profile has been updated.';
      document.body.append(d); at = 5; go(5); document.querySelector('#foot').addEventListener('click', (e) => { if (e.target.textContent === 'Apply') setTimeout(() => { d.open = true; d.setAttribute('open', ''); }, 1500); }, true); });</script>"""
    pressed = []

    def apply(page):
        page.locator("#foot ui5-button-test", has_text="Apply").click()
        pressed.append(page.evaluate("window.__jaPress.sent"))
    site.do, a = [apply], SuccessFactors()
    site.page.goto("https://jobs.example.test/portalcareer?x=1")  # only there is such a form looked for
    out = runner._submit(site.page, a, a.submit_button(forms.snapshot(site.page, None)), site.ctx, site.qa, [], lambda tag: None)
    assert out.status == "submitted" and pressed == [1] and "「Apply」" in site.said[0]


@pytest.mark.parametrize("html", ["<kb-button id=go></kb-button><script>document.querySelector('#go').attachShadow({mode: 'open'}).innerHTML = '<style>b{}</style><button>Submit</button>'</script>",
                                  "<ukg-button id=go>Submit</ukg-button>", "<input type=submit id=go value=Submit onclick='return false'>", "<div role=button id=go><i>Sub</i>mit</div>"])
def test_his_press_is_seen_on_buttons_of_every_make(site, html):  # noqa: F811
    site.page.goto("https://jobs.example.test/1"), site.page.set_content(html), site.page.evaluate(runner._WATCH, "Submit")
    site.page.mouse.click(400, 400)
    assert site.page.evaluate("window.__jaPress.sent") == 0
    site.page.locator("#go").click()
    assert site.page.evaluate("window.__jaPress.sent") == 1


def test_ashby(site):  # noqa: F811
    form = f"<body><main><div id=r></div>{BOXES}<button id=go onclick=\"SEND\">Submit Application</button></main></body>"
    site.html = form.replace("SEND", "fetch('/api/submit', {method: 'POST', body: '1'}).then(() => { document.querySelector('main').innerHTML = '<h2>Success</h2><p>Your application was successfully submitted.</p>' })")
    site.do = [on("#go")]
    assert site.go(Ashby()).status == "submitted" and site.hidden == 1
    site.said.clear()  # called spam: he sees it, may press again, and the next window comes all the same
    site.html = form.replace("SEND", "fetch('/api/submit', {method: 'POST', body: '1'}).then(() => { document.querySelector('#r').innerHTML = '<div class=_errors_x>We couldn\\'t submit your application. It was flagged as possible spam.</div>' })")
    site.do = [on("#go")]
    with pytest.raises(Blocked, match="退了回来.*没等到.*真人"):
        site.go(Ashby())
    assert "couldn't submit" in site.said[1] and not person.was_away(site.ctx)


def test_clearcompany(site):  # noqa: F811
    """Its button is a link; the last page is replaced by the thanks."""
    site.html = f"""<body><div class=form-page-holder><form class=section-form>{BOXES}<a href='#' id=go class='btn submit-button' onclick="fetch('/submit', {{method: 'POST', body: '1'}}).then(() => {{
      document.querySelector('.form-page-holder').innerHTML = '<h2>Thank you for submitting your application.</h2>' }}); return false">Submit</a></form></div></body>"""
    site.do = [on("#go")]
    assert site.go(ClearCompany()).status == "submitted" and site.hidden == 1


def avature(site, page_no, button, says, after="Success"):  # noqa: F811
    return f"""<body><ul class=list--steps><li>x</li><li>x</li><li class='list__item--current'>x</li></ul><form onsubmit='return false'><input type=hidden name=currentStepIndex value={page_no}>
      <input type=hidden name=referer value='"https://jobs.example.test/en_US/careers/{after}?jobId=7"'>{BOXES}<button type=button id=go onclick="{says}">{button}</button></form></body>"""


def test_avature_has_another_page_behind_the_button_that_looked_like_the_last(site):  # noqa: F811
    """His press leads on to it: the window goes back and the program fills on; at the end it comes for him once more."""
    second = avature(site, 1, "Save and submit", "document.body.innerHTML = '<h1>Thank you for applying</h1>'")
    site.html = avature(site, 0, "Next", "document.querySelector('[name=currentStepIndex]').value = 1")
    site.do = [on("#go"), on("#go")]
    a, page = Avature(), site.page
    for n, html in enumerate((site.html, second)):
        site.html = html
        page.goto(f"https://jobs.example.test/en_US/careers/ApplicationForm?n={n}")
        a._where(page)
        out = runner._submit(page, a, a.submit_button(forms.snapshot(page, None)), site.ctx, site.qa, [], lambda tag: None)
        assert (out is None) == (n == 0) and site.hidden == n + 1 and shared.hold("person")
    assert out.status == "submitted" and "「Next」" in site.said[0] and "「Save and submit」" in site.said[1]


def test_avatures_box_in_the_middle_of_the_form_says_that_submit_comes_later(site, monkeypatch):  # noqa: F811
    """An employer has it beside the new password. The window goes when it is ticked, and he had been told that the program would then submit."""
    said = []
    monkeypatch.setattr(runner, "_call_person", lambda page, what: (said.append(what), page.evaluate("document.querySelector('[name=g-recaptcha-response]').value = 'ok'")))
    site.page.goto("https://jobs.example.test/1")
    Avature().save(site.page, site.ctx)
    assert "填完再叫你来点提交" in said[0] and "由程序来" not in said[0]
    site.ctx.he_submits = False
    site.page.goto("https://jobs.example.test/1")
    runner._person_ticks_box(site.page, Adapter(), site.ctx, lambda tag: None)
    assert "由程序来" in said[1]


EIGHT = f"""<body><form>Once your application is submitted, you cannot change it.{BOXES}<button type=button aria-label="Delete file Resume.pdf">x</button>
  <button type=button data-test-id=submitApplicationButton id=go onclick="fetch('/api/application/v2/submit', {{method: 'POST', body: '1'}}).then((r) => r.json()).then((x) => {{ SAYS }})">Submit application</button></form></body>"""


def eightfold(site, answer, says):  # noqa: F811
    site.answers, site.html, a = [answer], EIGHT.replace("SAYS", says), Eightfold()
    site.page.goto("https://jobs.example.test/1")
    a._answers, a._asked = [], 0
    site.page.on("request", lambda r: setattr(a, "_asked", a._asked + (r.method == "POST" and "/submit" in r.url)))
    site.page.on("response", lambda r: a._answers.append(r) if r.request.method == "POST" and "/submit" in r.url else None)
    a.check_before_submit(site.page, type("C", (), {"seen": [1], "qa": []})())
    return a


def test_eightfold_says_so_over_the_form_that_stays(site):  # noqa: F811
    site.do = [on("#go")]
    a = eightfold(site, "{\"success\": true}", "document.body.insertAdjacentHTML('beforeend', '<div role=dialog><h1>Congratulations! Your application is submitted</h1></div>')")
    assert site.go(a).status == "submitted" and len(site.said) == 1


def test_a_refusal_is_his_to_see_too(site, monkeypatch):  # noqa: F811
    """eightfold's server says no two seconds after the press: the window was gone before he could read a word."""
    waited, real = [], person.leave
    monkeypatch.setattr(runner, "SEEN", 1234)
    monkeypatch.setattr(person, "leave", lambda c: (waited.append(site.waits[-1]), real(c)))
    a = eightfold(site, "{\"success\": false, \"message\": \"Please try again later\"}", "")

    def pressed(page):
        site.waits, wait = [0], page.wait_for_timeout
        page.wait_for_timeout = lambda ms: (site.waits.append(ms), wait(ms))[1]
        page.locator("#go").click()
    site.do = [pressed]
    with pytest.raises(Failed, match="没有收下.*try again later"):
        site.go(a)
    assert waited == [1234]


@pytest.mark.parametrize("busy", [True, False])
def test_the_window_stays_while_he_is_at_it_behind_the_press(site, monkeypatch, busy):  # noqa: F811
    """Something went out, the form stands there without a red word, and he goes on: after thirty seconds the window went from under his hands."""
    site.html = f"""<body><form>{BOXES}<button type=button id=go onclick="fetch('/check', {{method: 'POST', body: '1'}})">Submit Application</button></form><button id=more>Read more</button></body>"""
    began, presses = time.time(), []
    monkeypatch.setattr(runner, "time", type("T", (), {"time": staticmethod(lambda: began + (time.time() - began) * 10), "sleep": staticmethod(time.sleep), "monotonic": staticmethod(time.monotonic)}))

    def pressed(page):
        page.locator("#go").click()
        real, n = page.wait_for_timeout, []

        def wait(ms):
            real(ms)
            n.append(1)
            if busy and len(n) < 5:
                page.locator("#more").click()
            elif busy and not presses:
                presses.append(page.evaluate("document.body.innerHTML = '<h1>Thank you for applying</h1>'"))
        page.wait_for_timeout = wait
    site.do = [pressed]
    if busy:
        assert site.go().status == "submitted" and time.time() - began > 6.5  # over 65 s by the program's clock
    else:
        with pytest.raises(Unconfirmed):
            site.go()


def test_who_has_waited_longest_comes_forward_next(tmp_path, monkeypatch):
    """Whoever happened to look first: Narrative Strategies stood ready for over five minutes while eight filled after it came and went."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(person, "put_away", lambda: None)

    class Page:
        def wait_for_timeout(self, ms):
            time.sleep(0.01 if len(threads) % 2 else 0.03)
    front, order, threads = shared.hold("person"), [], []
    (tmp_path / "locks" / "person.line").mkdir()
    dead = tmp_path / "locks" / "person.line" / "00000000000000000001-1-1"  # its program has ended
    dead.touch()
    monkeypatch.setattr(person, "ALIVE", 0.8)

    def waits(n):
        c = type("C", (), {"headed": True, "started": time.time(), "person_turn": None})()
        with person.turn(Page(), c):
            order.append(n)
            time.sleep(0.02)
    for n in range(8):
        threads.append(threading.Thread(target=waits, args=(n,)))
        threads[-1].start(), time.sleep(0.05)
    time.sleep(1), front.release()
    [t.join(20) for t in threads]
    assert order == list(range(8)) and [f.name for f in (tmp_path / "locks" / "person.line").iterdir()] == [dead.name] and re.fullmatch(r"\d{20}-\d+-\d+", dead.name)
