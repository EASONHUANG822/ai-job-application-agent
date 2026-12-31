"""质检第 48 批（修填表第二轮）。虚构的申请人和公司，网页都是自己写的，不联网。放进引擎的 tests/ 里跑。"""
import json

from types import SimpleNamespace

import pytest
from test_avature_form import browser  # noqa: F401

from jobagent import config
from jobagent.apply import adapters, answers, forms


# ---- 1. 来源题

@pytest.mark.parametrize("want, options", [
    ("Social Media", ["Social Media (FB)", "Newspaper"]), ("Social Media", ["Social Media (X)", "Radio"]), ("Job Board", ["Job Board (ZR)", "Radio"]),
    ("Other", ["Other (VP)", "Radio"]), ("LinkedIn", ["LinkedIn (RPS)", "Referral"]), ("Internet", ["Internet (FB)", "Internet (ZR)"]),
    ("Social Media", ["Social Media (FB)", "Social Media (LNKD)", "Radio (ss)", "Newspaper (ss)"])])
def test_a_code_of_one_line_alone_says_something(want, options):
    """(FB)、(X)、(ZR) 是 Facebook、X、ZipRecruiter：不是每一行都带的代码，不能当成没写。"""
    assert forms.heard_option(want, options) is None


def test_the_code_on_nearly_every_line_still_says_nothing():
    first = ["Craigslist.com (ss)", "Indeed.com (ss)", "FirstStudentInc.com (ss)", "LinkedIn (ss)", "Employee Referral"]
    assert forms.heard_option("LinkedIn", first) == "LinkedIn (ss)" and forms.own_site_option("First Student", first) == "FirstStudentInc.com (ss)"
    assert forms.heard_option("Social Media", ["Social Media (ss)", "Indeed (ss)"]) == "Social Media (ss)"


@pytest.mark.parametrize("company, options", [("Ohio State Government", ["Ohio State Careers"]), ("City Government", ["City Jobs"]), ("Orange Government", ["Orange Careers"])])
def test_government_is_only_an_ending_behind_a_county_or_a_town(company, options):
    """Ohio State Careers 是大学的，不是州政府的。"""
    assert forms.own_site_option(company, options) is None


def test_the_county_keeps_its_portal():
    assert forms.own_site_option("Richland County Government", ["Lexington County Career Portal", "Richland County Career Portal"]) == "Richland County Career Portal"


# ---- 2. 语言水平

@pytest.mark.parametrize("above", ["Full", "Full proficiency", "Primary", "Maternal", "Home language", "Heritage", "Top", "Best", "Lengua materna", "Muttersprache", "母语", "Interpreter"])
def test_a_word_that_may_stand_above_fluent_is_not_passed_over(above):
    assert answers._level(["Basic", "Intermediate", "Advanced", "Fluent", above], "highest") is None


@pytest.mark.parametrize("low", ["Beginning", "Minimal", "Some", "Learning", "Survival", "Little", "Rudimentary", "Prefer not to say", "N/A"])
def test_a_low_word_changes_nothing(low):
    options = [low, "Intermediate", "Advanced", "Fluent"]
    assert answers._level(options, "highest") == "Fluent" and answers._level(options, "advanced") == "Advanced"


# ---- 3. “End year”

def _box(i, label, value="", kind="text", **kw):
    return {"id": i, "kind": kind, "label": label, "value": value, "options": ["Yes", "No"] if kind == "buttons" else [], "required": True, "nth": 0, **kw}


@pytest.fixture()
def ask(monkeypatch, tmp_path):
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    monkeypatch.setattr(answers, "_shared_get", lambda k: None)
    monkeypatch.setattr(answers, "_shared_put", lambda *a: None)
    cache = {}

    def go(page, new):
        told = {}

        class LLM:
            def json_chat(self, system, user, **kw):
                told.update({d["id"]: d for d in json.loads(user[user.index("Form fields:\n") + len("Form fields:\n"):])})
                return {"answers": {i: {"value": "2026", "basis": "resume"} for i in told}}
        row = {"company": "Initech", "title": "Intern", "resume": "SDE", "ats": "ashby", "id": "x", "url": "https://x"}
        answers.plan([f for f in page if f["id"] in new], LLM(), config.profile(), row, tmp_path / "r.pdf", cache, page=page)
        return told
    return go


def test_the_year_of_one_page_is_not_given_on_the_next(ask):
    """第一页问公司的 End year，第二页问学校的：两页都是和上面的格子一起问的，存答案时不能算同一题。"""
    assert "e" in ask([_box("c", "Company"), _box("e", "End year", kind="number")], {"c", "e"})
    assert "e2" in ask([_box("s", "School"), _box("e2", "End year", kind="number")], {"s", "e2"})


def test_month_and_year_that_come_up_together_are_both_told_whose_they_are(ask):
    job = [_box("c", "Most recent company", "Globex"), _box("w", "Do you still work here?", "No", "buttons")]
    told = ask([_box("u", "University", "Springfield College"), *job, _box("m", "End month"), _box("y", "End year", kind="number")], {"m", "y"})
    for i in ("m", "y"):
        assert ("Most recent company", "Globex") in [(x["question"], x["answer"]) for x in told[i].get("boxes_right_above_this_one_on_the_form", [])], i


# ---- 5. 期望薪资

@pytest.mark.parametrize("page, filed, want", [
    ("Pay Range:\n$28.00 - $36.00 per hour (previously $23.00 - $30.00)", "Pay Range: $23.00 - $30.00 per hour", "32"),
    ("Pay: $28.00 - $36.00 per hour. Was: $23.00 - $30.00", "Pay Range: $23.00 - $30.00 per hour", "32"),
    ("Pay Range:\n$23.00 - $30.00\nThe pay range for this grade is $35.00 - $57.00 per hour", "Pay Range: $23.00 - $30.00 per hour", "27")])
def test_a_pay_the_page_calls_past_is_past(page, filed, want):
    assert answers.job_pay(page, filed) == {"amount": want, "per": "hour"}


def test_by_the_hour_if_it_gives_both():
    assert answers.job_pay("Hourly rate $23 - $30 per hour ($47,840 - $62,400 annually)", "Salary range $47,840 - $62,400 per year") == {"amount": "27", "per": "hour"}


# ---- 列表里没有的学校：只写进问校名的格子

@pytest.mark.parametrize("label", ["If other, college GPA", "If other, enter college graduation year", "Education 1 — If Other, School Type", "If your college is not listed, explain why", "If other, please list the school your relative attends",
                                   "If other, school of referral", "If not listed, name of school district you worked for", "If you have other college credits, how many?"])
def test_a_box_about_the_other_school_that_is_not_its_name(label):
    assert not adapters._NAME_OF_OTHER.match(label)


@pytest.mark.parametrize("label", ["If Other School", "Education 2 — If Other School", "If other, enter School/Institution Name", "If your school is not listed, please enter it here", "If you selected Other, please enter the school name."])
def test_the_box_for_its_name(label):
    assert adapters._NAME_OF_OTHER.match(label)


# ---- 后加的：账号里存的简历

@pytest.fixture()
def held(browser, tmp_path):  # noqa: F811
    """第二份申请直接到“雇主的问题”那一页，账号的个人资料页上写着存的是哪个文件。"""
    import datetime
    import os
    from test_avature_form import HELD, K, NAME, SECOND, JOB, wizard

    from jobagent.db import DB
    cv, db = tmp_path / "Resume_Alex_SDE.pdf", tmp_path / "jobs.db"
    cv.write_bytes(b"%PDF-1.4 fictional")
    context = browser.new_context()

    def go(changed, uploads):
        at = datetime.datetime(2026, 12, 30, 12).timestamp()
        os.utime(cv, (at + changed * 3600,) * 2)
        d = DB(db)
        for hours, status, host, basis in uploads:
            d.add_attempt("job0", "submit", status, "", [{"label": "Upload Resume", "kind": "file", "value": "resume", "basis": basis, "error": None}], [], f"https://{host}/en_US/careers/Success")
            d.conn.execute("UPDATE attempts SET at = ? WHERE id = (SELECT MAX(id) FROM attempts)", (datetime.datetime.fromtimestamp(at + hours * 3600).isoformat(timespec="seconds"),))
        d.commit()
        pages = {"ApplicationAdditionalQuestions": wizard(NAME, after="Success"), "Profile": HELD}
        context.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=pages.get(r.request.url.split("?")[0].rsplit("/", 1)[-1], "<h1>none</h1>")))
        page = context.new_page()
        page.goto(K + SECOND)
        ctx = SimpleNamespace(mode="submit", accounts_in_dry_run=True, credentials=("alex.rivera@example.com", "x"), profile=config.profile(), headed=False, qa=[], mailbox=None, guest_tried=False,
                              row={"id": "job1", "company": "Acme", "url": JOB, "ats": "avature", "resume": "SDE", "title": "Data Intern"}, resume_pdf=cv, db_path=db, submit_clicked=False, part_sent=False)
        a = adapters.adapter_for("avature", JOB)
        a.check(page, forms.snapshot(page, None), ctx)
        return ctx.qa
    yield go
    context.close()


HERE = "jobs.acme.test"


@pytest.mark.parametrize("changed, uploads, noted", [
    (0, [(1, "submitted", HERE, "fact")], 1),                                                   # 这一版在这家交过
    (2, [(1, "submitted", HERE, "fact")], 0),                                                   # 交过以后又换了新版，名字没变
    (0, [(1, "submitted", "jobs.other.test", "fact")], 0),                                      # 交给别家的
    (0, [(1, "blocked", HERE, "fact")], 0), (0, [(1, "submitted", HERE, "kept")], 0), (0, [], 0)])
def test_the_same_name_is_not_yet_the_same_version(held, changed, uploads, noted):
    """旧版和新版简历文件名一样：账号里存的可能是旧版。"""
    assert [(q["kind"], q["value"]) for q in held(changed, uploads)] == [("file", "resume")] * noted


def test_the_pay_is_settled_again_behind_a_human_check(monkeypatch):
    """他过了真人检查，程序把网页正文再读一遍：填表用的数又成了网页上别的岗位的，和总核对的不一样。"""
    from jobagent.apply import person, runner
    page = "Pay Range:\n$23.00 - $30.00\nOther openings\n$35.00 - $57.00 per hour"

    class A:
        def after_check(self, page_, row, ctx, snapshot):
            ctx.posting, ctx.profile = page, {**ctx.profile, "posted_pay": answers.posted_pay(page)}

        def is_closed(self, snap):
            return False
    monkeypatch.setattr(runner, "_call_person", lambda *a: None)
    monkeypatch.setattr(runner, "_refused", lambda p: False)
    monkeypatch.setattr(runner.forms, "snapshot", lambda *a: SimpleNamespace(captcha=False))
    monkeypatch.setattr(person, "put_away", lambda: None)
    ctx = SimpleNamespace(headed=True, person_checks=0, started=0, row={"id": "x", "company": "Acme"}, profile={}, posting="", descriptions={"x": "Pay Range: $23.00 - $30.00 per hour"})
    runner._person_passes_check(SimpleNamespace(wait_for_timeout=lambda ms: None), A(), ctx, lambda tag: None)
    assert ctx.profile["posted_pay"] == answers.job_pay(page, ctx.descriptions["x"]) == {"amount": "27", "per": "hour"}


@pytest.mark.parametrize("options, want", [
    (["Business - Accounting", "Business - Marketing", "Business - Management", "Nursing"], "Business - Management"),
    (["Business - Accounting", "Finance", "Business - Management"], "Finance"),
    (["Business - Accounting", "Nursing"], "Business - Accounting")])
def test_a_general_business_entry_comes_before_another_subject(options, want):
    assert forms.listed_major(["Business", "Finance"], options) == want
