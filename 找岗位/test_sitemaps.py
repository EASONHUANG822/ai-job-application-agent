"""sitemaps.py：公司官网公开的岗位目录。网站都是假的，不联网。"""
import json
import sys

import more_boards as m
import pytest
import sitemaps as s
from test_board import b  # noqa: F401
from test_line import home  # noqa: F401

ROOT = "https://jobs.acme.example/job/"
PAGE = ('<meta itemprop="addressLocality" content="%s"><meta itemprop="addressRegion" content="%s"><meta itemprop="addressCountry" content="%s">'
        '<meta itemprop="hiringOrganization" content="Acme &amp; Co"><span itemprop="title" data-x="1">%s </span>')


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path):
    monkeypatch.setattr(s, "NAP", 0), monkeypatch.setattr(s, "HOSTS", tmp_path / "名单.json"), monkeypatch.setattr(s, "SEEN", tmp_path / "看过.json")
    monkeypatch.setattr(sys, "argv", ["sitemaps.py"])


class Web:
    def __init__(self, **pages):
        self.pages, self.asked = pages, []

    def __call__(self, session, url):
        self.asked.append(url)
        got = self.pages.get(url.split("://", 1)[1], "")
        if isinstance(got, int):
            raise s.Refused(got)
        return got


def web(urls, **more):
    return Web(**{"jobs.acme.example/robots.txt": "User-agent: *\nSitemap: https://jobs.acme.example/all.xml\n", "jobs.acme.example/all.xml": "<loc>https://jobs.acme.example/part1.xml</loc>",
                  "jobs.acme.example/part1.xml": "".join(f"<loc>{u}</loc>" for u in urls)}, **more)


def test_the_site_says_itself_where_its_catalogue_is():
    got = s.catalogue("jobs.acme.example", web([ROOT + "Boston-Data-Intern-MA-02110/1234567800/", ROOT + "Boston-Nurse-MA-02110/1234567900/", "https://jobs.acme.example/go/Internships/99/"]))
    assert got == [ROOT + "Boston-Data-Intern-MA-02110/1234567800/"]


@pytest.mark.parametrize("path, want", [
    ("Boston-Data-Intern-MA-02110/1234567800/", ("Boston Data Intern", "MA, US")),
    ("Virtual-Two-Data-Engineer-Intern-CO-80203-1776/1458736600/", ("Virtual Two Data Engineer Intern", "CO, US")),
    ("Data-Intern%2C-United-States/1234567800/", ("Data Intern, United States", "US")),
    ("Milano-Corporate-Controller-Internship-MI/1442295933/", ("Milano Corporate Controller Internship", "MI, US")),  # 看了岗位页才知道是米兰
    ("Kuala-Lumpur-Intern-Fede-55188/1371831157/", None),
    ("Boston-Data-Intern-MA-02110/", None)])
def test_what_an_address_tells(path, want):
    got = s.entry(ROOT + path, "Acme")
    assert (got and (got["title"], got["location"])) == want
    assert not got or got["url"].endswith("/?ats=successfactors") and m.rules.detect_ats(got["url"]) == "successfactors"


def test_the_page_has_the_last_word():
    j = s.entry(ROOT + "Boston-Data-Intern-MA-02110/1234567800/", "")
    got = s.details(j, PAGE % ("Boston", "MA", "US", "Data Intern &ndash; Summer 2027"))
    assert (got["title"], got["location"], got["company"]) == ("Data Intern – Summer 2027", "Boston, MA, US", "Acme & Co")
    assert s.details(j, PAGE % ("Milano", "MI", "IT", "Data Intern")) is None
    plain = s.details({**j, "company": "Lockheed"}, '<meta property="og:title" content="Data Engineer-Intern" />')  # 洛克希德的页面不写地点
    assert (plain["title"], plain["location"], plain["company"]) == ("Data Engineer-Intern", "MA, US", "Lockheed")


def test_a_site_that_refuses_rests_and_429_stops_the_round(monkeypatch):
    monkeypatch.setattr(s, "LANES", 1)
    no, w = {}, Web(**{"a.example/robots.txt": 403, "b.example/robots.txt": 429})
    got, why = s.scan({"a.example": "A", "b.example": "B", "c.example": "C"}, no, w)
    assert got == [] and list(no) == ["a.example"] and why["不让程序看"] == 1 and w.asked == ["https://a.example/robots.txt", "https://b.example/robots.txt"]
    assert s.scan({"a.example": "A"}, no, w)[0] == [] and len(w.asked) == 2


def test_a_round_reads_each_page_once(home, monkeypatch, capsys):  # noqa: F811
    good, abroad = ROOT + "Boston-Data-Intern-MA-02110/1234567800/", ROOT + "Milano-Data-Internship-MI/1234567801/"
    w = web([good, abroad, ROOT + "Boston-Nurse-Intern-MA-02110/1234567802/"], **{good.split("://")[1]: PAGE % ("Boston", "MA", "US", "Data Intern"),
                                                                                 abroad.split("://")[1]: PAGE % ("Milano", "MI", "IT", "Data Internship")})
    s.HOSTS.write_text(json.dumps({"jobs.acme.example": "Newco"}), encoding="utf-8")
    monkeypatch.setattr(m, "on_site", lambda j: {**j, "jd": "You will analyse data. Bachelor's or master's students welcome. Summer 2027."})
    put = []
    monkeypatch.setattr(m, "add", put.extend), monkeypatch.setattr(m, "to_board", lambda b, new: len(new)), monkeypatch.setattr(s.manager, "load_plan", lambda: {"同一家公司一共最多": 5})
    s.main(w)
    assert [(j["company"], j["title"], j["location"]) for j in put] == [("Newco", "Data Intern", "Boston, MA, US")]
    n = len([u for u in w.asked if "/job/" in u])
    s.main(w)
    assert len([u for u in w.asked if "/job/" in u]) == n == 2 and len(put) == 1  # 读过正文的不再读
