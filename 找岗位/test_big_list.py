"""big_list.py：每天轮着扫大名单。网站都是假的，不联网。"""
import json

from test_board import b  # noqa: F401  要最先导入：它先把资料夹换成临时的
import big_list as m  # noqa: E402
import boards  # noqa: E402
import more_boards  # noqa: E402
import pytest  # noqa: E402

NAMES = {"greenhouse": {"a": "", "b": "", "c": ""}, "paylocity": {"p1": "Pay One", "p2": "Pay Two"}}


@pytest.fixture
def place(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "STATE", tmp_path / "s.json")
    monkeypatch.setattr(boards, "MORE", tmp_path / "more.json")
    return tmp_path


def job(title="Data Analyst Intern - Summer 2027", where="Austin, TX, United States", n=1):
    return {"title": title, "url": f"https://recruiting.paylocity.com/Recruiting/Jobs/Details/{n}", "location": where, "posted": "", "us": True}


def test_the_longest_unseen_come_first_and_hiring_ones_every_day():
    now = 1_000_000
    s = {"asked": {"greenhouse/a": now - 100, "greenhouse/b": now - 9, "paylocity/p1": now - 25 * 3600, "paylocity/p2": 5}, "good": ["paylocity/p1", "greenhouse/b"], "held": {}}
    assert m.turn(NAMES, s, now, {"greenhouse": 2, "paylocity": 1}) == {"greenhouse": ["c", "a"], "paylocity": ["p1"]}


def test_a_resting_site_is_left_alone():
    assert m.turn(NAMES, {"asked": {}, "good": [], "held": {"greenhouse": 200}}, 100, {"greenhouse": 2, "paylocity": 1}) == {"paylocity": ["p1"]}


def test_one_site_that_says_too_fast_stops_only_itself(b, place, monkeypatch):  # noqa: F811
    asked = []

    def get(site, slug):
        asked.append((site, slug))
        if site == "greenhouse":
            raise boards.Limited(7200, "7200")
        return []
    n, _ = m.scan(NAMES, get, {"greenhouse": 3, "paylocity": 2})
    s = m.load()
    assert sorted(asked) == [("greenhouse", "a"), ("paylocity", "p1"), ("paylocity", "p2")] and n["公司"] == 2
    assert s["held"]["greenhouse"] > m.time.time() + 7000 and set(s["asked"]) == {"paylocity/p1", "paylocity/p2"}
    assert m.left(NAMES, s) == {"greenhouse": 3, "paylocity": 0}


def test_what_fits_goes_on_the_board_and_the_day_is_counted(b, place, monkeypatch):  # noqa: F811
    put = []
    monkeypatch.setattr(more_boards, "on_site", lambda j: {**j, "jd": "Work with data."})
    monkeypatch.setattr(more_boards, "add", lambda new: put.extend(new) or len(new))
    monkeypatch.setattr(more_boards, "to_board", lambda b, new: len(new))
    get = lambda site, slug: [job(), job("Nurse", n=2), job("Data Analyst Intern", "Paris, France", 3) | {"us": False}] if slug == "p1" else []  # noqa: E731
    n, new = m.scan(NAMES, get, {"paylocity": 2})
    assert [j["company"] for j in put] == ["Pay One"] == [j["company"] for j in new] and n["岗位"] == 3 and n["实习"] == 2 and n["放进总表"] == 1
    m.scan(NAMES, lambda *a: [], {"paylocity": 2})
    s = m.load()
    assert s["good"] == ["paylocity/p1"] and list(s["days"].values()) == [{"公司": 4, "岗位": 3, "实习": 2, "放进总表": 1}]


def test_nothing_is_marked_as_seen_when_the_round_breaks(b, place, monkeypatch):  # noqa: F811
    monkeypatch.setattr(more_boards, "sift", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        m.scan(NAMES, lambda *a: [], {"paylocity": 2})
    assert not m.load()["asked"]


def test_reading_a_paylocity_page():
    page = "<script>window.pageData = " + json.dumps({"Jobs": [
        {"JobId": 7, "JobTitle": "Data  Intern", "PublishedDate": "2026-12-23", "IsInternal": False, "JobLocation": {"City": "PITTSBURGH", "State": "PA", "Country": "USA"}},
        {"JobId": 8, "JobTitle": "Inside only", "IsInternal": True, "JobLocation": None}, {"JobId": 9, "JobTitle": "Clerk", "LocationName": "HQ", "JobLocation": None}]}) + ";</script>"
    got = m.paylocity(page)
    assert [(j["title"], j["location"], j["us"]) for j in got] == [("Data Intern", "PITTSBURGH, PA, United States", True), ("Clerk", "HQ", False)]
    assert got[0]["url"].endswith("/Recruiting/Jobs/Details/7") and m.paylocity("<html>") == []


def test_reading_a_breezy_page():
    one = {"name": "Data Intern", "url": "https://x.breezy.hr/p/1", "location": {"city": "Austin", "state": {"id": "TX"}, "country": {"id": "US"}}, "company": {"name": "X Co"}}
    assert m.breezy(json.dumps([one]))[0] == {"title": "Data Intern", "url": "https://x.breezy.hr/p/1", "location": "Austin, TX, United States", "posted": "", "us": True, "company": "X Co"}


@pytest.mark.parametrize("code, stops", [(429, True), (403, True), (404, False), (500, False)])
def test_a_refusal_stops_the_site_and_is_not_worked_around(monkeypatch, code, stops):
    r = type("R", (), {"status_code": code, "headers": {}, "text": ""})()
    monkeypatch.setattr(m, "NAP", 0)
    monkeypatch.setattr(m.http, "session", lambda **k: type("S", (), {"get": lambda self, *a, **k: r})())
    if stops:
        with pytest.raises(boards.Limited) as e:
            m.ask("paylocity", "p1")
        assert e.value.seconds >= 3600
    else:
        assert m.ask("paylocity", "p1") == []


def test_two_programs_writing_at_once_lose_nothing(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import find_jobs
    monkeypatch.setattr(find_jobs, "WEB_JOBS", tmp_path / "w.json")
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: boards.save_found([{"url": f"https://x/{i}"}]), range(60)))
    assert len(json.loads((tmp_path / "w.json").read_text())) == 60
