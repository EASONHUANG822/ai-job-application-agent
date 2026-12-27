"""dataset.py：公开数据集里挑岗位。都是编的数据，不联网。"""
import board
import dataset as d
import more_boards
import pytest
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
