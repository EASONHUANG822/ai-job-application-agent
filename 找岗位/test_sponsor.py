"""担保等级：合成的 JD 和申报记录，不联网，不碰真实数据。编号对应改造任务里的 T01–T06、T10。"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "EasonPilot" / "src")]

import board  # noqa: E402
import sponsor  # noqa: E402
import sponsor_data  # noqa: E402

LATELY, LONG_AGO = f"{date.today() - timedelta(days=90)}", f"{date.today() - timedelta(days=900)}"


def lca(n, employer, title="Data Analyst", soc="15-2051.00", day=LATELY, **kw):
    return {"CASE_NUMBER": f"I-{n}", "CASE_STATUS": "Certified", "VISA_CLASS": "H-1B", "JOB_TITLE": title, "SOC_CODE": soc, "NEW_EMPLOYMENT": 1.0,
            "EMPLOYER_NAME": employer, "EMPLOYER_FEIN": employer[:6], "EMPLOYER_CITY": "ST. LOUIS", "EMPLOYER_STATE": "MO", "PW_WAGE_LEVEL": "I",
            "H_1B_DEPENDENT": "No", "DECISION_DATE": day} | kw


ROWS = [lca(1, "Acme Analytics, Inc."), lca(1, "Acme Analytics, Inc."), lca(2, "Acme Analytics, Inc.", "Janitor", "37-2011.00"), lca(3, "Acme Analytics USA LLC"),
        lca(4, "Acme Analytics Financial LLC"), lca(5, "Oldco LLC", day=LONG_AGO), lca(6, "Welder Corp", "Welder", "51-4121.00"),
        lca(7, "Denied Inc", CASE_STATUS="Denied"), lca(8, "Body Shop LLC", H_1B_DEPENDENT="Yes"), lca(9, "Kforce Inc.")]


@pytest.fixture
def hist(tmp_path):
    f = Path("LCA_Disclosure_Data_FY2026_Q4.xlsx")
    sponsor_data.build([f], tmp_path / "s.db", rows_of=lambda files: [(f, ROWS)])
    return sponsor.History(tmp_path / "s.db", tmp_path / "none.json")


def rate(jd, h, company="Acme Analytics"):
    return sponsor.rate({"company": company, "jd": jd, "url": "https://example.com/1"}, h)


def test_t01_explicit_exclusion_beats_history(hist):
    jd = "About us. Applicants must not require sponsorship now or in the future. Apply today."
    g, i = rate(jd, hist)
    assert g == "E" and i["quotes"]["exclude"] == "Applicants must not require sponsorship now or in the future."


def test_t02_recent_related_record_and_silent_jd(hist):
    g, i = rate("Summer 2027 data internship in St. Louis.", hist)
    assert g == "B" and (i["cpt"], i["convert"], i["future"]) == ("", "", "")
    assert [e["name"] for e in i["history"]["entities"]] == ["Acme Analytics, Inc.", "Acme Analytics USA LLC"]  # 实体分开；同一案件只算一次
    assert i["history"]["related"] == 2 and "没写明" in i["why"]


def test_t03_cpt_yes_but_no_later_sponsorship(hist):
    g, i = rate("F-1 students with CPT are welcome. We are not able to provide visa sponsorship for future full-time employment.", hist)
    assert g == "C" and i["cpt"] == "yes" and i["future"] == "no"


def test_t04_no_sponsorship_for_this_internship_only(hist):
    for company in ("Acme Analytics", "Nobody Inc"):
        g, i = rate("No sponsorship for this internship.", hist, company)
        assert g == "D" and len(i["ask"]) == 3


def test_t05_cpt_and_h1b(hist):
    g, i = rate("This program accepts CPT.\nFull-time roles after the internship can be considered for H-1B sponsorship: we will sponsor H-1B.", hist)
    assert g == "A" and "没有保证" in i["why"]


def test_t06_lookup_failure_is_not_zero_records(tmp_path):
    h = sponsor.History(tmp_path / "missing.db", tmp_path / "none.json")
    g, i = rate("Summer 2027 data internship.", h)
    assert g == "D" and "查询失败" in i["why"] and "没查到" not in i["why"] and "查询失败" in i["history"]["error"]


def test_t10_same_job_from_two_sources_stays_one_and_applied(tmp_path, monkeypatch):
    monkeypatch.setattr(board, "DB_PATH", tmp_path / "t.db")
    from jobagent.rules import job_id
    b = board.Board()
    urls = ("https://job-boards.greenhouse.io/acme/jobs/1234567", "https://boards.greenhouse.io/acme/jobs/1234567?gh_src=abc")
    assert job_id(urls[0]) == job_id(urls[1])
    base = {"category": "数据", "company": "Acme", "title": "Data Intern", "ats": "greenhouse", "stage": "eligible"}
    assert b.add({**base, "id": job_id(urls[0]), "url": urls[0], "source": "A"})
    b.move(job_id(urls[0]), board.DONE, "test")
    assert not b.add({**base, "id": job_id(urls[1]), "url": urls[1], "source": "B"})
    assert [r["status"] for r in b.rows()] == [board.DONE]
    b.close()


@pytest.mark.parametrize("jd,want", [
    ("Must be legally authorized to work in the U.S. without the need for visa sponsorship now or in the future.", "E"),
    ("Applicants requiring sponsorship now or in the future (e.g., F-1 STEM OPT, H-1B) will not be considered.", "E"),
    ("Sponsorship is not available for this position now or in the future.", "E"),
    ("This role is not eligible for CPT, OPT or sponsorship.", "E"),
    ("U.S. citizenship is required.", "E"),
    ("Must be a U.S. Citizen, a permanent resident, or an alien authorized to work in the U.S. for this employer.", "B"),
    ("Must be authorized to work in the United States for any employer.", "D"),
    ("Future sponsorship may be considered in limited circumstances.", "B"),
    ("Visa sponsorship offered: yes", "B"),
    ("We value citizenship and good corporate citizens. Company sponsored lunches.", "B"),
    ("Equal opportunity regardless of citizenship or immigration status, now or in the future.", "B"),
    ("F-1 students on CPT are welcome. We will not sponsor visas now or in the future.\nVisa sponsorship offered: yes", "D"),
    ("", "D"),
])
def test_wordings(hist, jd, want):
    assert rate(jd, hist)[0] == want


def test_records_that_do_not_count(hist):
    assert "相近职位只有两年前的" in rate("A data internship.", hist, "Oldco")[1]["why"]
    assert "一件也没有" in rate("A data internship.", hist, "Welder")[1]["why"]
    assert rate("A data internship.", hist, "Denied")[1]["history"]["cases"] == 0
    names = [c["names"][0] for c in sponsor.companies(hist, list(sponsor_data.FIELDS), 9)]
    assert "Body Shop LLC" not in names and "Kforce Inc." not in names and "Acme Analytics Financial LLC" in names


def test_alias(tmp_path, hist):
    (tmp_path / "a.json").write_text(json.dumps({"Acme Brand": ["Acme Analytics, Inc."]}), encoding="utf-8")
    h = sponsor.History(tmp_path / "s.db", tmp_path / "a.json")
    assert rate("A data internship.", h, "Acme Brand")[0] == "B" and rate("A data internship.", h, "Acme")[0] == "D"


def test_update_only_writes_the_grade(tmp_path, monkeypatch, hist):
    monkeypatch.setattr(board, "DB_PATH", tmp_path / "t.db")
    b = board.Board()
    b.add({"id": "x", "category": "数据", "company": "Acme Analytics", "title": "Data Intern", "url": "https://e.com", "ats": "greenhouse", "stage": "eligible", "jd": "No sponsorship now or in the future."})
    b.conn.execute("UPDATE jobs SET advice = '建议投'")
    before = {k: b.get("x")[k] for k in ("status", "advice", "stage", "note", "resume")}
    assert sponsor.update(b, hist) == 1 and sponsor.update(b, hist) == 0
    r = b.get("x")
    assert r["sponsor"] == "E" and sponsor.group(r) == "跳过" and {k: r[k] for k in before} == before
    assert board.page_rows(b)[0]["group"] == "跳过" and b.export().exists() and "[E]" in sponsor.show(b)
    b.close()


def test_hunt_keeps_only_matching_us_summer_internships(tmp_path, monkeypatch, hist):
    import os

    import find_jobs
    monkeypatch.setattr(board, "DB_PATH", tmp_path / "t.db")
    web = tmp_path / "web.json"
    web.write_text("[]", encoding="utf-8")
    os.utime(web, (1e9, 1e9))
    monkeypatch.setattr(find_jobs, "WEB_JOBS", web)
    monkeypatch.setattr(find_jobs, "load_jobs", lambda: [])
    job = lambda n, t, place="New York, NY": {"title": t, "absolute_url": f"https://job-boards.greenhouse.io/acmeanalytics/jobs/{n}", "location": {"name": place}}  # noqa: E731
    pages = {"https://boards-api.greenhouse.io/v1/boards/acmeanalytics": {"name": "Acme Analytics"},
             "https://boards-api.greenhouse.io/v1/boards/acmeanalytics/jobs": {"jobs": [
                 job(1000001, "Data Analyst Intern, Summer 2027"), job(1000002, "Data Analyst"), job(1000003, "Data Intern, Summer 2026"),
                 job(1000004, "Data Analyst Intern", "London, UK"), job(1000006, "Data Intern 2027", "PL-Warsaw-Lixa C"), job(1000007, "Data Intern 2027", "Toronto"),
                 job(1000008, "Product Design Intern"), job(1000005, "Mechanical Intern")]}}
    b = board.Board()
    x = sponsor.hunt(b, hist, ["数据科学"], 5, get=pages.get)
    assert [j["title"] for j in x["new"]] == ["Data Analyst Intern, Summer 2027"] == [j["title"] for j in json.loads(web.read_text(encoding="utf-8"))]
    assert web.stat().st_mtime == 1e9 and not sponsor.hunt(b, hist, ["数据科学"], 5, get=pages.get)["new"]
    b.close()


@pytest.mark.parametrize("place, title, us", [
    ("Baltimore", "Data Intern", True), ("Sunnyvale", "Data Intern", True), ("Washington, D.C.", "Data Intern", True), ("Hybrid", "Data Intern - Bloomington, Indiana", True),
    ("Indianapolis, IN", "Data Intern, Indiana", True), ("New York, NY", "Data Intern - India", False), ("Birmingham", "Data Intern", False), ("Bangalore", "Data Intern", False),
])
def test_which_places_are_in_the_us(place, title, us):
    assert sponsor.in_us(place, title) == us


@pytest.mark.parametrize("title, yes", [
    ("Data Intern", True), ("Global Partnerships Sales - Summer 2027 Student Associate", True), ("Summer Consultant", True), ("Marketing Student Experience - Summer 2027", True),
    ("IT Intern Project Coordinator", True),
    ("Internship Coordinator", False), ("Coordinator of Internships", False), ("Intern Program Specialist", False),  # 管实习生的正式员工
    ("Summer Camp Counselor", False), ("Summer School Teacher", False), ("Internal Auditor", False)])
def test_which_titles_are_internships(title, yes):
    assert bool(sponsor.intern(title)) is yes
