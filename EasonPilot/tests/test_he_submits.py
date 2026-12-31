"""In a window that comes forward the person ticks the box and presses Submit himself, and the window stays until the application is in
. A fictional employer, a server that answers locally, no network."""
import time
from datetime import datetime
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, shared
from jobagent.apply import forms, person, runner
from jobagent.apply.adapters import Adapter, Blocked, Failed, Greenhouse, Unconfirmed, Workday

FORM = """<title>Jobs</title><body><p id=red style="color:red" class=error>{red}</p><form method=post action="/apply" enctype="multipart/form-data" id=f>
<label>First name <input name=first value=Alex></label><label>Last name <input name=last value=Rivera></label><label>City <input name=city value="St. Louis"></label>
<label for=cv>Resume</label><input type=file id=cv name=cv>
<iframe src="https://www.google.com/recaptcha/api2/anchor?k=1" width=300 height=78></iframe><textarea name="g-recaptcha-response" style="display:none"></textarea>
<a href="#" id=go onclick="{onclick}; return false">Submit Application</a></form>{more}</body>"""
SEND = "document.querySelector('#f').submit()"
THANKS = "<body><h1>Thank you for applying</h1></body>"


@pytest.fixture(scope="module")
def browser_():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def site(browser_, tmp_path, monkeypatch):
    """`answers`: what the server says to each application, the last one from then on."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    s = SimpleNamespace(front=[], hidden=0, said=[], posts=[], answers=[THANKS], do=[], page=browser_.new_page(), html=FORM.format(red="", onclick=SEND, more=""))
    monkeypatch.setattr(person, "put_away", lambda: setattr(s, "hidden", s.hidden + 1))
    monkeypatch.setattr(runner, "SEEN", 50)
    monkeypatch.setattr(runner, "PERSON_WAIT", 3)
    monkeypatch.setattr(runner, "BACK_AFTER", 1)
    cv = tmp_path / "Resume_Alex_Rivera.pdf"
    cv.write_bytes(b"%PDF-1.4 fictional")
    monkeypatch.setattr(runner, "resolve_file", lambda profile, row, what, accept: cv if what == "resume" else None)

    def serve(route):
        r = route.request
        if "jobs.example.test" not in r.url:
            return route.fulfill(content_type="text/html", body="<body></body>")
        if r.method == "POST":
            s.posts.append(r.post_data_buffer or b"")
            return route.fulfill(content_type="text/html", body=s.answers.pop(0) if len(s.answers) > 1 else s.answers[0])
        route.fulfill(content_type="text/html", body=s.html)
    s.page.route("**/*", serve)

    def call(page, what, button=None):
        s.said.append(what)
        s.front.append(s.hidden)
        if s.do:
            s.do.pop(0)(page)
    monkeypatch.setattr(runner, "_call_person", call)
    s.ctx = SimpleNamespace(headed=True, he_submits=True, started=time.time(), row={"id": "x", "company": "Acme"}, db_path=None, submit_clicked=False,
                            part_sent=False, code_active=False, profile={}, mode="submit")
    s.qa = [{"label": "Resume", "kind": "file", "value": "resume", "error": None}]

    def go(adapter=None):
        s.page.goto("https://jobs.example.test/1")
        forms.traffic(s.page)
        adapter = adapter or Adapter()
        return runner._submit(s.page, adapter, adapter.submit_button(forms.snapshot(s.page, None)), s.ctx, s.qa, [], lambda tag: None)
    s.go = go
    yield s
    s.page.close()


def tick(page):
    page.evaluate("document.querySelector('[name=g-recaptcha-response]').value = 'ok'")


def press(page):
    page.locator("#go").click()


def tick_and_press(page):
    tick(page), press(page)


def test_he_ticks_and_presses_and_the_window_stays_until_it_is_in(site):
    site.do = [tick_and_press]
    out = site.go()
    assert out.status == "submitted" and len(site.posts) == 1
    assert len(site.said) == 1 and "我是真人" in site.said[0] and "自己点提交" in site.said[0]
    assert site.hidden == 1 and site.front == [0]  # once, after the confirmation
    assert shared.hold("person")


def test_a_tick_alone_sends_nothing_and_the_window_stays(site):
    site.do = [tick]
    with pytest.raises(Blocked, match="动过这个窗口.*没等到你点提交.*申请没有提交.*真人"):
        site.go()
    assert site.posts == [] and not person.was_away(site.ctx)  # somebody ticked it: the next window comes


def test_nobody_there(site):
    with pytest.raises(Blocked, match=r"\d+ 分钟内没有点"):
        site.go()
    assert site.posts == [] and person.was_away(site.ctx) and site.hidden == 1


def test_a_form_that_comes_back_gets_its_resume_again_and_waits_for_him(site):
    """Cicero (JazzHR): the site gave the form back without the file; the window stays, the file is in the box again."""
    site.answers = [FORM.format(red="Please fix the highlighted errors and try again.", onclick=SEND, more=""), THANKS]
    held = []

    def again(page):
        held.append(page.evaluate("document.querySelector('#cv').files.length"))
        tick_and_press(page)
    site.do = [tick_and_press, again]
    out = site.go()
    assert out.status == "submitted" and held == [1] and len(site.posts) == 2
    assert b"Resume_Alex_Rivera.pdf" in site.posts[1]
    assert "Please fix" in site.said[1] and site.hidden == 1


def test_a_site_that_never_takes_it_is_not_asked_for_ever(site):
    site.answers = [FORM.format(red="Invalid file type", onclick=SEND, more="")]
    site.do = [tick_and_press] * 9
    with pytest.raises(Failed, match="退了回来.*Invalid file type"):
        site.go()
    assert len(site.said) == 1 + runner.GIVEN_BACK
    assert not person.was_away(site.ctx)  # he was there: the other windows go on


def test_given_back_once_and_left_alone_is_not_nobody_there(site):
    """He had pressed, the site didn't take it and he couldn't mend it. The windows behind it still come."""
    site.answers = [FORM.format(red="Invalid file type", onclick=SEND, more="")]
    site.do = [tick_and_press]
    with pytest.raises(Blocked, match="点过提交，网站把表退了回来.*没等到.*申请没有提交.*真人"):
        site.go()
    assert len(site.posts) == 1 and not person.was_away(site.ctx) and site.hidden == 1


def test_the_time_runs_from_the_last_thing_he_did(site):
    """He is still correcting a line: the window doesn't go from under his hands."""
    def types(page):
        real, began = page.wait_for_timeout, time.time()

        def wait(ms):
            real(ms)
            if time.time() - began < 6:
                page.locator("[name=city]").press("x")
            elif not site.posts:
                tick_and_press(page)
        page.wait_for_timeout = wait
    site.do = [types]
    assert site.go().status == "submitted"


def stop():
    """What 找岗位/together.py stop does."""
    (config.DATA_DIR / "locks" / "person.away").touch()


def test_stop_puts_the_window_away_at_once_and_nothing_is_sent(site, monkeypatch):
    monkeypatch.setattr(runner, "PERSON_WAIT", 60)
    site.do = [lambda page: (tick(page), stop())]
    began = time.time()
    with pytest.raises(Blocked, match="说了先停.*申请没有提交.*我是真人"):
        site.go()
    assert time.time() - began < 15 and site.posts == [] and site.hidden == 1 and shared.hold("person")


def test_stop_leaves_alone_what_he_has_sent(site):
    site.do = [lambda page: (tick_and_press(page), stop())]
    assert site.go().status == "submitted" and len(site.posts) == 1


def test_a_press_in_the_moment_of_the_stop_is_for_the_mailbox(site, monkeypatch):
    """Between the last look and the window's going: "not sent" would put it on the list once more, and he would apply twice."""
    real, done = person.was_away, []

    def away(ctx):
        if (said := real(ctx)) and site.said and not done:
            done.append(press(site.page))
        return said
    monkeypatch.setattr(person, "was_away", away)
    site.do = [lambda page: (tick(page), page.wait_for_timeout(100), stop())]
    with pytest.raises(Unconfirmed, match="说了先停.*先查邮箱"):
        site.go()
    assert done and shared.hold("person")


def test_stop_after_something_went_out_is_for_the_mailbox_too(site):
    """He pressed a button of the site's own ("Yes, send it") and said stop."""
    site.html = FORM.format(red="", onclick=SEND, more="<button id=other onclick=\"fetch('/save', {method: 'POST', body: '1'})\">Yes, send it</button>")
    site.do = [lambda page: (page.locator("#other").click(), page.wait_for_timeout(300), stop())]
    with pytest.raises(Unconfirmed, match="说了先停.*先查邮箱"):
        site.go()


def test_after_stop_a_form_that_comes_back_is_not_shown_again(site):
    site.answers = [FORM.format(red="Invalid file type", onclick=SEND, more="")]
    site.do = [lambda page: (tick_and_press(page), stop())]
    with pytest.raises(Blocked, match="说了先停.*申请没有提交"):
        site.go()
    assert len(site.posts) == 1


def test_pictures_he_leaves_after_his_press_are_not_nobody_there(site, monkeypatch):
    up = "document.body.insertAdjacentHTML('beforeend', '<iframe id=big src=https://www.google.com/recaptcha/api2/bframe?k=1 width=400 height=580></iframe>')"
    site.html = f"""<body><form id=f method=post action=/apply><input name=a value=1><input name=b value=2><input name=c value=3>
        <button type=button id=go onclick="{up}">Submit</button></form></body>"""
    site.do = [press]
    began = time.time()
    monkeypatch.setattr(runner, "time", SimpleNamespace(time=lambda: began + (time.time() - began) * 20, sleep=time.sleep, monotonic=time.monotonic))
    monkeypatch.setattr(runner, "PERSON_WAIT", 300)
    with pytest.raises(Blocked, match="又弹出真人检查.*申请没有提交.*我是真人"):
        site.go()
    assert not person.was_away(site.ctx)


def test_pressed_without_the_box_the_window_stays(site):
    """The page itself says no: nothing left, and he can still tick and press."""
    site.html = FORM.format(red="", more="", onclick="document.querySelector('[name=g-recaptcha-response]').value ? " + SEND + " : document.querySelector('#red').innerText = 'Please verify.'")
    site.do = [press, tick_and_press]
    out = site.go()
    assert out.status == "submitted" and len(site.posts) == 1 and site.hidden == 1


def test_a_check_after_his_press_keeps_the_window(site):
    """Dayforce, SuccessFactors: no box in the form, pictures after Submit; passed, the site sends by itself."""
    up = ("document.body.insertAdjacentHTML('beforeend', '<iframe id=big src=https://www.google.com/recaptcha/api2/bframe?k=1 width=400 height=580></iframe>')")
    site.html = f"""<body><form id=f method=post action=/apply><input name=a value=1><input name=b value=2><input name=c value=3>
        <button type=button id=go onclick="{up}">Submit</button></form></body>"""
    site.do = [press, lambda page: page.evaluate("document.querySelector('#big').remove(); " + SEND)]
    out = site.go()
    assert out.status == "submitted" and site.hidden == 1
    assert "我是真人" not in site.said[0] and "自己点提交" in site.said[0]


def test_a_window_he_closes(site):
    site.do = [lambda page: page.close()]
    with pytest.raises(Blocked, match="窗口被关掉了.*申请没有提交"):
        site.go()


def test_a_window_closed_after_something_went_out_is_for_the_mailbox(site):
    """He clicked on a button of the site's own ("Are you sure?"), the page sent something, the window went: nobody can say."""
    site.html = FORM.format(red="", onclick=SEND, more="<button id=other onclick=\"fetch('/save', {method: 'POST', body: '1'})\">Yes, send it</button>")

    def other(page):
        page.locator("#other").click()
        page.wait_for_timeout(300)
    site.do = [other]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()


def test_one_that_goes_in_another_way_is_seen(site):
    """A window of the site's own after a first button: the thank-you page counts, however he got there."""
    site.html = FORM.format(red="", onclick=SEND, more="<button id=other onclick=\"document.body.innerHTML = '<h1>Thank you for applying</h1>'\">Yes</button>")
    site.do = [lambda page: page.locator("#other").click()]
    assert site.go().status == "submitted"


def test_where_the_program_goes_on_pressing(site):
    c = SimpleNamespace(he_submits=True)
    assert runner._his_to_send(Adapter(), c)
    assert not runner._his_to_send(Greenhouse(), c) and not runner._his_to_send(Workday(), c)
    assert not runner._his_to_send(Adapter(), SimpleNamespace()) and not runner._his_to_send(Adapter(), SimpleNamespace(he_submits=False))
    site.ctx.he_submits = site.ctx.headed = False  # the automatic line: no window, no call
    site.html = FORM.format(red="", onclick=SEND, more="").replace("google.com/recaptcha", "x.test")
    assert site.go().status == "submitted" and site.said == []
