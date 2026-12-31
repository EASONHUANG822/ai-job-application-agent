"""The clicks only the applicant makes: several applications wait for one, their windows come forward one at a time.
Fictional employers, local pages, no network."""
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, shared
from jobagent.apply import answers, browser, forms, person, runner
from jobagent.apply.adapters import Adapter, Blocked, Failed, Greenhouse, Unconfirmed


class Page:
    def wait_for_timeout(self, ms):
        time.sleep(ms / 1000 / 10)


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(person, "put_away", lambda: None)


def ctx(**kw):
    return SimpleNamespace(**{"headed": True, "started": time.time(), "row": {"company": "Acme"}} | kw)


def test_one_window_at_a_time():
    log, at_once = [], []

    def application(n):
        c = ctx()
        with person.turn(Page(), c):
            log.append(n)
            at_once.append(shared.hold("person"))
            time.sleep(0.05)
            assert log[-1] == n  # nobody else came forward meanwhile
        assert c.person_turn is None
    threads = [threading.Thread(target=application, args=(n,)) for n in range(5)]
    [t.start() for t in threads], [t.join(20) for t in threads]
    assert sorted(log) == list(range(5)) and at_once == [None] * 5


def test_nothing_waits_when_nobody_watches_and_the_turn_is_taken_once():
    mine = shared.hold("person")
    with person.turn(Page(), ctx(headed=False)):
        pass
    mine.release()
    c = ctx()
    person.take(Page(), c)
    held = c.person_turn
    person.take(Page(), c)  # Submit already had it when the check came up
    assert held and c.person_turn is held
    person.leave(c), person.leave(c)
    assert shared.hold("person")


def test_when_nobody_came_the_others_stay_behind_but_a_later_start_asks_again():
    waiting, front = ctx(started=time.time() - 60), ctx(started=time.time() - 60)
    person.take(Page(), front)
    said = []

    def other():
        try:
            person.take(Page(), waiting)
        except Blocked as e:
            said.append(str(e))
    t = threading.Thread(target=other)
    t.start()
    time.sleep(0.1)
    person.nobody_came()
    t.join(20)
    person.leave(front)
    assert said and "没有点" in said[0] and "我是真人" in said[0]  # the words 找岗位 knows: put back, and listed again next time
    with pytest.raises(Blocked):
        person.take(Page(), ctx(started=time.time() - 60))
    assert (free := shared.hold("person")) and not free.release()
    person.take(Page(), later := ctx(started=time.time() + 1))
    assert later.person_turn


def test_stop_also_reaches_a_program_that_was_only_just_starting(monkeypatch):
    """Its application is begun after he said so; what counts is when 找岗位/together.py began to call him."""
    called = time.time() - 60
    person.nobody_came()
    late = ctx(started=time.time() + 1)
    assert not person.was_away(late)
    monkeypatch.setenv(person.SESSION, str(called))
    with pytest.raises(Blocked):
        person.take(Page(), late)
    monkeypatch.setenv(person.SESSION, str(time.time() + 1))  # called again later
    assert not person.was_away(ctx(started=time.time() + 2))


@pytest.mark.parametrize("which", ["box", "page"])
def test_stop_while_the_program_still_sends_itself(tab, monkeypatch, which):
    """Workday, and a check over the whole page: nothing has been sent there yet either."""
    tab.set_content(BOX)
    monkeypatch.setattr(runner, "_call_person", lambda page, what: person.nobody_came())
    c, began = ctx(person_checks=0), time.time()
    with pytest.raises(Blocked, match="说了先停.*没有提交.*我是真人") as e:
        runner._person_ticks_box(tab, Adapter(), c, lambda tag: None) if which == "box" else runner._person_passes_check(tab, Adapter(), c, lambda tag: None)
    assert type(e.value) is Blocked and time.time() - began < 10 and c.person_turn is None  # no Walled: that would rest the whole system


def test_a_window_that_was_called_hides_again(monkeypatch):
    monkeypatch.undo()
    hidden, window = [], type("Window", (), {"called": True, "pid": 7})()
    monkeypatch.setattr(browser, "hide", hidden.append)
    monkeypatch.setattr(browser, "shown", {window})
    browser.put_away(), browser.put_away()
    assert hidden == [7] and not window.called


BOX = ("<div style='height:3000px'></div><form><input><input><input><iframe src='https://www.google.com/recaptcha/api2/anchor' width=300 height=78></iframe>"
       "<textarea name=g-recaptcha-response style='display:none'></textarea></form><div style='height:3000px'></div>")


@pytest.fixture(scope="module")
def tab():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
        page.goto("https://jobs.example.test/1")
        yield page
        b.close()


def test_the_box_is_in_the_middle_of_the_window_and_rings_once(tab, monkeypatch):
    tab.set_content(BOX)
    ran = []
    monkeypatch.setattr(runner.sys, "platform", "darwin")
    monkeypatch.setattr(runner, "bring_forward", lambda: ran.append("front"))
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **kw: ran.append("notice"))
    runner._call_person(tab, "x")
    middle = tab.evaluate("(() => { const r = document.querySelector('iframe').getBoundingClientRect(); return (r.top + r.bottom) / 2 / innerHeight; })()")
    assert 0.3 < middle < 0.7 and ran == ["front", "notice"]
    person.came()
    runner._call_person(tab, "y")
    assert ran == ["front", "notice", "front"]


def test_time_running_out_is_told_to_the_others(tab, monkeypatch):
    tab.set_content(BOX)
    monkeypatch.setattr(runner, "PERSON_WAIT", 1)
    monkeypatch.setattr(runner, "_call_person", lambda page, what: None)
    c = ctx()
    with pytest.raises(Blocked, match="没有点"):
        runner._person_ticks_box(tab, Adapter(), c, lambda tag: None)
    assert person.was_away(c) and c.person_turn is None


@pytest.mark.parametrize("ticked", [False, True])
def test_submit_waits_for_its_turn_unless_the_box_is_ticked_already(tab, monkeypatch, ticked):
    """Dayforce's check comes up after the click and runs out while another window is in front."""
    tab.set_content(BOX if ticked else "<form><input><input><input></form>")
    if ticked:
        tab.evaluate("document.querySelector('textarea').value = 'ok'")
    had, c = [], ctx()

    def press(*a):
        had.append(c.person_turn is not None if hasattr(c, "person_turn") else False)
        raise Failed("x")
    monkeypatch.setattr(runner, "_press_submit", press)
    with pytest.raises(Failed):
        runner._submit(tab, Adapter(), {}, c, [], [], lambda tag: None)
    assert had == [not ticked] and shared.hold("person")
    assert forms.snapshot(tab, None).captcha_box == ("done" if ticked else "")


@pytest.mark.parametrize("page", ["apply", "details"])
def test_jazzhr_choices_are_one_question(tab, page):
    """Its boxes have a name each: "How did you hear about this position?" was seven required questions (Direct Agents). The
    page under /apply/jobs/details has other names for the same rows."""
    boxes = "".join(f"<label class=checkbox for=resumator-checkbox-7-{n}><input type=checkbox class=resumator-questionnaire-checkbox name=resumator-checkbox-7-{n} id=resumator-checkbox-7-{n} value='{v}'> {v}</label>"
                    for n, v in enumerate(("LinkedIn", "Company Website", "Other"), 1))
    tab.set_content(f"""<form id=form_submit_new_resume><div class=form-group><label for=resumator-firstname-value>First Name *</label><input id=resumator-firstname-value></div>
      <div class=form-group><label class=control-label id=resumator-questionnaire-q7-label for=resumator-questionnaire-q7>How did you hear about this position? <i class=asterisk>*</i></label>
      <input type=hidden class=resumator-questionnaire-checkbox-answer id=resumator-questionnaire-q7>{boxes}</div></form>""" if page == "apply" else f"""<form id=form_submit_new_resume>
      <div class=resumator-field-wrapper><div class=resumator-label>First Name*</div><div class=resumator-input><input id=resumator-firstname-value></div></div>
      <div class=resumator-field-wrapper id=resumator-q7><div class=resumator-label id=resumator-q7-label>How did you hear about this position?*</div>
      <div class=resumator-input><input type=hidden class=resumator-questionnaire-checkbox-answer id=resumator-questionnaire-q7>{boxes}</div></div></form>""")
    fields = forms.snapshot(tab, None).fields
    assert [(f["kind"], f["label"], f["required"], f.get("options")) for f in fields if f["kind"] != "text"] == [
        ("checkbox", "How did you hear about this position?", True, ["LinkedIn", "Company Website", "Other"])]


def test_words_beside_an_unlabelled_choice_are_its_name(tab):
    """JazzHR's details page: the veteran choices were read as "1", "2" and "0"."""
    tab.set_content("""<form><input id=n><div class=resumator-field-wrapper><div class=resumator-label>Veteran status</div><div class=resumator-input>
      <input type=radio name=v value=1> I IDENTIFY AS A PROTECTED VETERAN<br><input type=radio name=v value=2> I AM NOT A PROTECTED VETERAN<br><input type=radio name=v value=0> I DON’T WISH TO ANSWER</div></div>
      <div>Years <input type=radio name=y value=1><input type=radio name=y value=2></div><div>Shift <input type=radio name=s value=day> 9 to 5<input type=radio name=s value=night> late</div></form>""")
    assert [f["options"] for f in forms.snapshot(tab, None).fields if f["kind"] == "radio"] == [
        ["I IDENTIFY AS A PROTECTED VETERAN", "I AM NOT A PROTECTED VETERAN", "I DON’T WISH TO ANSWER"], ["1", "2"], ["day", "night"]]


@pytest.mark.parametrize("html", ["Yes <input type=radio name=q value=1> No <input type=radio name=q value=0>", "1 <input type=radio name=q value=1> 2 <input type=radio name=q value=2> 3 <input type=radio name=q value=3>",
                                  "Yes <input type=radio name=q value=1> No <input type=radio name=q value=0> Are you 18?", "<input type=radio name=q value=1><input type=radio name=q value=2> (2 = more)"])
def test_words_in_front_of_a_choice_never_name_the_one_before(tab, html):
    """"Yes ( ) No ( )": the first button was called "No", and choosing No ticked Yes."""
    tab.set_content(f"<form><input id=n><label>Do you need sponsorship?</label><div>{html}</div><input id=m></form>")
    [f] = [f for f in forms.snapshot(tab, None).fields if f["kind"] == "radio"]
    assert all(o.isdigit() for o in f["options"]), f["options"]


def test_the_window_goes_back_as_soon_as_the_check_after_the_click_is_done(tab, monkeypatch):
    """Dayforce's comes up after Submit. The next window may come while this one waits for its confirmation page."""
    tab.set_content("""<form><input value=a><input value=b><input value=c><button id=go type=button onclick="
      const f = document.createElement('iframe'); f.src = 'https://newassets.hcaptcha.com/captcha/v1/x'; f.width = 400; f.height = 500; document.body.append(f)">Submit</button></form>""")
    c, log = ctx(db_path=None, submit_clicked=False, part_sent=False, code_active=False, row={"id": "j1", "company": "Acme"}), []

    def called(page, what):
        log.append(("called", c.person_turn is not None))
        page.evaluate("document.querySelector('iframe').remove(); fetch('/apply', {method: 'POST', body: 'x'}).catch(() => 0); setTimeout(() => { document.body.innerHTML = '<h1>Thank you for applying!</h1>' }, 5000)")
    monkeypatch.setattr(runner, "_call_person", called)
    real = person.leave
    monkeypatch.setattr(person, "leave", lambda x: (log.append(("back", x.person_turn is not None, "Thank you" in tab.content())), real(x)))
    snap = forms.snapshot(tab, None)
    out = runner._submit(tab, Adapter(), next(b for b in snap.buttons if b["text"] == "Submit"), c, [], [], lambda tag: None)
    assert out.status == "submitted" and log == [("called", True), ("back", True, False), ("back", False, True)] and person.just_clicked()


def test_a_code_typed_by_hand_gets_the_window_forward(tab, monkeypatch):
    """The thread that keeps the window hidden put it away again at once."""
    ran = []
    monkeypatch.setattr(runner.sys, "platform", "darwin")
    monkeypatch.setattr(runner, "bring_forward", lambda: ran.append("front"))
    runner._hand_over_code(tab, [], datetime.now(timezone.utc), ctx(profile={}))
    assert ran == ["front"]


CHECK = "<iframe id=ch src='https://newassets.hcaptcha.com/captcha/v1/x' width=400 height=500></iframe>"
ASKS = f"""<script>const show = () => document.body.insertAdjacentHTML('beforeend', `{CHECK}`), hide = () => document.getElementById('ch')?.remove(),
  send = (says) => fetch('/apply', {{method: 'POST', body: 'x'}}).then(() => {{ document.body.innerHTML = says }})</script>
  <form><input value=a><input value=b><input value=c><button type=button onclick="show()">Submit</button></form>"""


def press(tab, monkeypatch, html, c, called, speed=1):
    """The whole submit step. called: what the person does in the window; speed: how much faster the program's clock runs."""
    tab.goto("https://jobs.example.test/1"), tab.set_content(html)
    began = time.time()
    monkeypatch.setattr(runner, "time", SimpleNamespace(time=lambda: began + (time.time() - began) * speed, sleep=time.sleep, monotonic=time.monotonic))
    monkeypatch.setattr(runner, "_call_person", lambda page, what: called(page))
    c.__dict__.update(db_path=None, submit_clicked=False, part_sent=False, code_active=False, row={"id": "j1", "company": "Acme"})
    snap = forms.snapshot(tab, None)
    return runner._submit(tab, Adapter(), next(b for b in snap.buttons if b["text"] == "Submit"), c, [], [], lambda tag: None)


TICKED = """<form><input value=a><input value=b><input value=c><iframe src='https://www.google.com/recaptcha/api2/anchor' width=304 height=78></iframe>
  <textarea name=g-recaptcha-response style='display:none'>ok</textarea><button type=button onclick="setTimeout(() => { document.body.innerHTML = '<h1>Thank you for applying!</h1>' }, 4000)">Submit</button></form>"""


@pytest.mark.parametrize("away", [False, True])
def test_a_ticked_box_is_no_new_check_while_the_site_is_sending(tab, monkeypatch, away):
    """The box stays on the page until the answer comes. It called the person again; and when another window had just run out of time, an application the site
    thanked for was put back as "not sent"."""
    front, called = shared.hold("person") if away else None, []
    if away:
        threading.Timer(2.5, lambda: (person.nobody_came(), front.release())).start()
    assert press(tab, monkeypatch, TICKED, ctx(started=time.time() - 60), called.append).status == "submitted" and not called


def test_a_check_that_only_changes_its_pictures_keeps_the_window_in_front(tab, monkeypatch):
    c, solved = ctx(), []

    def person_at_it(page):
        page.evaluate("setTimeout(hide, 500); setTimeout(show, 3500)")
        monkeypatch.setattr(tab, "wait_for_timeout", lambda ms, real=type(tab).wait_for_timeout: (real(tab, ms), solve())[0], raising=False)

    def solve():
        if not solved and tab.locator("#ch").count() and time.time() - began > 5 and c.person_turn:  # only a window in front can be clicked in
            solved.append(1), tab.evaluate("hide(); send('<h1>Thank you for applying!</h1>')")
    began = time.time()
    assert press(tab, monkeypatch, ASKS, c, person_at_it, speed=10).status == "submitted" and solved


def test_a_check_that_was_passed_never_ends_as_nothing_sent(tab, monkeypatch):
    """The form went out, the site's words are new to us: that is for the mailbox, or the job is applied to twice."""
    c = ctx()
    with pytest.raises(Unconfirmed, match="可能已经提交"):
        press(tab, monkeypatch, ASKS, c, lambda page: page.evaluate("setTimeout(() => { hide(); send('<h1>All set, Alex.</h1>') }, 1500)"), speed=20)
    assert not person.was_away(c) and person.just_clicked()


def test_a_check_that_runs_out_by_itself_is_nobody_there(tab, monkeypatch):
    c, front = ctx(started=time.time() - 60), []
    monkeypatch.setattr(person, "came", lambda: front.append("came"))
    with pytest.raises(Blocked, match="没有完成"):
        press(tab, monkeypatch, ASKS, c, lambda page: page.evaluate("setTimeout(hide, 3000)"), speed=20)
    assert person.was_away(c) and not front


def test_an_unattended_greenhouse_application_never_waits_for_the_persons_window(monkeypatch):
    monkeypatch.setattr(runner, "forms", SimpleNamespace(snapshot=lambda page, root=None: SimpleNamespace(captcha_box="")))
    monkeypatch.setattr(runner, "_press_submit", lambda *a: "sent")
    front, c = shared.hold("person"), ctx()
    assert runner._submit(Page(), Greenhouse(), {}, c, [], [], None) == "sent"  # it holds the turn for the emailed codes meanwhile
    front.release()


def test_the_window_called_while_it_is_being_hidden_comes_back(monkeypatch, tmp_path):
    s, now = browser.BrowserSession(tmp_path), ["front"]
    s.pid = 7
    monkeypatch.setattr(browser, "shown", {s})
    monkeypatch.setattr(browser, "front_pid", lambda: 7 if now[-1] == "front" else 0)
    monkeypatch.setattr(browser, "hide", lambda pid: (time.sleep(0.3), now.append("hidden")))
    monkeypatch.setattr(browser, "subprocess", SimpleNamespace(run=lambda *a, **k: now.append("front")))
    threading.Thread(target=s._stay_hidden, daemon=True).start()
    time.sleep(0.2)
    browser.bring_forward()
    time.sleep(0.6)
    s._over.set()
    assert now[-1] == "front" and "hidden" in now


@pytest.mark.parametrize("label, said, fills", [
    ("Do you require visa sponsorship?", ["No"], True), ("Do you require visa sponsorship?", ["Yes"], False), ("Are you legally authorized to work in the United States?", ["No"], False),
    ("Are you willing and able to work onsite 4-days per week?", ["Yes"], True), ("Are you willing and able to work onsite 4-days per week?", ["Yes", "No"], False)])
def test_yes_and_no_as_two_boxes_are_checked_like_one_choice(monkeypatch, tmp_path, label, said, fills):
    """JazzHR: what a list held was looked at by none of the checks, and both boxes could be ticked."""
    monkeypatch.setattr(answers, "extra_answers", lambda: ())
    monkeypatch.setattr(answers, "_shareable", lambda f: False)
    monkeypatch.setattr(answers, "resume_text", lambda path: "Python, SQL")
    llm = SimpleNamespace(json_chat=lambda system, user, max_tokens: {"answers": {"q": {"value": said, "basis": "fact"}}})
    f = {"id": "q", "kind": "checkbox", "label": label, "required": True, "options": ["Yes", "No"], "option_ids": ["a", "b"], "value": [], "nth": 0}
    out = answers.plan([f], llm, config.profile(), {"id": "1", "company": "Acme", "title": "Data Intern", "category": "DATA", "resume": "SDE", "url": "https://acme.applytojob.com/apply/x"}, tmp_path / "resume.pdf")
    assert (not out.conflicts and not out.unknown and [it.value for it in out.items] == [said]) is fills
