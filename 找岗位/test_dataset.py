"""dataset.py：公开数据集里挑岗位。都是编的数据，不联网。"""
import json

import board
import dataset as d
import find_jobs
import gate
import more_boards
import pytest
from jobagent import rules
from test_board import b  # noqa: F401
from test_line import home  # noqa: F401
from test_more_boards import wants  # noqa: F401


def row(**more):
    return {"title": "Data Intern", "url": "https://acme.wd5.myworkdayjobs.com/Careers/job/Austin-TX/Data-Intern_R1", "company": "Acme", "location": "Austin, TX", "country_iso": "US",
            "posted_at": None, "fetched_at": "2026-12-27", "description": "<p>Master students welcome</p>"} | more


@pytest.mark.parametrize("change, kept", [
    ({}, True), ({"title": "Data Analyst"}, False), ({"fetched_at": "2026-12-01"}, False), ({"country_iso": "MY"}, False),
    ({"country_iso": None}, True), ({"country_iso": None, "location": "Kuala Lumpur"}, False),
    ({"country_iso": None, "location": "", "url": "https://dhl.example/JobDetail/EXP-APEC-MY-Internship/1"}, False),  # 看不出在哪国的不要
    ({"country_iso": None, "location": "", "url": "https://koch.example/JobDetail/United-States-Intern/1"}, True),
    ({"url": "https://pwc.wd3.myworkdayjobs.com/nonpublic_postings/job/x/Intern_1"}, False),
])
def test_only_fresh_american_internships(change, kept):
    assert bool(d.posting("workday", row(**change), "2026-12-23")) is kept


def test_an_unclear_place_is_american_when_the_whole_firm_is():
    """Cincinnati Financial 只写“Multiple Locations”；公司别的岗位九成五以上在美国的，才算。"""
    r = row(country_iso=None, location="Multiple Locations", url="https://acme.taleo.net/careersection/ex/jobdetail.ftl?job=1")
    assert d.posting("taleo", r, "2026-12-23") is None and d.posting("taleo", r, "2026-12-23", {"Acme"})
    assert d.posting("taleo", r | {"country_iso": "MY"}, "2026-12-23", {"Acme"}) is None


@pytest.mark.parametrize("title, text, kept", [
    ("Software Development - Summer 2027", "Our internship program runs for 12 weeks. As an intern you will write code.", True),
    ("Software Development - Summer 2027", "Prior internship experience preferred.", False),        # 只是说有实习经历更好
    ("Software Engineer, New Grad - Summer 2027", "Our internship program. As an intern you will write code. Interns rotate.", False),
    ("Software Development", "Our internship program runs for 12 weeks. As an intern you will write code.", False)])
def test_an_internship_that_does_not_say_so_in_its_name(title, text, kept):
    got = d.posting("workday", row(title=title, description=text), "2026-12-23")
    assert bool(got) is kept and (not kept or got["intern"])


def test_how_each_firm_writes_its_addresses_is_kept(monkeypatch, tmp_path):
    import duckdb
    monkeypatch.setattr(more_boards, "SHAPES", tmp_path / "网址写法.json")
    with duckdb.connect() as c:
        c.execute(f"COPY (SELECT 'https://f' || i || '.csod.com/ux/ats/careersite/3/home/requisition/1?c=f' AS url, 'Clerk' AS title FROM range(120) t(i) "
                  f"UNION ALL SELECT 'https://f8.csod.com/ux/ats/careersite/' || i || '/home/requisition/9?c=f', CASE i WHEN 1 THEN 'Data Intern' ELSE 'Clerk' END FROM (VALUES (1), (3), (3)) v(i)) TO '{tmp_path}/cornerstone.parquet' (FORMAT parquet)")
        c.execute(f"COPY (SELECT 'https://careers.acme.com/job/boston/x/1/100000' || i AS url, CASE i WHEN 1 THEN 'Data Intern' ELSE 'Clerk' END AS title FROM range(3) t(i)) TO '{tmp_path}/{d.SHELL}.parquet' (FORMAT parquet)")
    assert d.save_shapes(tmp_path) == 121
    known = more_boards.read_shapes()
    assert known["cornerstone", "f7"] == "3" and known["cornerstone", "f8"] == "1" and [k for k in known if k[0] == "radancy"] == [("radancy", "careers.acme.com:1000001")]
    (tmp_path / "cornerstone.parquet").unlink()
    assert d.save_shapes(tmp_path) == 0 and more_boards.read_shapes() == known  # 那天没下全，不冲掉


def test_a_teamtailor_job_on_the_employers_own_address_is_marked():
    """careers.robot.com/jobs/619654-… 光看网址认不出是 Teamtailor，投递的时候就不知道怎么填：加上记号。"""
    urls = ("https://careers.beta.example/jobs/619654-data-intern", "https://careers.beta.example/jobs/619654-data-intern?x=1", "https://beta.teamtailor.com/jobs/619654-data-intern")
    got = [d.posting("teamtailor", row(url=u), "2026-12-23")["url"] for u in urls]
    assert got == [urls[0] + "?ats=teamtailor", urls[1] + "&ats=teamtailor", urls[2]] and {rules.detect_ats(u) for u in got} == {"teamtailor"}


def test_an_eightfold_job_on_the_employers_own_address_is_marked():
    """www.careers.teva/careers/job/… 光看网址也认不出；MongoDB 的 /careers/job/?gh_jid= 是 Greenhouse，不走这里。"""
    urls = ("https://www.careers.beta.example/careers/job/563208/data-intern", "https://beta.eightfold.ai/careers/job/563208")
    got = [d.posting("eightfold", row(url=u), "2026-12-23")["url"] for u in urls]
    assert got == [urls[0] + "?ats=eightfold", urls[1]] and {rules.detect_ats(u) for u in got} == {"eightfold"}


def test_isolved_hire_is_applicantpro():
    """同一套系统换了个名字，数据集里单独一个文件，原来没读。"""
    url = "https://acme.isolvedhire.com/jobs/1910312"
    assert "isolved_hire" in d.SYSTEMS and d.posting("isolved_hire", row(url=url), "2026-12-23")["ats"] == "applicantpro" == rules.detect_ats(url)


def test_no_employer_gets_more_than_its_share_and_2027_goes_first():
    new = [{"company": "Acme, Inc.", "title": t, "url": f"https://x.example/{t}"} for t in ("A Intern", "B Intern", "C Intern 2027")]
    had = [{"company": "Acme", "url": "https://x.example/0", "status": s, "ats": "workday"} for s in (board.DONE, board.DROPPED)]
    assert [j["title"] for j in d.cap(new, had, 3)] == ["C Intern 2027", "A Intern"]


def test_one_workday_opening_at_two_doors_is_one_job():
    new = [{"company": c, "title": "App Co-Op", "url": f"https://ameren.wd1.myworkdayjobs.com/{u}"} for c, u in
           (("Collegiate Job Application Portal", "collegiate/job/St-Louis-MO/App_034623"), ("Ameren", "external/job/St-Louis-MO/App_034623-1"))]
    assert [j["company"] for j in d.cap(new, [], 5)] == ["Ameren"]
    assert d.cap(new, [{"company": "Ameren Corp", "url": new[1]["url"], "status": board.DROPPED, "ats": "workday"}], 5) == []


def test_the_text_comes_from_the_dataset_not_from_the_site(wants, monkeypatch):  # noqa: F811
    monkeypatch.setattr(more_boards, "read", lambda *a: pytest.fail("不该去问网站"))
    plan = {"Workday进得去的机房": ["wd12"], "Workday也去找的机房": ["wd5"]}
    new, pages, _ = more_boards.sift([d.posting("workday", row(), "2026-12-23"), d.posting("avature", row(url="https://careers.beta.example/JobDetail/7", company="Beta", title="Data Science Intern"), "2026-12-23")], wants, plan, reader=d.with_text)
    assert [j["jd"] for j in new] == ["Master students welcome"] * 2
    assert ("workday", "acme.wd5.myworkdayjobs.com/Careers") in pages


def test_half_a_text_is_not_used(wants, monkeypatch, tmp_path):  # noqa: F811
    """Cornerstone 在数据集里只有半截正文，“只收本科生”不在里面：正文留空，也不放进当天的缓存，find_jobs 才会去官网读全文。"""
    found = [d.posting(s, row(url=u, company=c), "2026-12-23") for s, u, c in (("cornerstone", "https://beta.csod.com/ux/ats/careersite/4/home/requisition/7?c=beta", "Beta"), ("workday", row()["url"], "Acme"))]
    new, _, _ = more_boards.sift(found, wants, {"Workday进得去的机房": ["wd5"]}, reader=d.with_text)
    new = d.without_half(new)
    assert {j["company"]: j["jd"] for j in new} == {"Beta": "", "Acme": "Master students welcome"}
    monkeypatch.setattr(find_jobs, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(find_jobs, "WEB_JOBS", tmp_path / "none.json")
    monkeypatch.setattr(more_boards.boards, "save_found", lambda jobs: None)
    more_boards.add(new)
    assert [p.stem for p in (tmp_path / "cache").iterdir()] == [rules.job_id(row()["url"])]


def test_a_job_without_its_text_gets_it_from_the_dataset(b):  # noqa: F811
    def job(jid, url, text=""):
        b.add({"id": jid, "category": "数据", "company": "Acme", "title": "Data Intern", "location": "Austin, TX", "url": url, "ats": "workday", "jd": text, "problem": "" if text else "官网不让程序读"})
    job("a", "https://acme.wd5.myworkdayjobs.com/en-US/Careers/job/Austin-TX/Data-Intern_JR123456")
    job("b", "https://acme.wd5.myworkdayjobs.com/Careers/job/Austin-TX/Data-Intern_JR999999")  # 数据集里没有这个编号
    job("c", "https://acme.wd5.myworkdayjobs.com/Careers/job/Austin-TX/Data-Intern_JR777777", "had one")
    job("d", "https://acme.wd5.myworkdayjobs.com/Careers/job/Austin-TX/Data-Intern_JR555555")  # 数据集里也没有正文
    job("e", "https://acme.wd5.myworkdayjobs.com/Careers/job/Austin-TX/Data-Intern_R26_1139")  # 数据集里那个是去年的
    long = "<p>" + "Master students welcome. " * 40 + "</p>"
    found = [row(url=f"https://acme.wd5.myworkdayjobs.com/Campus/job/Austin-TX/Data-Intern_JR{n}", description=text) for n, text in (("123456-1", long), ("777777", long), ("555555", ""))] + [
        row(url="https://acme.wd5.myworkdayjobs.com/Careers/job/Austin-TX/Data-Intern_R25_1139", description=long)]
    assert d.fill_in(b, found, dry=True) == ["a"] and not b.get("a")["jd"]
    assert d.fill_in(b, found) == ["a"]
    assert b.get("a")["jd"].startswith("Master students welcome.") and b.get("a")["problem"] == d.FROM_DATA
    assert [b.get(x)["jd"] for x in "bcde"] == ["", "had one", "", ""]


def test_the_number_after_the_question_mark_belongs_to_the_job(b):  # noqa: F811
    """Taleo 的岗位编号写在问号后面：去掉以后一家公司的岗位全成了同一个，会补成别的岗位的正文。"""
    at = "https://acme.taleo.net/careersection/2/jobdetail.ftl?job="
    for n in ("7", "8"):
        b.add({"id": n, "category": "数据", "company": "Acme", "title": f"Intern {n}", "location": "Austin, TX", "url": at + n, "ats": "taleo", "jd": "", "problem": "官网不让程序读"})
    assert d.fill_in(b, [row(url=at + "9", description="<p>" + "Another job. " * 60 + "</p>"), row(url=at + "8&utm_source=x", description="<p>" + "The eighth. " * 60 + "</p>")]) == ["8"]
    assert b.get("8")["jd"].startswith("The eighth.") and not b.get("7")["jd"]


def test_a_job_nobody_will_pick_takes_no_place():
    """五个名额里两个条件拿不准，能投的新岗位进不来。"""
    job = lambda n, verdict, status=board.NEW, advice="建议投": {"id": str(n), "company": "Acme", "url": f"https://a.com/{n}", "ats": "paycor", "status": status, "advice": advice, "hard": json.dumps({"verdict": verdict})}  # noqa: E731
    new, plan = [{"company": "Acme", "title": f"Intern {n}", "url": f"https://a.com/n{n}"} for n in range(5)], {}
    had = [job(1, gate.PASS, board.DONE), job(2, gate.PASS), job(3, gate.ASK, advice="先确认"), job(4, gate.PASS, advice="不建议投"), job(5, "", advice="")]
    assert len(d.cap(new, had, 5, plan)) == 2  # 投过的、能投的、还没核对的占着
    assert len(d.cap(new, had, 5)) == 0
    # 没读到 JD 的也还没核对；拿不准、但本人说了也投的，自动投会挑：都占着
    assert len(d.cap(new, [job(1, "", advice="没读到 JD"), job(2, gate.NOJD, advice="没读到 JD"), job(3, gate.ASK, advice="先确认")], 5, {"拿不准也投的岗位": ["3"]})) == 2
