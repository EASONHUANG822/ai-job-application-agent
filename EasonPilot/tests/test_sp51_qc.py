"""第 44 批之一，质检另写的：JazzHR 退回来的表。只有本机的假网站和虚构的人。"""
from types import SimpleNamespace

import pytest
from test_he_submits import browser_ as _shared  # noqa: F401
from test_he_submits import FORM as PLAIN, SEND, site, tick, tick_and_press  # noqa: F401
from test_jazzhr import BASE, PAGE, RED, browser_, snap  # noqa: F401

from jobagent.apply import answers, forms, runner
from jobagent.apply.adapters import Unconfirmed
from jobagent.apply.ats_jazzhr import JazzHR

SENT = "<script>location.replace('/apply/confirm/AbC123xYz9')</script>"
MINE = '<div class=form-group><label><input type=checkbox id=mine name=mine {}> I certify that everything in this application is true</label></div>'
HIS = '<div class=form-group><label><input type=checkbox id=his name=his {}> Send me text messages about other jobs at Acme</label></div>'


def draw(red="", one="checked", two="checked", mine="checked", his="", first="Alex"):
    return PAGE.format(first=first, red=RED.format(red) if red else "", one=one, two=two).replace("<iframe", MINE.format(mine) + HIS.format(his) + "<iframe", 1)


@pytest.fixture
def jazz(browser_, tmp_path, monkeypatch):  # noqa: F811
    cv = tmp_path / "Resume_Alex_Rivera.pdf"
    cv.write_bytes(b"%PDF-1.4 fictional")
    monkeypatch.setattr(runner, "resolve_file", lambda profile, row, what, accept: cv if what == "resume" else None)
    monkeypatch.setattr(answers, "resume_text", lambda path: "Alex Rivera Intern at Example Co")
    for name, n in (("SEEN", 50), ("PERSON_WAIT", 5), ("BACK_AFTER", 1), ("LATE_SECONDS", 1), ("COVER_SECONDS", 1)):
        monkeypatch.setattr(runner, name, n)
    monkeypatch.setattr(runner.person, "put_away", lambda: None)
    s = SimpleNamespace(page=browser_.new_page(), replies=[SENT], posts=[], said=[], do=[], held=[], confirm="<h2>Danke</h2>", other="<h1>Jobs</h1>")

    def serve(route):
        r = route.request
        if "applytojob.com" not in r.url:
            return route.fulfill(content_type="text/html", body="<body></body>")
        if r.method == "POST":
            s.posts.append(r.post_data_buffer or b"")
            body = s.replies.pop(0)
            return s.held.append(route) if body is None else route.fulfill(content_type="text/html", body=body)
        route.fulfill(content_type="text/html", body=s.confirm if "/confirm/" in r.url else s.other if r.url.endswith("/apply/jobs") else draw())
    s.page.route("**/*", serve)

    def call(p, what, button=None):
        s.said.append(what)
        if s.do:
            s.do.pop(0)(p)
    monkeypatch.setattr(runner, "_call_person", call)

    def go():
        s.page.goto(BASE + "AbC123xYz9")
        s.page.locator("#resumator-resume-value").set_input_files(str(cv))
        ctx = SimpleNamespace(headed=True, he_submits=True, started=0, row={"id": "x", "company": "Acme"}, db_path=None, submit_clicked=False, part_sent=False, code_active=False, profile={}, mode="submit")
        qa = [{"label": "Resume", "kind": "file", "value": "resume", "error": None},
              {"label": next(f["label"] for f in forms.snapshot(s.page, None).fields if "certify" in f["label"]), "kind": "checkbox_single", "value": "勾选", "error": None}]
        a = JazzHR()
        return runner._submit(s.page, a, a.submit_button(forms.snapshot(s.page, None)), ctx, qa, [], lambda tag: None)
    s.go = go
    yield s
    s.page.close()


def send(p):
    p.evaluate("document.querySelector('[name=g-recaptcha-response]').value = 'ok'")
    p.locator("#resumator-submit-resume").click()


def forget(p):
    p.locator("#resumator-submit-resume").click()


BAD = "Invalid file type, please select a .pdf"


# ---- 会重复投的 ----
def test_a_slow_answer_is_no_second_refusal(jazz, monkeypatch):
    """第二次点了以后网站回得慢：页面上还是上一次的红字。不能说“没交上，再点一次”。"""
    monkeypatch.setattr(forms._Traffic, "quiet", lambda self, ms: True)  # 二十秒没有回音，它就不等了
    by_itself = draw(BAD).replace("document.querySelector('form').submit()", "fetch('/apply/AbC123xYz9', {method: 'POST', body: 'x'}).then(() => location.replace('/apply/confirm/AbC123xYz9'))")
    jazz.replies = [by_itself, None]

    def later(p):
        send(p)
        wait, n = p.wait_for_timeout, []

        def then(ms):
            n.append(1)
            wait(ms)
            if len(n) == 6:
                jazz.held.pop().fulfill(content_type="text/html", body="ok")
        p.wait_for_timeout = then
    jazz.do = [send, later] + [lambda p: None] * 3
    assert jazz.go().status == "submitted"
    assert len(jazz.posts) == 2 and len(jazz.said) == 2


def test_pressed_again_while_the_files_go_in(jazz, monkeypatch):
    """退回来的是一张新网页；程序正在补简历，他已经又点了，也交上了：不再叫他点。"""
    jazz.replies = [draw(BAD), SENT]
    real, once = runner._files_again, []

    def meanwhile(page, *a):
        out = real(page, *a)
        if not once:
            once.append(1)
            send(page)
            page.wait_for_url("**/confirm/**")
        return out
    monkeypatch.setattr(runner, "_files_again", meanwhile)
    jazz.do = [send, send]
    assert jazz.go().status == "submitted" and len(jazz.posts) == 2 and len(jazz.said) == 1


# ---- 没交上却记成投成 ----
def test_a_list_of_jobs_that_thanks_everybody(jazz):
    """点的时候岗位关了，网站跳到岗位列表，上面写着“Thank you for your interest in Acme”。"""
    jazz.replies = ["<script>location.replace('/apply/jobs')</script>"]
    jazz.other = "<h1>Careers</h1><p>Thank you for your interest in Acme!</p><a href='/apply/x'>Intern</a>"
    jazz.do = [send]
    with pytest.raises(Unconfirmed):
        jazz.go()


def test_only_words_about_the_application_count():
    a = JazzHR()
    assert not a.is_success(snap("Thank you for your interest in Acme. Open positions:"))
    assert not a.is_success(snap("Your application has been received.", BASE + "jobs"))
    assert not a.is_success(snap("Hiring for this position has been put on hold at this time. Thank you for applying."))
    assert a.is_success(snap("Your application was successfully submitted. Thank you!")) and a.is_success(snap("Thanks for applying!"))


def test_kind_words_are_not_taken_after_half_a_minute_either(site):  # noqa: F811
    """第 43 批漏的：30 秒以后再看的那几眼。没有勾选框、没有红字的表，上面写着“Thank you for your interest”。"""
    page = PLAIN.format(red="", more="", onclick="fetch('/apply', {method: 'POST', body: 'x'})").replace("google.com/recaptcha", "x.test").replace("<form ", "<p>Thank you for your interest in Acme.</p><form ", 1)
    site.html = page
    site.do = [lambda p: p.locator("#go").click()]
    real = runner.time.time
    pressed = []
    site.page.on("request", lambda r: pressed.append(real()) if r.method == "POST" else None)
    runner_time = SimpleNamespace(time=lambda: real() + (40 if pressed and real() - pressed[0] > 5 else 0), sleep=runner.time.sleep, monotonic=runner.time.monotonic)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(runner, "time", runner_time)
        m.setattr(runner, "LATE_SECONDS", 3)
        with pytest.raises(Unconfirmed):
            site.go()


# ---- 简历：文件和文字不能两样都交 ----
def look(jazz, seen):
    return lambda p: seen.append((p.evaluate("document.querySelector('#resumator-resume-value').files.length"), len(p.locator("#resumator-resumetext-value").input_value())))


def test_forgetting_the_box_after_the_text_brings_no_file_back(jazz):
    jazz.replies = [draw(BAD), draw(BAD), SENT]
    seen = []
    see = look(jazz, seen)
    jazz.do = [send, send, lambda p: (see(p), forget(p)), lambda p: (see(p), send(p))]
    assert jazz.go().status == "submitted"
    n = len("Alex Rivera Intern at Example Co")
    assert seen == [(0, n), (0, n)] and b"Resume_Alex_Rivera.pdf" not in jazz.posts[2] and b"Intern at Example Co" in jazz.posts[2]


def test_a_form_given_back_with_the_text_in_it(jazz):
    """贴了文字还退回来，文字网站替他留着：也不补文件。"""
    kept = draw("Please fix the highlighted errors").replace("</textarea></div></div>", "Alex Rivera Intern at Example Co</textarea></div></div>", 1).replace('<div id=up>', '<div id=up style="display:none">').replace('<div id=text style="display:none">', '<div id=text>')
    jazz.replies = [draw(BAD), draw(BAD), kept, SENT]
    seen = []
    jazz.do = [send, send, send, lambda p: (look(jazz, seen)(p), send(p))]
    assert jazz.go().status == "submitted" and seen == [(0, len("Alex Rivera Intern at Example Co"))]


# ---- 他自己改掉的，不替他改回来 ----
def test_what_he_takes_out_in_the_same_page_stays_out(jazz):
    """退回来以后他去掉一个勾，忘了点“我是真人”就提交：表没动，程序不能把那个勾补回去。"""
    jazz.replies = [draw("Please fix the highlighted errors"), SENT]
    left = []
    jazz.do = [send, lambda p: (p.locator("[name=q7-2]").uncheck(), forget(p)), lambda p: (left.append(p.locator("[name=q7-2]").is_checked()), send(p))]
    assert jazz.go().status == "submitted" and left == [False]


def test_a_statement_he_ticked_himself_is_his_to_tick_again(jazz):
    jazz.replies = [draw("Please fix the highlighted errors", two="", mine="", his=""), SENT]
    state = []
    jazz.do = [lambda p: (p.locator("#his").check(), p.wait_for_timeout(50), setattr(jazz, "go_on", 1)), ]
    # 他先勾上自己的那一格，等程序看过一眼，再提交
    real = JazzHR.is_success
    looks = []

    def later(self, s):
        if getattr(jazz, "go_on", 0) and not jazz.posts and "/confirm/" not in s.url:
            looks.append(1)
            if len(looks) == 3:
                send(jazz.page)
        return real(self, s)
    with pytest.MonkeyPatch.context() as m:
        m.setattr(JazzHR, "is_success", later)
        jazz.do.append(lambda p: (state.append([p.locator(x).is_checked() for x in ("[name=q7-2]", "#mine", "#his")]), send(p)))
        assert jazz.go().status == "submitted"
    assert state == [[True, True, False]]
