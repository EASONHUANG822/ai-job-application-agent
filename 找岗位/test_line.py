import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import board
import board_list
import boards
import clerk
import company
import find_jobs
import line
import manager
import pytest
from jobagent import http, rules
from test_board import b, job  # noqa: F401

NOW = "2026-12-20T00:00:00Z"


def test_known_pages_come_from_the_addresses_already_seen():
    rows = [("https://boards.greenhouse.io/acme/jobs/1", "Acme"), ("https://job-boards.greenhouse.io/Acme/jobs/2", "Acme Inc"), ("https://boards.greenhouse.io/embed/job_app?for=beta&token=3", "Beta"),
            ("https://jobs.ashbyhq.com/Gamma/x", "Gamma"), ("https://x.wd1.myworkdayjobs.com/a", "W"), (None, "N")]
    assert boards.known(rows) == {("greenhouse", "acme"): "Acme", ("greenhouse", "beta"): "Beta", ("ashby", "Gamma"): "Gamma"}


@pytest.mark.parametrize("change, take", [({}, True), ({"title": "Data Analyst"}, False), ({"title": "Data Analyst Intern, Fall 2027"}, False), ({"title": "Mechanical Intern"}, False), ({"title": "Data PhD Intern"}, False), ({"title": "Data Analyst - Co-op/Internship"}, False),
                                          ({"location": "Toronto, Canada"}, False), ({"posted": "2026-09-01T00:00:00Z"}, False), ({"posted": ""}, True)])
def test_only_what_he_asked_for(change, take):
    """方向、季节、美国，和设了天数时的“发布太久的不投”。"""
    j = {"title": "Data Analyst Intern", "location": "New York, NY", "posted": datetime.now().astimezone().isoformat(), "url": "u", **change}
    assert boards.wanted(j, {"titles": [r"\bdata\b"], "exclude": ["mechanical"]}, find_jobs.words(["phd"]), 30) == take


@pytest.fixture
def home(b, tmp_path, monkeypatch):  # noqa: F811
    (tmp_path / "data").mkdir(), (tmp_path / "config").mkdir()
    (tmp_path / "config/settings.yaml").write_text("focus: {titles: ['\\bdata\\b']}\nmax_age_days: 30\n", encoding="utf-8")
    import sqlite3
    db = sqlite3.connect(tmp_path / "data/jobagent.db")
    db.execute("CREATE TABLE jobs (id, url, company, reason, last_seen)")
    db.execute("INSERT INTO jobs VALUES ('x', 'https://boards.greenhouse.io/acme/jobs/1', 'Acme', '岗位已关闭', '2026-12-24T10:00:00')")
    db.commit(), db.close()
    monkeypatch.setattr(find_jobs, "AUTOAPPLY", tmp_path), monkeypatch.setattr(find_jobs, "WEB_JOBS", tmp_path / "web.json"), monkeypatch.setattr(boards, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(boards, "MORE", tmp_path / "more.json"), monkeypatch.setattr(boards, "applicant", lambda: {"level": "master"}), monkeypatch.setattr(boards, "NAP", 0)
    return tmp_path


def test_a_scan_adds_each_new_job_once(b, home):  # noqa: F811
    jobs = [{"title": "Data Intern", "url": "https://boards.greenhouse.io/acme/jobs/7", "location": "Boston, MA", "posted": ""}, {"title": "Sales Intern", "url": "https://boards.greenhouse.io/acme/jobs/8", "location": "Boston, MA", "posted": ""}]
    got = boards.scan(b, lambda where: jobs)
    assert got["new"] == 1 and [w["title"] for w in json.loads(find_jobs.WEB_JOBS.read_text())] == ["Data Intern"] and boards.last()["boards"] == 1
    assert boards.scan(b, lambda where: jobs)["new"] == 0


def test_the_longer_list_is_scanned_too_each_page_once(home):
    boards.MORE.write_text(json.dumps([{"ats": "greenhouse", "board": "newco", "company": "NewCo"}, {"ats": "ashby", "board": "gamma", "company": "Gamma Page"},
                                       {"ats": "greenhouse", "board": "acme", "company": "Acme Careers"}, {"ats": "lever", "board": "z", "company": "Z"}]), encoding="utf-8")
    assert boards.places([("https://boards.greenhouse.io/acme/jobs/1", "Acme"), ("https://jobs.ashbyhq.com/Gamma/1", "Gamma")]) == {
        ("greenhouse", "acme"): "Acme", ("ashby", "Gamma"): "Gamma", ("greenhouse", "newco"): "NewCo"}  # 见过的用原来的写法；别的招聘系统不扫
    boards.MORE.unlink()
    assert boards.places([]) == {}


def names(*pages):
    boards.MORE.write_text(json.dumps([{"ats": a, "board": n, "company": n, "focus": f} for a, n, f in pages]), encoding="utf-8")


def test_one_429_ends_the_whole_round_and_waits_as_long_as_the_site_says(b, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(boards, "AT_ONCE", 1), names(("greenhouse", "b1", False), ("greenhouse", "c1", False), ("greenhouse", "d1", False), ("ashby", "e1", False))
    asked, full = [], [True]

    def get(where):
        asked.append(where[1])
        if where[1] == "c1" and full[0]:
            raise boards.Limited(7200, "7200")
        return [{"title": "Data Intern", "url": f"https://boards.greenhouse.io/{where[1]}/jobs/123456{len(asked)}", "location": "Boston, MA", "posted": ""}]
    got = boards.scan(b, get)
    assert asked == ["acme", "b1", "c1"] and got["new"] == 2 and got["boards"] == 2  # 别的系统也不再问；前面读到的照样留下
    assert 7190 < got["held"]["greenhouse"] - time.time() <= 7200 and "greenhouse 返回 429，Retry-After：7200；这一轮问了 2 家" in got["said"][0]
    asked.clear(), boards.scan(b, get)
    assert asked == ["e1"] and "greenhouse" in boards.last()["held"]  # 歇的时候不问它，别的照扫
    full[0] = False
    boards.STATE.write_text(json.dumps(boards.last() | {"held": {"greenhouse": time.time() - 1}}), encoding="utf-8")
    asked.clear(), boards.scan(b, get)
    assert asked[:2] == ["c1", "d1"] and boards.last()["held"] == {} and len(boards.last()["said"]) == 1  # 歇够了，上次没问到的先问；它说过的话留着查


def test_pages_not_reached_come_first_next_time(b, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(boards, "AT_ONCE", 1), monkeypatch.setattr(boards, "BATCH", 3), monkeypatch.setattr(boards, "FIRST", 2)
    names(("greenhouse", "b1", True), ("greenhouse", "c1", True), ("greenhouse", "d1", False), ("ashby", "e1", False), ("ashby", "F1", True))
    rounds = []
    for _ in range(3):
        rounds.append([])
        boards.scan(b, lambda where: rounds[-1].append(where[1]) or [])
    assert rounds[0] == ["b1", "c1", "acme"] and rounds[1] == ["F1", "b1", "d1"]  # 挂过方向对的占两个，其余轮着来；没问过的先来
    assert {n for r in rounds for n in r} == {"acme", "b1", "c1", "d1", "e1", "F1"}  # 三轮以内每家都轮到


@pytest.mark.parametrize("said, low, high", [("120", 120, 120), ("7200", 7200, 7200), ("", 0, 0), ("soon", 0, 0), (format_datetime(datetime.now(timezone.utc) + timedelta(hours=3), usegmt=True), 10700, 10800)])
def test_how_long_to_wait_is_read_from_the_reply(said, low, high):
    assert low <= boards.wait_of(said) <= high


def test_429_is_told_apart_from_an_empty_page(monkeypatch):
    class Reply:
        headers = {"Retry-After": "30"}

        def __init__(self, code): self.status_code = code

        def json(self): return {"jobs": []}
    codes, asked = iter([429, 404]), []
    monkeypatch.setattr(boards, "NAP", 0), monkeypatch.setattr(http, "session", lambda **k: asked.append(k) or type("S", (), {"get": lambda self, url, timeout: Reply(next(codes))})())
    with pytest.raises(boards.Limited) as e:
        boards.ask(("greenhouse", "x"))
    assert (e.value.seconds, e.value.said) == (3600, "30") and asked == [{"retry_429": False}]  # 不自己偷偷再试
    assert boards.ask(("greenhouse", "x")) == []


@pytest.mark.parametrize("title, take", [
    ("Data Intern (MS/PhD)", True), ("PhD Data Intern", False), ("PhD Data New Grad / Masters", False),
    ("Data Co-op", False), ("Data Intern/Co-op", False), ("Data Intern - Fall 2026/Summer 2027", True), ("Data Intern - Fall 2026", False),
    ("Data Intern, Summer 2027 (2028 Graduates)", True), ("Part-time Data Intern, Summer 2027", False), ("Data Internship Recruiter, Summer 2027", False),
])
def test_a_title_is_read_the_same_way_as_the_rest_of_the_program(title, take):
    j = {"title": title, "location": "Boston, MA", "posted": ""}
    assert boards.wanted(j, {"titles": [r"\bdata\b"]}, find_jobs.words(["phd", "new grad"]), None, {"level": "master"}) == take


def test_a_vague_name_on_the_list_gives_way_to_the_name_on_the_company_page(b, home, monkeypatch):  # noqa: F811
    urls = [f"https://job-boards.greenhouse.io/waymo/jobs/123456{n}" for n in range(4)]
    why = ["岗位名称不在你的方向关键词里（settings.yaml 的 focus）"] * 2 + ["岗位已关闭", "岗位名称不在你的方向关键词里（settings.yaml 的 focus）"]
    db = sqlite3.connect(home / "data/jobagent.db")
    db.execute("DROP TABLE jobs"), db.execute("CREATE TABLE jobs (id, url, company, title, ats, locations, date_posted, stage, reason, fit, active, source)")
    db.executemany("INSERT INTO jobs VALUES (?, ?, 'Waymo', ?, 'greenhouse', '[]', 0, 'filtered', ?, NULL, 1, 'Simplify')",
                   [(rules.job_id(u), u, "Sales Intern" if n == 3 else "Intern - Multiple Teams", why[n]) for n, u in enumerate(urls)])
    db.commit(), db.close()
    page = [{"title": t, "url": u, "location": "Mountain View, CA", "posted": ""} for t, u in zip(["Intern, Data Science", "Intern, Hardware", "Intern, Data Engineering", "Sales Intern"], urls)]
    assert [j["title"] for j in boards.scan(b, lambda where: page)["found"]] == ["Intern, Data Science"]  # 已关闭的、页面上的名称也不对的，照旧不要
    got = {j["url"]: j for j in find_jobs.load_jobs()}
    assert (got[urls[0]]["title"], got[urls[0]]["stage"]) == ("Intern, Data Science", "web") and got[urls[1]]["title"] == "Intern - Multiple Teams"
    assert len(find_jobs.load_jobs()) == 3  # 两个名称不对的照旧在，等 岗位分类.yaml 判断


def test_what_he_ruled_out_does_not_come_back_through_the_company_page(b, home):  # noqa: F811
    urls = [f"https://job-boards.greenhouse.io/waymo/jobs/123456{n}" for n in range(4)]
    db = sqlite3.connect(home / "data/jobagent.db")
    db.execute("DROP TABLE jobs"), db.execute("CREATE TABLE jobs (id, url, company, title, ats, locations, date_posted, stage, reason, fit, active, source)")
    db.executemany("INSERT INTO jobs VALUES (?, ?, 'Waymo', ?, 'greenhouse', '[]', 0, 'filtered', ?, NULL, 1, 'Simplify')",
                   [(rules.job_id(u), u, f"Intern {n}", "岗位名称写明是 co-op（你要求 co-op 不投）" if n == 3 else "岗位名称不在你的方向关键词里（settings.yaml 的 focus）") for n, u in enumerate(urls)])
    db.commit(), db.close()
    page = ["Data Intern", "Hardware Intern", "Data Co-op", "Data Intern, Platform"]  # 依次：方向对；方向不对；写明 co-op；榜单上已经写明 co-op
    find_jobs.WEB_JOBS.write_text(json.dumps([{"company": "Waymo", "title": t, "url": u, "location": "", "from": "网上搜到的"} for t, u in zip(page, urls)]), encoding="utf-8")
    assert [j["title"] for j in find_jobs.load_jobs() if j["stage"] == "web"] == ["Data Intern"]


@pytest.mark.parametrize("place, us", [
    ("Palo Alto; Remote; Singapore", True), ("London, UK; NYC", True), ("Boston, MA", True), ("Remote", True), ("Vancouver, WA; Mississauga, Canada", True),
    ("London, UK; Brussels, Belgium", False), ("Toronto, ON, Canada; Remote", False), ("Singapore", False),
])
def test_one_place_in_america_is_enough(place, us):
    assert find_jobs.in_america(place) == us


JOBS = [("https://job-boards.greenhouse.io/Alpha/jobs/1", "Marketing Intern", "Alpha Careers", "Boston", "US"), ("https://jobs.ashbyhq.com/Beta/1-2", "Data Intern", "Beta", "New York, NY", None),
        ("https://job-boards.greenhouse.io/gamma/jobs/1", "Data Intern", "Gamma", "London", "GB"), ("https://job-boards.greenhouse.io/delta/jobs/1", "Accountant", "Delta", "Boston", "US"),
        ("https://eps.com/jobs?gh_jid=5", "Intern", "Eps", "Boston", "US"), ("https://job-boards.greenhouse.io/zeta/jobs/1", "Intern", "Zeta - Invitation Only", "Boston", "US")]


def test_the_list_keeps_pages_with_us_internships():
    got = board_list.build(JOBS, {"eps": "epsilon"}, focus={"titles": [r"\bdata\b"]}, old=[{"ats": "greenhouse", "board": "delta", "company": "Delta Air"}, {"ats": "greenhouse", "board": "gone", "company": "Gone"}])
    assert [m["board"] for m in got if m["focus"]] == ["Beta"] and [(m["ats"], m["board"], m["company"]) for m in got] == [
        ("ashby", "Beta", "Beta"), ("greenhouse", "alpha", "Alpha"), ("greenhouse", "delta", "Delta Air"), ("greenhouse", "epsilon", "Eps")]  # 国外的、不对外的、已经没了的不要


@pytest.mark.parametrize("page, name", [
    ("AccuWeather Careers", "AccuWeather"), ("Vestmark Internship Program", "Vestmark"), ("ACLU - Internships", "ACLU"), ("Smartsheet (University)", "Smartsheet"),
    ("Keyfactor, Inc. Campus Recruiting", "Keyfactor, Inc."), ("Astera Labs Early Career - North America 2027", "Astera Labs"), ("Handshake", "Handshake"), ("Enova International", "Enova International"),
])
def test_the_name_of_a_page_is_cut_down_to_the_employer(page, name):
    assert board_list.employer_name(page) == name


def test_stock_leaves_out_systems_that_are_walled_off(b):  # noqa: F811
    job(b, "g", ats="greenhouse"), job(b, "w", ats="workday")
    plan = manager.load_plan() | {"库存不算的系统": []}
    assert manager.stock(b, plan) - manager.stock(b, plan | {"库存不算的系统": ["workday"]}) == 1


@pytest.mark.parametrize("queued, set_to, opened", [(9, 4, 3), (2, 4, 2), (0, 4, 1), (9, 9, 3), (9, None, 2)])
def test_as_many_lanes_as_there_are_jobs(b, monkeypatch, queued, set_to, opened):  # noqa: F811
    ran = []

    class P:
        def __init__(self, cmd, **k): ran.append(cmd[3:])
        def wait(self): return 3 if len(ran) == 2 else 0
    monkeypatch.setattr(manager.subprocess, "Popen", P)
    for i in range(queued):
        job(b, f"co{i}", board.QUEUED)
    job(b, "w1", board.QUEUED, "workday"), job(b, "w2", board.QUEUED, "workday")
    code = manager.send(b, {"同时投几份": set_to}, ("greenhouse",), ["--only-ats", "greenhouse"])
    assert ran == [["--submit", "--only-ats", "greenhouse"]] * opened and code == (3 if opened == 2 else 0)  # 刹车的退出码要传上去
    ran.clear(), manager.send(b, {"同时投几份": 4}, ("workday",), [])
    assert len(ran) == 1  # Workday 一次只去一家


def test_the_page_shows_every_lane_and_where_it_is(b, home, tmp_path, monkeypatch):  # noqa: F811
    a, z = job(b, "Acme", board.APPLYING, "greenhouse"), job(b, "Done", ats="ashby")
    b.move(z, board.DONE, "投递 agent")
    monkeypatch.setattr(clerk, "DB_PATH", tmp_path / "runs.db"), monkeypatch.setattr(company, "RUNS", tmp_path / "runs.db"), monkeypatch.setattr(company, "WORK", tmp_path / "none")
    monkeypatch.setattr(company, "running", lambda: [("情报", "正在上网找岗位"), ("投递", "正在投递")]), monkeypatch.setattr(company.rounds, "load", lambda: {"next": 5})
    now, ago = datetime.now().isoformat(timespec="seconds"), (datetime.now() - timedelta(seconds=30)).isoformat(timespec="seconds")
    import sqlite3
    conn = sqlite3.connect(tmp_path / "runs.db")
    conn.executescript(clerk.SCHEMA)
    conn.execute("INSERT INTO runs (job_id, start, mode, company, title, ats, step, step_at, pid) VALUES (?, ?, 'submit', 'Acme', 'Intern', 'greenhouse', '总核对', ?, ?)", (a, ago, now, os.getpid()))
    conn.execute("INSERT INTO runs (job_id, start, mode, company, title, end, status, seconds) VALUES (?, ?, 'submit', 'Done', 'Intern', ?, 'submitted', 42)", (z, ago, now))
    conn.commit(), conn.close()
    monkeypatch.setattr(manager, "lanes", lambda plan: 4)
    d = json.loads(line.data())
    assert [x.get("company") for x in d["lanes"]] == ["Acme", None, None, None] and line.PHASES[d["lanes"][0]["phase"]] == "两道核对" and d["lanes"][0]["step"] == "另一个 Claude 在核对整份"
    assert d["each"] == 42 and d["done"][0]["say"] == "投成了" and d["find"]["now"] == ["正在上网找岗位"] and d["hours"][-1] == {"h": time.localtime().tm_hour, "n": 1}


def test_a_click_that_did_not_go_through_is_not_counted_as_sent(b):  # noqa: F811
    """某公司：点了提交、没有确认，后来转手动。占一个名额，但不能写成“投成了”。"""
    ids = {n: job(b, n) for n in ("ok", "later", "lost")}
    for n, to in (("ok", board.DONE), ("later", board.UNSURE), ("lost", board.UNSURE)):
        b.move(ids[n], to, "投递 agent")
    b.move(ids["later"], board.DONE, "CEO", "确认信到了"), b.move(ids["lost"], board.MANUAL, "CEO", "没有确认信")
    assert (b.submitted_today(), len(b.done_today())) == (3, 2)


def test_refill_takes_the_sites_it_can_really_submit_to_first(monkeypatch):
    """Workday 被安全检查挡着，不能排在前面。"""
    monkeypatch.setattr(manager, "load_plan", lambda: {"库存不算的系统": ["workday"]})
    monkeypatch.setattr(find_jobs.history, "load", lambda path: type("H", (), {"blocking_status": lambda self, *a: None})())
    jobs = [{"id": a, "url": f"https://x/{a}", "company": a, "title": "Data Intern", "ats": a, "stage": "pending", "posted": day} for a, day in (("workday", 9), ("oracle", 8), ("lever", 7), ("greenhouse", 1))]
    got = find_jobs.pick(jobs, {"分类": []}, set())
    assert [j["ats"] for j in got[find_jobs.OTHER]] == ["greenhouse", "oracle", "lever", "workday"]


def test_a_site_that_says_too_fast_is_left_alone(b, home, monkeypatch):  # noqa: F811
    """扫得太快，Greenhouse 返回 429：整轮停下；下一轮没到时间也不问它，别的网站照扫。"""
    monkeypatch.setattr(boards, "AT_ONCE", 1), monkeypatch.setattr(boards, "known", lambda rows: {("greenhouse", "a"): "A", ("greenhouse", "b"): "B", ("ashby", "c"): "C"})
    asked = []

    def get(where):
        asked.append(where)
        if where[0] == "greenhouse":
            raise boards.Limited(3600)
        return []
    boards.scan(b, get)
    assert asked == [("greenhouse", "a")] and boards.last()["held"]["greenhouse"] > time.time() + 3500
    asked.clear(), boards.scan(b, get)
    assert asked == [("ashby", "c")] and "greenhouse" in boards.last()["held"]


@pytest.mark.parametrize("title, other", [
    ("Data Intern - Summer/Fall 2027", False), ("Data Intern (Summer or Fall 2027)", False), ("Spring/Summer 2027 Data Intern", False), ("Data Intern - Summer/Fall", False),
    ("Data Intern - Fall 2027", True), ("Data Intern Summer/Fall 2026", True), ("Summer 2026 / Fall 2026 Intern", True),
    ("2026 Summer/Fall Data Intern", True), ("Data Intern Summer/Fall Semester 2026", True), ("Summer/Fall Data Internship (2026)", True), ("Data Intern Summer/Fall 24", True), ("2028 Summer & Fall Intern", True),
    ("2027 Summer/Fall Data Intern", False), ("Data Intern, Summer–Fall 2027 (2028 graduates)", False),
])
def test_summer_or_fall_is_summer_too(title, other):
    """“Summer/Fall 2027”夏天也招：Henkel 那个因为有个 Fall 没进来。到底哪几个月，读 JD 的时候再核对。"""
    import boards
    assert boards.other_time(title) == other
