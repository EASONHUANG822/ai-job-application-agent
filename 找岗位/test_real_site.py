"""认出真正的招聘系统：不联网，不碰真实数据。"""
import json

from test_board import b  # noqa: F401,I001 - 先导入：它把资料夹换成临时的

import board
import gate
import manager
import pytest
import real_site
from jobagent import config, http, rules

SF = "https://careers.acme.com/job/Atlanta-Data-Intern-GA-30309/1434878900/"
OWN = "https://www.acmecareers.com/job/mclean/data-intern/31238/98043168880"
WD = "https://acme.wd12.myworkdayjobs.com/Acme/job/McLean-VA/Data-Intern_R1-1"
FIT = json.dumps({"verdict": gate.PASS, "problems": []})


@pytest.fixture(autouse=True)
def apart(tmp_path, monkeypatch):
    monkeypatch.setattr(real_site, "FOUND", tmp_path / "found.json")
    monkeypatch.setattr(real_site, "PAUSE", 0)


def put(b, jid, url, status=board.NEW, ats="other", company="Acme", title="Data Intern", **more):  # noqa: F811
    b.add({"id": jid, "company": company, "title": title, "url": url, "ats": ats, "category": "x"})
    b.conn.execute("UPDATE jobs SET status = ?, hard = ?, advice = '建议投' WHERE id = ?", (status, FIT, jid))
    for k, v in more.items():
        b.conn.execute(f"UPDATE jobs SET {k} = ? WHERE id = ?", (v, jid))


def run(b, known=(), seen=None):  # noqa: F811
    return real_site.apply(b, *real_site.changes(b, set(known), seen or {}))


def test_the_system_is_put_right_and_the_id_stays(b):  # noqa: F811
    put(b, "a1", SF)
    put(b, "a2", "https://recruiting.paylocity.com/Recruiting/Jobs/Details/1", company="Other")
    put(b, "a3", "https://www.deshaw.com/careers/intern-5890", company="Third")
    assert run(b) == (2, 0)
    assert [(b.get(i)["ats"], b.get(i)["url"]) for i in ("a1", "a2", "a3")] == [
        ("successfactors", SF), ("paylocity", "https://recruiting.paylocity.com/Recruiting/Jobs/Details/1"), ("other", "https://www.deshaw.com/careers/intern-5890")]
    assert run(b) == (0, 0)  # 再跑一次什么都不改


def test_jobs_already_sent_are_not_touched(b):  # noqa: F811
    for i, status in enumerate((board.DONE, board.QUEUED, board.APPLYING, board.UNSURE, board.BY_HAND)):
        put(b, f"s{i}", SF.replace("1434878900", f"143487890{i}"), status)
    assert run(b) == (0, 0) and {r["ats"] for r in b.rows()} == {"other"}


def test_the_address_changes_only_for_workday_and_only_if_autoapply_knows_the_job(b):  # noqa: F811
    seen = {OWN: {"real": WD, "why": "", "at": "2026-12-24"}}
    put(b, "w1", OWN, trial="12-23 19:41 试填没完成：没找到申请表")
    assert run(b, seen=seen)[0] == 1 and (b.get("w1")["ats"], b.get("w1")["url"]) == ("workday", OWN)  # 换了网址，hand_over 会另建一个编号
    assert run(b, known={"w1"}, seen=seen)[0] == 1 and b.get("w1")["url"] == WD
    assert b.get("w1")["trial"] == ""  # 当成没见过的网站试填的，不算数
    other = {OWN: {"real": "https://acme.avature.net/careers/JobApplication?pipelineId=24123", "why": "", "at": "2026-12-24"}}
    put(b, "w2", OWN, company="Two")
    run(b, known={"w2"}, seen=other)
    assert (b.get("w2")["ats"], b.get("w2")["url"]) == ("avature", OWN)


def test_the_same_posting_twice_is_applied_to_once(b):  # noqa: F811
    put(b, "d1", SF, board.DONE, "successfactors")
    put(b, "d2", SF.replace("Atlanta-Data", "Decatur-The-Data") + "?ats=successfactors", company="Acme Brands")
    put(b, "d3", SF.replace("1434878900", "1434878901"), title="Other Intern")
    assert run(b)[1] == 1
    assert b.get("d2")["status"] == board.DROPPED and "d1" in b.get("d2")["reason"] and b.get("d3")["status"] == board.NEW


def test_reads_the_address_out_of_the_company_page():
    assert real_site.real_address(f'<a data-apply-url="{WD}/apply">Apply</a><a href="https://acme.wd12.myworkdayjobs.com/Acme/login">Sign in</a>') == WD
    assert real_site.real_address('{"applyUrl":"' + WD.replace("/", "\\/") + '\\/apply"}') == WD
    assert real_site.real_address(f'<a href="{WD}">1</a><a href="{WD}2">2</a>') == ""  # 两个岗位，不猜
    assert real_site.real_address('<a href="https://acme.wd12.myworkdayjobs.com/Acme">All jobs</a>') == ""


def test_a_site_that_refuses_is_left_alone(monkeypatch):
    asked = []

    def get(url):
        asked.append(url)
        raise http.RateLimited("no")
    monkeypatch.setattr(http, "get", get)
    assert real_site.look([OWN, OWN + "1"], 5)[OWN]["why"] == "网站不让程序看"
    real_site.look([OWN, OWN + "1"], 5)
    assert asked == [OWN]


def test_what_can_be_sent_keeps_to_the_users_rules(b, monkeypatch):  # noqa: F811
    plan = {"不投的公司": ["Shut"], "同一家公司一共最多": 3, "拿不准也投的岗位": []}
    monkeypatch.setattr(manager, "load_plan", lambda: plan)
    monkeypatch.setattr(config, "settings", lambda: {"applying": {"hold_companies": ["Held"], "allowed_sites": ["careers.acme.com"], "unsupported": ["successfactors"]}})
    pay = "https://recruiting.paylocity.com/Recruiting/Jobs/Details/"
    for i, company in enumerate(["Many"] * 4 + ["Shut", "Held Inc"]):
        put(b, f"p{i}", f"{pay}{i}", company=company, title=f"Intern {i}", ats="paylocity")
    put(b, "ok", SF, ats="successfactors")
    put(b, "wait", SF.replace("acme", "new"), ats="successfactors", company="New")
    out = {k: sorted(r["id"] for r, _ in v) for k, v in real_site.ways(b).items()}
    assert out == {"go": ["ok", "p0", "p1", "p2"], "check": ["wait"], "person": ["p5"]}


def test_every_way_has_a_system_the_program_can_name():
    assert set(real_site.HOW) <= {n for n, _ in rules._ATS} | set(rules._HOSTS)
