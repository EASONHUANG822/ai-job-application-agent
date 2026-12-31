"""质检第 46 批（弹窗第 1–3 条）。虚构的公司和申请人，网页都是自己写的，不联网。
跑法（引擎）：zsh /tmp/probe/resume/qa/sp19/five/k.sh <副本> <这个文件>"""
import time
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, shared
from jobagent.apply import forms, person, runner
from jobagent.apply.adapters import Adapter, Blocked, Failed, Unconfirmed

SENDS = "fetch('/apply', {method: 'POST', body: 'x'})"
FORM = """<title>Jobs</title><body><p id=red class=error>{red}</p><form method=post action="/apply" id=f>
<label>First name <input name=first value=Alex></label><label>Last name <input name=last value=Rivera></label><label>City <input name=city value="St. Louis"></label>
{box}<button type=button id=go onclick="{onclick}">Submit Application</button></form>{more}</body>"""
BOX = '<iframe src="https://www.google.com/recaptcha/api2/anchor?k=1" width=300 height=78></iframe><textarea name="g-recaptcha-response" style="display:none"></textarea>'
SPIN = '<div class="cf-turnstile"></div><input type=hidden name="cf-turnstile-response">'
PICTURES = "document.body.insertAdjacentHTML('beforeend', '<iframe id=big src=https://www.google.com/recaptcha/api2/bframe?k=1 width=400 height=580></iframe>')"
THANKS = "<body><h1>Thank you for applying</h1></body>"


@pytest.fixture(scope="module")
def browser_():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture()
def site(browser_, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    s = SimpleNamespace(hidden=0, said=[], posts=[], do=[], page=browser_.new_page(), shots={}, html=FORM.format(red="", box=BOX, onclick="document.querySelector('#f').submit()", more=""), answer=THANKS)
    monkeypatch.setattr(person, "put_away", lambda: setattr(s, "hidden", s.hidden + 1))
    monkeypatch.setattr(runner, "SEEN", 50)
    monkeypatch.setattr(runner, "PERSON_WAIT", 3)
    monkeypatch.setattr(runner, "BACK_AFTER", 1)

    def serve(route):
        r = route.request
        if "jobs.example.test" not in r.url:
            return route.fulfill(content_type="text/html", body="<body></body>")
        if r.method == "POST":
            s.posts.append(r.url)
            return route.fulfill(content_type="text/html", body=s.answer)
        route.fulfill(content_type="text/html", body=s.html)
    s.page.route("**/*", serve)

    def call(page, what, button=None):
        s.said.append(what)
        if s.do:
            s.do.pop(0)(page)
    monkeypatch.setattr(runner, "_call_person", call)
    s.ctx = SimpleNamespace(headed=True, he_submits=True, started=time.time(), row={"id": "x", "company": "Acme"}, db_path=None, submit_clicked=False,
                            part_sent=False, code_active=False, profile={}, mode="submit")

    def go(adapter=None):
        s.page.goto("https://jobs.example.test/1")
        forms.traffic(s.page)
        adapter = adapter or Adapter()
        return runner._submit(s.page, adapter, adapter.submit_button(forms.snapshot(s.page, None)), s.ctx, [], [], lambda tag: s.shots.get(tag, lambda: None)())
    s.go = go
    yield s
    s.page.close()


def stop():
    (config.DATA_DIR / "locks" / "person.away").touch()


def at_the_last_look(monkeypatch, site, what):
    """他说“停”，程序看见了记号；就在这一刻他做了一件事。"""
    real, done = person.was_away, []

    def away(ctx):
        if (said := real(ctx)) and site.said and not done:
            done.append(what(site.page))
        return said
    monkeypatch.setattr(person, "was_away", away)
    return done


TICKED = "document.querySelector('[name=g-recaptcha-response]').value = 'ok'"


# ---- 1. 防重复投

def test_a_form_that_goes_out_with_the_tick_in_the_moment_of_the_stop(site, monkeypatch):
    """有的表勾完框自己就交了。框在 Google 的小窗里，主网页看不到这一下点击。"""
    done = at_the_last_look(monkeypatch, site, lambda page: page.evaluate(TICKED + ";" + SENDS))
    site.do = [lambda page: stop()]
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert done and site.posts


def test_a_form_that_goes_out_with_the_tick_as_the_five_minutes_end(site, monkeypatch):
    clock, late = time.time, []

    def now():
        if site.said and not late and clock() - site.began > 4:
            late.append(1)
            site.page.evaluate(TICKED + ";" + SENDS)
        return clock()
    site.do = [lambda page: setattr(site, "began", clock())]
    monkeypatch.setattr(runner, "PERSON_WAIT", 4)
    monkeypatch.setattr(runner, "time", SimpleNamespace(time=now, sleep=time.sleep, monotonic=time.monotonic))
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert late and site.posts


def pictures(site):
    site.html = FORM.format(red="", box="", onclick=PICTURES, more="")
    site.do = [lambda page: page.locator("#go").click()]


def fast(monkeypatch, times=20):
    began = time.time()
    monkeypatch.setattr(runner, "time", SimpleNamespace(time=lambda: began + (time.time() - began) * times, sleep=time.sleep, monotonic=time.monotonic))
    monkeypatch.setattr(runner, "PERSON_WAIT", 300)


def test_pictures_solved_just_as_the_time_runs_out(site, monkeypatch):
    """点了提交，弹出选图片，他慢慢选，最后一刻选完、表交出去了：不能记成没提交又放回名单。"""
    pictures(site), fast(monkeypatch)
    site.shots["after-submit"] = lambda: site.page.evaluate("document.querySelector('#big').remove();" + SENDS)
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert site.posts


def test_pictures_solved_the_form_sent_and_a_second_round_of_pictures(site, monkeypatch):
    """选完第一轮，表已经发出去；网站又弹第二轮，他没再选。"""
    pictures(site), fast(monkeypatch)
    n = []

    def solved(page):
        n.append(1)
        page.evaluate(f"setTimeout(() => {{ {SENDS} }}, 300)")
    site.do.append(solved)
    with pytest.raises(Unconfirmed, match="先查邮箱"):
        site.go()
    assert n and site.posts


def test_pictures_left_alone_are_still_put_back(site, monkeypatch):
    pictures(site), fast(monkeypatch)
    with pytest.raises(Blocked, match="申请没有提交；这份要你本人点"):
        site.go()
    assert not site.posts


# ---- 说“停”马上收起

def test_stop_while_pictures_stand_there_after_his_press(site, monkeypatch):
    """点了提交，弹出选图片，他不想选了，说“停”：窗口不能还在最前面待上五分钟。什么也没发出去，放回名单。"""
    pictures(site), fast(monkeypatch, 10)
    site.do.append(lambda page: stop())
    began = time.time()
    with pytest.raises(Blocked, match="申请没有提交；这份要你本人点"):
        site.go()
    assert time.time() - began < 15 and site.hidden == 1  # 钟快 10 倍：等满五分钟要 30 秒


def test_stop_as_the_pictures_are_solved(site, monkeypatch):
    pictures(site), fast(monkeypatch, 10)
    site.do.append(lambda page: (page.evaluate("document.querySelector('#big').remove();" + SENDS), stop()))
    with pytest.raises(Unconfirmed):
        site.go()
    assert site.posts


# ---- 3. 他真的走了

def test_a_check_that_solves_itself_is_not_him(site, monkeypatch):
    """Cloudflare 的框自己会转好、过一阵自己再转一次：没有人在，不能当成有人动过，一个接一个地弹。"""
    site.html = FORM.format(red="", box=SPIN, onclick="document.querySelector('#f').submit()",
                            more="<script>setTimeout(() => document.querySelector('[name=cf-turnstile-response]').value = 'ok', 1500)</script>")
    with pytest.raises(Blocked, match=r"申请没有提交"):
        site.go()
    assert person.was_away(site.ctx) and not site.posts


def test_a_check_that_renews_itself_does_not_keep_the_window_for_ever(site):
    site.html = FORM.format(red="", box=SPIN, onclick="document.querySelector('#f').submit()",
                            more="<script>setInterval(() => { const e = document.querySelector('[name=cf-turnstile-response]'); e.value = e.value ? '' : 'ok' }, 1000)</script>")
    began, page = time.time(), site.page
    real = page.wait_for_timeout

    def wait(ms):
        assert time.time() - began < 25, "窗口一直不收"
        real(ms)
    page.wait_for_timeout = wait
    with pytest.raises(Blocked, match="申请没有提交"):
        site.go()


def test_ticking_googles_box_is_him(site):
    site.do = [lambda page: page.evaluate(TICKED)]
    with pytest.raises(Blocked, match="动过这个窗口"):
        site.go()
    assert not person.was_away(site.ctx)


# ---- 登录页上等他点的窗口，说“停”也马上收

def test_stop_at_the_sign_in_page(site, monkeypatch):
    from jobagent.apply import accounts
    monkeypatch.setattr(runner, "PERSON_WAIT", 20)
    site.do = [lambda page: stop()]
    site.page.goto("https://jobs.example.test/1")
    began = time.time()
    with pytest.raises(Blocked, match="说了先停.*我是真人"):
        accounts.human_check(site.page, site.ctx, SimpleNamespace(name="Acme", key="acme", puzzle=""))
    assert time.time() - began < 10 and site.hidden == 1 and not site.posts


def test_the_tick_at_the_sign_in_page_still_goes_on(site):
    from jobagent.apply import accounts
    site.do = [lambda page: page.evaluate(TICKED)]
    site.page.goto("https://jobs.example.test/1")
    accounts.human_check(site.page, site.ctx, SimpleNamespace(name="Acme", key="acme", puzzle=""))
    assert not person.was_away(site.ctx) and site.hidden == 1


def test_an_old_stop_does_not_reach_this_calling(site, monkeypatch):
    """昨天说过的“停”不管今天这一轮。"""
    import os
    (config.DATA_DIR / "locks").mkdir(parents=True, exist_ok=True)
    stop()
    os.utime(config.DATA_DIR / "locks" / "person.away", (time.time() - 60, time.time() - 60))
    monkeypatch.setenv(person.SESSION, str(time.time() - 30))
    site.do = [lambda page: (page.evaluate(TICKED), page.locator("#go").click())]
    assert site.go().status == "submitted" and len(site.posts) == 1
