"""mine.py：只能本人自己投的那一页。都是编的岗位，不联网。"""
import json

import pytest
from test_board import PASSED, b, job  # noqa: F401  要最先读：它把资料文件夹换成编的
from test_line import home  # noqa: F401

import board
import mine


def put(b, name, ats="icims", status=board.NEW, **more):  # noqa: F811
    jid = job(b, name, status)
    for k, v in ({"ats": ats, "hard": PASSED, "company": f"{name} Inc", "url": f"https://careers-{name}.icims.com/jobs/1/job"} | more).items():
        b.conn.execute(f"UPDATE jobs SET {k} = ? WHERE id = ?", (v, jid))
    return jid


NO = json.dumps({"verdict": "拿不准", "problems": [{"kind": "time", "sure": False, "quote": "q", "why": "w"}], "key": "k"}, ensure_ascii=False)


@pytest.mark.parametrize("more, listed", [
    ({}, True), ({"ats": "ukg"}, True), ({"ats": "greenhouse"}, False), ({"ats": "jazzhr"}, False), ({"hard": NO}, False), ({"hard": ""}, False),
    ({"deadline": "2020-01-01"}, False), ({"advice": "不建议投"}, False), ({"status": board.DONE}, False), ({"status": board.DROPPED}, False),
    ({"ats": "oracle", "status": board.MANUAL, "reason": "这家网站拒绝程序（403）"}, True), ({"ats": "oracle", "status": board.MANUAL, "reason": "必须填推荐人"}, False),
    ({"status": board.MANUAL, "reason": "要交本科成绩单"}, False)])
def test_only_jobs_he_can_send_and_the_program_cannot(b, more, listed):  # noqa: F811
    jid = put(b, "acme", **more)
    assert [r["id"] for r in mine.rows(b)] == [jid] * listed


def test_a_site_that_turned_the_program_away(b, monkeypatch):  # noqa: F811
    """某公司、霍尼韦尔、高盛：拒绝过程序的网址上，没试过的岗位还停在“新找到”，也只有本人能投。别家的 Oracle 程序自己会投。"""
    site = "https://{}.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/{}"
    put(b, "tried", ats="oracle", company="Shutco", title="Data Intern A", url=site.format("shut", 1), status=board.MANUAL, reason="这家网站拒绝程序（403），只能自己投")
    fresh = put(b, "fresh", ats="oracle", company="Shutco", title="Data Intern B", url=site.format("shut", 2))
    put(b, "paper", ats="oracle", company="Shutco", title="Data Intern C", url=site.format("shut", 3), reason="没填完，没有提交：必须填推荐人")
    other = put(b, "other", ats="oracle", company="Openco", url=site.format("open", 4))
    monkeypatch.setattr(mine.manager, "doors", lambda _: ({mine.manager.host(b.get(fresh))}, set()))
    shown = [r["id"] for r in mine.rows(b)]
    assert fresh in shown and other not in shown and len(shown) == 2
    unsure = put(b, "unsure", ats="oracle", company="Shutco", title="Data Intern E", url=site.format("shut", 5), hard=NO)
    assert unsure not in [r["id"] for r in mine.rows(b)]
    plan = mine.manager.load_plan()
    monkeypatch.setattr(mine.manager, "load_plan", lambda: plan | {"拿不准也投的岗位": [unsure]})
    assert unsure in [r["id"] for r in mine.rows(b)]


def test_the_best_come_first_and_the_same_job_only_once(b):  # noqa: F811
    low, top = put(b, "lowco", sponsor="D", category="其他"), put(b, "topco", sponsor="B", category="量化")
    put(b, "again", sponsor="D", company="topco Inc", title=b.get(top)["title"])
    assert [r["id"] for r in mine.rows(b)] == [top, low]


def test_he_marks_it_as_sent(b):  # noqa: F811
    jid = put(b, "acme")
    assert b.user_move(jid, board.BY_HAND) and b.get(jid)["status"] == board.BY_HAND and mine.rows(b) == []


@pytest.mark.parametrize("one, other, same", [
    (("Susquehanna International Group", "Machine Learning Engineering Internship: Summer 2027"), ("Susquehanna International Group, LLP", "Machine Learning Engineering Internship: Summer 2027"), True),
    (("BioMarin", "AI Data Scientist Intern"), ("BioMarin Pharmaceutical Inc.", "Intern, AI Data Scientist"), True),
    (("Medpace", "Business Systems Analyst Internship - Summer 2027"), ("Medpace, Inc.", "Business Intelligence Internship - Summer 2027"), False),
    (("Susquehanna International Group", "Quantitative Research Internship"), ("Shamrock Foods", "Quantitative Research Internship"), False)])
def test_one_job_under_two_names(one, other, same):
    assert (mine.same({"company": one[0], "title": one[1]}) == mine.same({"company": other[0], "title": other[1]})) is same


def test_no_more_than_the_limit_under_two_names(b, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mine.manager, "load_plan", lambda: {"不投的公司": [], "同一家公司一共最多": 2})
    for i, (firm, title) in enumerate([("Topco", "Alpha Intern"), ("Topco Group, LLP", "Beta Intern"), ("Topco Inc", "Gamma Intern")]):
        put(b, f"t{i}", company=firm, title=title)
    assert len(mine.rows(b)) == 2
