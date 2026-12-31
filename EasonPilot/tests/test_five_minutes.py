"""Never more than five minutes stuck in one place; an online test is marked and skipped."""
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import claude_code, config, llm
from jobagent.apply import adapters, answers, browser, forms, runner, timing


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(timing, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(timing, "sink", None)
    timing.start({"id": "j", "company": "A", "title": "T", "ats": "workday"}, "submit")
    yield now
    timing.stop("failed")


def test_a_step_without_progress_is_given_up_and_one_with_progress_is_not(clock):
    me = threading.get_ident()
    timing.mark("填")
    clock[0] += 280
    timing.mark("填")   # the next field of the same step
    clock[0] += 280
    assert timing.still(me, 290, 900) == ""
    clock[0] += 20
    assert timing.still(me, 290, 900) == "「填」这一步 5 分钟没有进展"
    timing.mark("等本人点")
    clock[0] += 599
    assert timing.still(me, 290, 900) == ""    # the applicant is at the window
    timing.mark("翻页")
    assert timing.still(me, 290, 900) == ""    # nor does that time count afterwards
    for _ in range(2):
        clock[0] += 200
        timing.mark("翻页")
    assert timing.still(me, 290, 900).startswith("整份已经 16 分钟") and timing.still(me + 1, 290, 900) == ""


def test_a_job_given_up_is_not_remembered_for_the_next_one(clock):
    timing.give_up(threading.get_ident(), "卡住了")
    assert timing.given_up() == "卡住了"
    timing.stop("failed")
    assert timing.given_up() == "" and timing.still(threading.get_ident(), 0, 0) == ""
    timing.start({"id": "k", "company": "B", "title": "T", "ats": "workday"}, "submit")
    assert timing.given_up() == ""


@pytest.mark.parametrize("clicked, status", [(False, "failed"), (True, "unconfirmed")])
def test_a_page_that_waits_forever_is_ended_and_the_next_job_can_go_on(tmp_path, monkeypatch, clicked, status):
    """With the real browser. Before Submit nothing was sent; after it, look in the mailbox."""
    monkeypatch.setattr(browser, "LOOK_SECONDS", 0.3), monkeypatch.setattr(browser, "STILL_SECONDS", 1.5), monkeypatch.setattr(timing, "sink", None)
    waits = {"on": True}

    class Slow(adapters.Adapter):
        name = "slow"

        def open(self, page, row, ctx, snapshot):
            page.goto("data:text/html,<p>hello</p>")
            if waits["on"]:
                ctx.submit_clicked = clicked
                page.wait_for_selector("#never", timeout=30_000)
            raise adapters.Skip("好的")
    monkeypatch.setattr(runner, "adapter_for", lambda *a, **k: Slow())
    row = {"id": "j", "company": "A", "title": "T", "ats": "slow", "url": "https://example.invalid/x", "resume": "SDE"}
    ctx = runner.ApplyContext(llm=None, profile=config.profile(), mode="submit", mailbox=None, credentials=None, shots_dir=tmp_path)
    with browser.BrowserSession(tmp_path / "p") as session:
        timing.start(row, "submit")
        began = time.monotonic()
        out = runner.apply_job(session, row, ctx)
        timing.stop(out.status, out.reason)
        assert out.status == status and time.monotonic() - began < 15
        assert clicked or "没有进展" in out.reason
        waits["on"], ctx.submit_clicked = False, False
        timing.start(row, "submit")
        out = runner.apply_job(session, row, ctx)
        timing.stop(out.status, out.reason)
        assert (out.status, out.reason) == ("skip", "好的")


def test_claude_is_not_waited_for_a_third_time(monkeypatch):
    monkeypatch.setattr(config, "settings", lambda: {"llm": {"provider": "claude_code"}})
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    asked = []

    def ask(system, user, model, effort="medium", timeout=0):
        asked.append(timeout)
        raise claude_code.Silent("没有回答")
    monkeypatch.setattr(claude_code, "ask", ask)
    with pytest.raises(llm.Throttled, match="两次没有回答"):
        llm.LLM().quick.json_chat("s", "u")
    with pytest.raises(llm.Throttled):
        llm.LLM().json_chat("s", "u")
    assert asked == [100, 100, claude_code.TIMEOUT, claude_code.TIMEOUT]


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page()
        b.close()


@pytest.mark.parametrize("bar, title, test", [
    ("current step 5 of 8\nTake Assessment", "Data Intern", True), ("current step 5 of 8 Assessments", "Data Intern", True),
    ("current step 4 of 8\nApplication Questions", "Risk Assessment Intern", False), ("current step 7 of 8 Self Identify", "Data Intern", False),
    ("Disability Self-Assessment", "Data Intern", False), ("", "Assessment Analyst", False)])
def test_the_online_test_is_recognised_by_the_step_never_by_the_job_title(page, bar, title, test):
    now = f"<li data-automation-id='progressBarActiveStep'>{bar}</li>" if bar else ""
    page.set_content(f"<h1>{title}</h1><ul>{now}<li>Take Assessment</li></ul><h2>{title}</h2>")
    assert adapters.Workday().assessment(page) is test and adapters.Adapter().assessment(page) is False


def planned(field, said):
    """The plan when the planner answers `said`."""
    model = SimpleNamespace(json_chat=lambda *a, **k: {"answers": {field["id"]: {"value": said, "basis": "fact"}}})
    model.quick = model
    return answers.plan([field], model, config.profile(), {"company": "A", "title": "T"}, Path("resume.pdf"), {})


def test_a_minor_left_in_a_saved_draft_is_taken_out(page, monkeypatch):
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "")
    page.set_content('<label for=a>Degree Minor(s):</label><input id=a value="Computer Science"><br><label for=b>Name of your favourite project</label><input id=b value="Al">')
    fields = {f["label"]: f for f in forms.snapshot(page, "body").fields}
    minor, other = (next(f for name, f in fields.items() if name.startswith(x)) for x in ("Degree", "Name of"))
    assert [(i.value, i.basis) for i in planned(minor, "").items] == [("", "clear")]
    assert planned(other, "").items == []   # other boxes keep what the site put there


def test_a_short_list_of_sources_is_read_once_not_searched_for_every_allowed_name(page, monkeypatch):
    """Seven sources, twelve allowed names typed one after the other, three minutes."""
    monkeypatch.setattr(config, "heard_options", lambda company="": ["Social Media", "Other", "MyGreenhouse Jobs"])
    tried = []
    monkeypatch.setattr(forms, "_fill_combobox_once", lambda page, f, v, school, pick=None: tried.append(v))
    f = {"id": "h", "label": "How did you hear about this opportunity?", "editable": True, "option_count": 7,
         "options": ["LinkedIn", "Referral", "Campus Recruiting", "Indeed", "Conference", "MyGreenhouse Jobs", "Career Fair"]}
    assert forms._fill_combobox(page, dict(f), "Other") is None and tried == ["MyGreenhouse Jobs"]
    tried.clear()
    err = forms._fill_combobox(page, {**f, "options": f["options"][:5], "option_count": 5}, "Other")
    assert "没有允许选的来源" in err and "Campus Recruiting" in err and tried == []
    forms._fill_combobox(page, {**f, "options": f["options"][:5], "option_count": 60}, "Other")   # a long list may show only a part
    assert tried


def test_the_applicants_own_time_does_not_count(clock):
    """They were told ten minutes; the page was closed after 290 s, or right after they had passed the check."""
    me = threading.get_ident()
    for step, seconds in (("等本人点", 200), ("读表单", 580)):
        clock[0] += seconds
        assert timing.still(me, 290, 900) == ""
        timing.mark(step)
    clock[0] += 250
    assert timing.still(me, 290, 900) == ""  # 450 s of its own
    timing.mark("填")
    clock[0] += 280
    timing.mark("提交前核对")
    clock[0] += 200
    assert "整份" in timing.still(me, 290, 900)


@pytest.mark.parametrize("label, said, typed", [("What is your current GPA?", "3.82/4.00", "3.82"), ("GPA / Scale", "3.82/4.00", "3.82/4.00"),
                                                ("Cumulative GPA (out of 4.0)", "3.82/4.00", "3.82/4.00"), ("GPA", "3.82", "3.82")])
def test_a_gpa_box_gets_the_number_alone(monkeypatch, label, said, typed):
    """"3.82/4.00" was an "Invalid number."."""
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "")
    field = {"id": "g", "label": label, "kind": "text", "required": True, "options": [], "value": ""}
    assert [i.value for i in planned(field, said).items] == [typed]


@pytest.mark.parametrize("label, said, typed", [
    ("Desired Salary", "$23 per hour", "23"), ("Salary Desired", "$22.50/hour", "22.50"), ("Desired Annual Salary", "$23 per hour", ""), ("Desired Salary", "$20-$25 per hour", ""),
    ("Desired Salary", "Negotiable", ""), ("Current salary", "$23 per hour", ""), ("Desired Salary", "$60,000", ""), ("Hours per week", "23 per hour", ""), ("Desired monthly pay", "$23 per hour", ""),
    ("Desired Biweekly Pay", "$23 per hour", ""), ("Most recent salary", "$23 per hour", ""), ("Desired pay in thousands", "$23 per hour", ""),
    ("Salary Expectations", "$88500 per year", "88500"), ("Salary Expectations", "$88,500 annually", "88500"), ("Hourly rate expected", "$88500 per year", ""),
    ("Desired monthly pay", "$88500 per year", ""), ("Desired pay in thousands", "$88500 per year", ""), ("Salary Expectations", "$75,000 - $102,000 per year", "")])
def test_a_box_for_numbers_only_gets_the_hourly_figure(label, said, typed):
    """"$23 per hour" was an "Invalid number."."""
    assert answers.bare_pay(label, said) == typed


@pytest.mark.parametrize("label, left_out", [("Suffix", True), ("Name Suffix", True), ("Prefix", False), ("File suffix used in SAS", False)])
def test_a_suffix_is_not_how_he_is_addressed(monkeypatch, label, left_out):
    """The list of suffixes begins with "Mr"; the pick couldn't be made and the form was given up."""
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "")
    assert bool(answers._SUFFIX.search(label)) == left_out
    if left_out:
        assert planned({"id": "g", "label": label, "kind": "combobox", "required": False, "options": ["Mr", "Mrs", "II", "PHD"], "value": ""}, "Mr").items == []


def test_the_employers_site_may_be_a_list_of_its_own(monkeypatch):
    """"Ocean Spray Website" opened a list with "Ocean Spray Careers Site" in it."""
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "")
    monkeypatch.setattr(answers.config, "heard_options", lambda c="": ["Other"])
    f = {"id": "g", "label": "How Did You Hear About Us?", "kind": "combobox", "required": True, "options": ["Employee Referral", "Ocean Spray Website"], "value": "", "prompt": True}
    from pathlib import Path
    from types import SimpleNamespace
    out = answers.plan([f], SimpleNamespace(json_chat=lambda *a, **k: {"answers": {}}), answers.config.profile(), {"company": "Ocean Spray", "title": "x", "url": "https://oceanspray.wd5.myworkdayjobs.com/a"}, Path("r.pdf"), {})
    assert [i.value for i in out.items] == ["Ocean Spray Website"] and f["heard"][:2] == ["Ocean Spray Website", "Ocean Spray Careers Site"]
    assert "oceanspraycareers.com" in f["heard"] and f["heard"][-1] == "Other"  # Baird's list inside: "Bairdcareers.com", "RWBaird.com"


@pytest.mark.parametrize("more, test", [
    ('<button>Take Assessment</button><button>Save and Continue</button>', True), ('<button style="display:none">Take Assessment</button>', False),
    ('<button>Save and Continue</button><p>You must complete the assessment test</p>', False), ('<a href="#">Risk Assessment Intern</a><button>Assessment FAQ</button>', False)])
def test_an_assessment_behind_a_bar_of_dots(page, more, test):
    """BrightView: the bar names no step, and "Save and Continue" was pressed until the time was up."""
    page.set_content(f'<ol><li data-automation-id="progressBarActiveStep"></li></ol><h2>Take Assessment</h2>{more}')
    assert adapters.Workday().assessment(page) is test
