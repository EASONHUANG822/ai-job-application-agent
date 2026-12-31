"""第 45 批的独立质检。放进 找岗位/ 跑：pytest 找岗位/test_board.py 找岗位/test_sp52_qc.py。申请人是虚构的，不碰真实数据。"""
import json

import pytest
from test_board import b, job  # noqa: F401

import board
import gate
import manager
from jobagent import config
from jobagent.apply import answers

ALL = {"arbitration": True, "sign_later_if_hired": True, "release_for_background_checks": True, "inventions_belong_to_employer": True}
HEAD = "I understand that any offer of employment is contingent upon: My ability to submit proof of my authorization to work. "
ITEM = "My agreement with, and signature on, Acme’s Non-Disclosure, Non-Competition and Inventions Agreement, as applicable."


def p(kind, quote, why="说不准"):
    return {"kind": kind, "sure": False, "quote": quote, "why": why}


@pytest.mark.parametrize("quote", [
    "Must be pursuing a degree in Accounting and be a U.S. citizen or permanent resident",
    "Accounting majors who do not need visa sponsorship now or in the future",
    "Currently enrolled in a PhD program in Marketing or Communications",
    "Must have completed Intermediate Accounting I and II courses before the internship",
    "Have taken a Human Resources course while attending university",
])
def test_yes_to_a_major_lets_no_other_condition_through(quote):
    assert gate.topic(p("major", quote)) != "专业沾边"


@pytest.mark.parametrize("quote", [
    "Pursuing a degree in Mechanical Engineering with strong written and verbal communication skills",
    "Currently pursuing a degree in Electrical Engineering with focus on wireless communications",
    "Pursuing a Civil Engineering degree and able to work normal business hours",
    "Enrolled in a Chemical Engineering program and interested in our operations team",
])
def test_an_engineering_job_is_no_business_job(quote):
    assert gate.topic(p("major", quote)) == "专业不对口"


@pytest.mark.parametrize("quote", [
    "Pursuing a degree in Engineering, Mathematics, Statistics or a related field",
    "Apply your coursework in Chemical Engineering, Chemistry, or other relevant STEM majors",
    "Pursuing a degree in Industrial Engineering, Economics or Finance",
    "Pursuing a degree in Engineering; all majors are welcome to apply",
    "Project Management, Construction Management, Industrial Technology,",
])
def test_no_to_engineering_does_not_drop_his_own_fields(quote):
    assert gate.topic(p("major", quote)) != "专业不对口"


def test_information_security_is_it():
    assert gate.topic(p("major", "Must have majored in Information Security studies")) == "专业沾边"


@pytest.mark.parametrize("quote, want", [
    ("Candidates must be currently enrolled in a 4-year college or university degree program", "没写学历层次"),
    ("Open to college upperclassmen (completion of two years at a four-year institution)", gate.OTHER),
    ("Must be enrolled in a two-year technical college program", gate.OTHER),
    ("Must have completed at least two years of college", "没说死只收本科"),  # 他符合，线上现在就放
    ("Must be entering the third year of a four-year college program", gate.OTHER),
    ("Preferably enrolled in a four-year college or university", "没说死只收本科"),  # 他答过投，不能因为新加一类又停下
])
def test_which_college(quote, want):
    assert gate.topic(p("degree", quote)) == want


@pytest.mark.parametrize("quote, why, want", [
    ("The internship will run from June through September 2027.", "", "九月才结束"),
    ("The internship runs from June 2026 through September 2026.", "", gate.OTHER),
    ("Work full time May through September and part-time during the fall semester", "", gate.OTHER),
    ("June to September in our Berlin office", "工作不在美国", gate.OTHER),
])
def test_only_a_summer_that_ends_in_september(quote, why, want):
    assert gate.topic(p("time", quote, why)) == want


def test_one_line_that_wants_a_bachelors_student_still_waits(monkeypatch, tmp_path):
    """模型只报了专业，没报只收本科：答了“专业沾边=投”也不能放过去。"""
    jd = "Accounting Intern. Must be pursuing a bachelor's degree in Accounting. " + "You will help the team close the books. " * 10
    found = gate.judge(jd, "Accounting Intern", {"complete": True, "problems": [{"kind": "major", "verdict": "unclear", "quote": "pursuing a bachelor's degree in Accounting", "why": "x"}], "who_may_apply": ""}, "master")
    path = tmp_path / "r.yaml"
    path.write_text("专业沾边: 投\n", encoding="utf-8")
    monkeypatch.setattr(gate, "RULINGS", path), gate.rulings.cache_clear()
    r = {"term": "", "location": "", "id": "a", "title": "Accounting Intern", "jd": jd}
    assert gate.reread(r, found, set())["verdict"] != gate.PASS
    gate.rulings.cache_clear()


def test_one_he_named_that_clearly_fails_is_still_taken_out(b, monkeypatch):  # noqa: F811
    one, two = job(b, "one", board.NEW), job(b, "two", board.NEW)
    for jid, verdict, sure in ((one, gate.FAIL, True), (two, gate.ASK, False)):
        b.conn.execute("UPDATE jobs SET stage = 'skip', hard = ? WHERE id = ?", (json.dumps({"verdict": verdict, "problems": [{**p("degree", "undergraduates only"), "sure": sure}]}, ensure_ascii=False), jid))
    plan = manager.load_plan()
    monkeypatch.setattr(manager, "load_plan", lambda: {**plan, "拿不准也投的岗位": [one, two]})
    assert [r["id"] for r in gate.drop(b)] == [one] and b.get(two)["status"] == board.NEW


def _stops(monkeypatch, terms, label="Yes, I have read, understand and consent to the terms and conditions."):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": ALL})
    return bool(answers.binding_part({"id": "a", "label": label, "kind": "checkbox_single", "terms": terms})), bool(answers.binding_sentences(f"{label}\n{terms}"))


def test_the_plain_list_is_let_through(monkeypatch):
    assert _stops(monkeypatch, HEAD + ITEM + " A signed offer letter. Clearance following a complete standard background check. I have read and understand this Agreement and signed it of my own free will.") == (False, False)


@pytest.mark.parametrize("before, after", [
    ("", " My electronic signature below constitutes my signature on that agreement."),
    ("", " Typing my name below serves as my signature on each document listed above."),
    ("", " The agreement is attached and takes effect on the date I submit this application."),
    ("", " The agreement is deemed executed when this application is submitted."),
    ("", " It applies from today whether or not I am hired."),
    ("", " For twelve months after applying I will not work for a competitor."),
    ("By checking this box I sign each of the documents named below. ", ""),
    ("I hereby execute the agreements listed in this section. ", ""),
    ("", " My agreement with Acme’s Jury Trial Waiver."),
    ("", " My agreement to repay training costs if I leave within one year."),
])
def test_what_is_signed_now_or_goes_further_still_stops(monkeypatch, before, after):
    assert _stops(monkeypatch, before + HEAD + ITEM + after) == (True, True)


def test_the_box_itself_can_be_the_signature(monkeypatch):
    assert _stops(monkeypatch, HEAD + ITEM, "Checking this box is my signature on the agreements above.") == (True, True)
