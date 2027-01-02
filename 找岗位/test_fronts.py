"""fronts.py：大公司官网的外壳后面真正的投递链接。网站都是假的，不联网。"""
import json
import time

import fronts as f
import more_boards as m
import pytest
from test_board import b  # noqa: F401
from test_line import home  # noqa: F401
from test_more_boards import hit, wants  # noqa: F401

WD = "https://acme.wd5.myworkdayjobs.com/Careers/job/Boston-MA/Data-Intern_R1"
PAGE = '<script>{"hiringOrganization":{"@type":"Organization","name":"Acme Glass"}}</script>%s'


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "SHAPES", tmp_path / "网址写法.json"), monkeypatch.setattr(f, "NAP", 0), monkeypatch.setattr(f, "SEEN", tmp_path / "看过.json")
    monkeypatch.setattr(m, "NAP", dict.fromkeys(m.NAP, 0))
    monkeypatch.setattr(f, "ready", lambda: {"workday", "successfactors", "taleo", "phenom"})


@pytest.mark.parametrize("body, want", [
    ('{"applyUrl":"https:\\u002F\\u002Facme.wd5.myworkdayjobs.com\\u002FCareers\\u002Fjob\\u002FBoston-MA\\u002FData-Intern_R1\\u002Fapply?source=x"}', WD),
    (f'<a class="btn job-apply" href="{WD}/apply/autofillWithResume?utm_source=y">Apply</a>', WD),
    (f'<a href="{WD}/apply" class="apply-top">Apply</a>', WD),
    (f'<button data-custom-apply-url="{WD}/apply">Apply</button>', WD),
    ('<a class="apply" href="https://acme.example/how-we-hire">How to apply</a> <script>x("https://career4.successfactors.com/career?company=acme&amp;career_job_req_id=9&amp;src=z")</script>',
     "https://career4.successfactors.com/career?company=acme&career_job_req_id=9"),
    ('<a class="apply" href="https://acme.taleo.net/careersection/2/jobapply.ftl?job=77&src=JB-1&lang=en">Apply</a>', "https://acme.taleo.net/careersection/2/jobapply.ftl?job=77&lang=en"),
    ('{"applyUrl":"https://api4.successfactors.com/odata/v2/JobApplication"}', "https://careers.acme.example/us/en/job/ACUS1EXTERNALENUS/Data-Intern?ats=phenom"),
    ('{"externalApply":false}', "https://careers.acme.example/us/en/job/ACUS1EXTERNALENUS/Data-Intern?ats=phenom"),
    # 背后是程序投不了的系统：官网写明在本站投的走官网的表，写明去外面投的照旧是那个链接
    ('{"externalApply":false,"applyUrl":"https://recruiting.ultipro.com/ACM1/JobBoard/1/OpportunityDetail?opportunityId=55ac9b75-9778-4431-becc-88d01f6d67fd"}', "https://careers.acme.example/us/en/job/ACUS1EXTERNALENUS/Data-Intern?ats=phenom"),
    ('{"externalApply":true,"applyUrl":"https://recruiting.ultipro.com/ACM1/JobBoard/1/OpportunityDetail?opportunityId=55ac9b75-9778-4431-becc-88d01f6d67fd"}',
     "https://recruiting.ultipro.com/ACM1/JobBoard/1/OpportunityDetail?opportunityId=55ac9b75-9778-4431-becc-88d01f6d67fd"),
    ('{"externalApply":false,"applyUrl":"https:\\u002F\\u002Facme.wd5.myworkdayjobs.com\\u002FCareers\\u002Fjob\\u002FBoston-MA\\u002FData-Intern_R1\\u002Fapply"}', WD),
    ('<a class="apply" href="https://performancemanager.successfactors.eu/doc/custom/speig/Simon2025.png">Apply</a>', ""),  # 图片
    ('{"applyUrl":"https://career8preview.sapsf.com/career?company=acmeT1&career_job_req_id=149481"}', ""),  # 公司自己试用的站
    ("<p>Apply by post</p>", "")])
def test_the_link_behind_the_page(body, want):
    assert f.behind(PAGE % body, "https://careers.acme.example/us/en/job/ACUS1EXTERNALENUS/Data-Intern?utm_source=freehire.me") == (want, "Acme Glass")


def test_an_address_without_marks_is_left_as_it_is():
    url = "https://acme.example/job?id=7&t=a%20b"
    assert f.clean(url) == url and f.clean(WD + "/apply?source=q") == WD


class Site:
    """各家官网。"""
    def __init__(self, pages, refuses=()):
        self.pages, self.refuses, self.asked = pages, refuses, []

    def look(self, url):
        self.asked.append(url)
        if any(x in url for x in self.refuses):
            raise f.Refused(202)
        return self.pages.get(url)


def job(at, title="Data Intern", company="Acme"):
    return {"ats": "phenom", "company": company, "title": title, "url": f"https://{at}", "slug": at, "location": "Boston, MA", "us": True, "from": "freehire.me 公开职位搜索"}


def test_each_site_is_read_and_one_that_refuses_is_left_for_a_week():
    s = Site({"https://a.example/1": f'<a class="apply" href="{WD}/apply">', "https://a.example/3": '<a class="apply" href="https://x.icims.com/jobs/1/login">'}, refuses=["b.example"])
    state = {"seen": {}, "no": {}}
    found, n = f.open_all([job("a.example/1"), job("a.example/2"), job("a.example/3"), job("b.example/1"), job("b.example/2"), job("acme.taleo.net/careersection/2/jobdetail.ftl?job=5&utm_source=q")],
                          state, time.time() + 60, s.look)
    assert {j["url"]: j["ats"] for j in found} == {WD: "workday", "https://acme.taleo.net/careersection/2/jobdetail.ftl?job=5": "taleo"}
    assert n == {"已经撤了": 1, "投不了的系统（icims）": 1, "官网不让看": 2} and len([u for u in s.asked if "b.example" in u]) == 1
    assert set(state["seen"]) == {"a.example/1", "a.example/2", "a.example/3", "acme.taleo.net/careersection/2/jobdetail.ftl?job=5&utm_source=q"}  # 不让看的没记成看过
    assert state["no"]["b.example"] > time.time() + 6 * 86400
    f.open_all([job("b.example/2")], state, time.time() + 60, s.look)
    assert len([u for u in s.asked if "b.example" in u]) == 1


def test_what_there_was_no_time_for_is_looked_at_next_time():
    s, state = Site({}), {"seen": {}, "no": {}}
    found, n = f.open_all([job("a.example/1"), job("a.example/2")], state, time.time() - 1, s.look)
    assert found == [] and n == {"下次再看": 2} and state["seen"] == {} and s.asked == []


def test_a_name_that_is_only_an_address_is_replaced():
    s = Site({"https://a.example/1": PAGE % f'<a class="apply" href="{WD}/apply">', "https://a.example/2": PAGE % f'<a class="apply" href="{WD}2/apply">'})
    found, _ = f.open_all([job("a.example/1", company="careers.acme.example"), job("a.example/2", company="Acme Group")], {"seen": {}, "no": {}}, time.time() + 60, s.look)
    assert sorted(j["company"] for j in found) == ["Acme Glass", "Acme Group"] and all("page" not in j for j in found)


def test_only_wanted_internships_not_seen_before_are_opened(wants):  # noqa: F811
    asked = []

    def get(site, url, body=None, **p):
        asked.append((p["source"], p.get("open_within_days")))
        rows = [hit("jobs.acme.com:ACMEUS%dEXTERNALENUS" % i if p["source"] == "phenom" else f"jobs.acme.com:10000{i}", title=t, public_slug=f"{p['source']}{i}") for i, t in enumerate(("Data Intern", "Data Analyst", "Finance Intern"))]
        return {"data": rows, "meta": {"total": 3}}
    m.SHAPES.write_text(json.dumps([["radancy", f"jobs.acme.com:10000{i}", f"https://jobs.acme.com/job/boston/x/1/10000{i}"] for i in range(3)]))
    got = f.listed(2, wants, {"phenom0": 1}, get)
    assert "phenom0" not in {j["slug"] for j in got} and {"phenom1", "radancy1"}.isdisjoint(j["slug"] for j in got) and "radancy0" in {j["slug"] for j in got}
    assert {s for s, _ in asked} == {"phenom", "radancy"} and {d for _, d in asked} == {2} and all(j["url"].startswith("https://jobs.acme.com/") for j in got)


def test_a_whole_round_puts_them_on_the_board_and_remembers(wants, monkeypatch):  # noqa: F811
    s, put = Site({"https://a.example/1": f'<a class="apply" href="{WD}/apply">'}), []
    monkeypatch.setattr(f.boards, "Wants", lambda b: wants), monkeypatch.setattr(f, "listed", lambda days, w, seen: [j for j in [job("a.example/1")] if j["slug"] not in seen])
    monkeypatch.setattr(f, "open_all", lambda jobs, state, end, real=f.open_all: real(jobs, state, end, s.look))
    monkeypatch.setattr(m, "copied", lambda j: {**j, "jd": "Summer 2027 internship. Work with data."})
    monkeypatch.setattr(m, "sift", lambda found, w, plan, reader: ([{**reader(j, None)} for j in found], {("workday", "acme"): {"company": "Acme", "focus": True}, ("taleo", "x"): {"company": "X", "focus": True}}, f.Counter()))
    monkeypatch.setattr(m, "add", put.extend), monkeypatch.setattr(m, "to_board", lambda b, new: len(new))
    grown = {}
    monkeypatch.setattr(m, "grow", lambda pages, source: grown.update(pages))
    assert f.run(False, 60) == 1 and [j["url"] for j in put] == [WD] and set(grown) == {("workday", "acme")}
    assert "a.example/1" in json.loads(f.SEEN.read_text())["seen"] and f.run(False, 60) == 0 and len(put) == 1


def test_old_notes_run_out():
    f.save({"seen": {"new": time.time(), "old": time.time() - 200 * 86400}, "no": {"a": time.time() + 60, "b": time.time() - 60}})
    s = json.loads(f.SEEN.read_text())
    assert set(s["seen"]) == {"new"} and set(s["no"]) == {"a"}
