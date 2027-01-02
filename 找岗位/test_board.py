"""用假的投递程序测总表和投递 agent：不联网，不碰真实数据。

    cd ~/job-agent && EasonPilot/.venv/bin/python -m pytest -q 找岗位/test_board.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
AUTOAPPLY = HERE.parent / "EasonPilot"
HOME = Path(tempfile.mkdtemp())  # EasonPilot 的数据也放到临时文件夹
(HOME / "config").mkdir()
for n in ("settings", "profile", "answers"):
    shutil.copy(AUTOAPPLY / f"config/{n}.example.yaml", HOME / f"config/{n}.yaml")
os.environ["JOBAGENT_HOME"] = str(HOME)
sys.path[:0] = [str(HERE), str(AUTOAPPLY / "src")]

import apply_jobs  # noqa: E402
import board  # noqa: E402
from jobagent import config  # noqa: E402
from jobagent.apply import runner  # noqa: E402
from jobagent.db import DB  # noqa: E402
from jobagent.models import Posting  # noqa: E402
from jobagent.rules import job_id  # noqa: E402

assert config.ROOT == HOME
apply_jobs.LOCKS = HOME


STARTED: list = []  # 后台启动过的找岗位 agent


@pytest.fixture
def b(tmp_path, monkeypatch):
    monkeypatch.setattr(board, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "auto.db")
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    monkeypatch.setattr(runner, "write_review", lambda *a: "review")
    monkeypatch.setattr(apply_jobs.report, "write_manual_list", lambda db: None)
    monkeypatch.setattr(board, "LOG", tmp_path / "find.log")
    monkeypatch.setattr(board.subprocess, "Popen", lambda *a, **k: STARTED.append(a[0]))
    STARTED.clear()
    x = board.Board()
    yield x
    x.close()


def job(b, name, status=board.QUEUED, ats="greenhouse"):
    url = f"https://job-boards.greenhouse.io/{name}/jobs/{abs(hash(name)) % 10**9 + 10**9}"
    jid = job_id(url)
    b.add({"id": jid, "category": "数据", "company": name, "title": "Data Intern", "url": url, "ats": ats, "stage": "eligible"})
    adb = DB(config.DB_PATH)
    adb.upsert(Posting("Manual", name, "Data Intern", url))
    adb.close()
    if status != board.NEW:
        assert b.move(jid, status, "test")
    return jid


def fake(monkeypatch, outcomes, calls=None):
    """outcomes：公司名 → 结果，或 'crash-before' / 'crash-after'（点提交之前 / 之后崩溃）。"""
    def run_apply(db, mode, target=None, ids=None, **kw):
        row = db.get(ids[0])
        if calls is not None:
            calls.append((row["company"], mode))
        what = outcomes[row["company"]]
        if what == "crash-after":
            runner._mark_submitting(db.path, row, [], [], "u")
        if what.startswith("crash"):
            raise RuntimeError("boom")
        out = runner.Outcome(what, f"r-{what}", [], [], "u")
        runner._record(db, row, out, mode)
        return [(row, out)]
    monkeypatch.setattr(runner, "run_apply", run_apply)


def test_every_result_is_written_back(b, monkeypatch):
    want = {"submitted": board.DONE, "failed": board.NEW, "skip": board.FAILED, "blocked": board.NEW,  # 没填完的放回去等改好
            "unconfirmed": board.UNSURE, "crash-before": board.FAILED, "crash-after": board.UNSURE}
    ids = {k: job(b, k.replace("-", "")) for k in want}
    calls = []
    fake(monkeypatch, {k.replace("-", ""): k for k in want}, calls)
    monkeypatch.setattr(apply_jobs, "brake", lambda *a: "")  # 这里只看结果写得对不对；刹车在 test_manager.py 里测
    apply_jobs.run("submit", 99)
    assert {k: b.get(i)["status"] for k, i in ids.items()} == want
    assert b.get(ids["submitted"])["reason"] == "r-submitted"
    apply_jobs.run("submit", 99)  # 再运行一次：没有一个会被重复投
    assert len(calls) == len(want)


def test_the_description_on_file_goes_along(b, monkeypatch):
    """Freeman：工资只写在总表存的正文里，填表的看不到，照默认的填，总核对拦下了。HDR：西雅图的岗位，
    “首选地点”填成了密苏里。投递和试填都要带上。"""
    jid, seen = job(b, "co"), []
    b.conn.execute("UPDATE jobs SET jd = 'Pay Rate: $25 per hour', location = 'Seattle, WA' WHERE id = ?", (jid,)), b.conn.commit()

    def run_apply(db, mode, ids=None, **kw):
        seen.append((mode, kw["descriptions"], kw["places"]))
        out = runner.Outcome("submitted" if mode == "submit" else "dry_run", "", [], [], "u")
        runner._record(db, db.get(ids[0]), out, mode)
        return [(db.get(ids[0]), out)]
    monkeypatch.setattr(runner, "run_apply", run_apply)
    apply_jobs.rehearse([jid])
    apply_jobs.run("submit", 99, checked=True)
    assert seen == [(mode, {jid: "Pay Rate: $25 per hour"}, {jid: "Seattle, WA"}) for mode in ("dry_run", "submit")]


@pytest.mark.parametrize("url, page", [
    ("https://acme.breezy.hr/p/1-intern/apply", "https://acme.breezy.hr/p/1-intern"),
    ("https://acme.csod.com/ux/ats/careersite/4/requisition/3731/application?c=acme", "https://acme.csod.com/ux/ats/careersite/4/home/requisition/3731?c=acme"),
    ("https://acme.csod.com/ux/ats/careersite/4/home/requisition/3731?c=acme", "https://acme.csod.com/ux/ats/careersite/4/home/requisition/3731?c=acme"),
    ("https://jobs.example.com/requisition/3731/application", "https://jobs.example.com/requisition/3731/application")])
def test_where_the_description_is(url, page):
    """Cornerstone 的 /application 只有申请表：MACOM写明只收公民的那句在岗位页上，没读到。"""
    import find_jobs
    assert find_jobs.jd_url({"url": url}) == page


def test_only_approved_jobs_are_submitted(b, monkeypatch):
    new, no, yes = job(b, "newco", board.NEW), job(b, "noco", board.DROPPED), job(b, "yesco")
    calls = []
    fake(monkeypatch, dict.fromkeys(("newco", "noco", "yesco"), "submitted"), calls)
    apply_jobs.run("submit", 99)
    assert calls == [("yesco", "submit")]
    assert [b.get(i)["status"] for i in (new, no, yes)] == [board.NEW, board.DROPPED, board.DONE]
    apply_jobs.run("submit", 99, only=new)  # 点名也不行，没有批准就是没有批准
    assert len(calls) == 1


def test_trial_never_submits_or_changes_status(b, monkeypatch):
    jid, calls = job(b, "co"), []
    fake(monkeypatch, {"co": "dry_run"}, calls)
    apply_jobs.run("dry_run", 99)
    assert calls == [("co", "dry_run")] and b.get(jid)["status"] == board.QUEUED and "没有提交" in b.get(jid)["trial"]


def test_killed_run_is_settled_without_applying_twice(b, monkeypatch):
    before, after, calls = job(b, "before"), job(b, "after"), []
    b.claim(before), b.claim(after)
    adb = DB(config.DB_PATH)
    runner._mark_submitting(adb.path, adb.get(after), [], [], "u")  # 点了提交之后断电
    adb.close()
    fake(monkeypatch, {"before": "submitted", "after": "submitted"}, calls)
    apply_jobs.run("submit", 99, checked=True)
    assert calls == [("before", "submit")]
    assert b.get(before)["status"] == board.DONE and b.get(after)["status"] == board.UNSURE


def test_daily_cap_counts_unconfirmed(b, monkeypatch):
    for n in "abcd":
        job(b, n)
    fake(monkeypatch, {"a": "unconfirmed", "b": "submitted", "c": "submitted", "d": "submitted"})
    apply_jobs.run("submit", 2, checked=True)
    apply_jobs.run("submit", 2, checked=True)
    assert b.counts() == {board.UNSURE: 1, board.DONE: 1, board.QUEUED: 2}


def test_one_job_is_claimed_once(b):
    ids, got = {job(b, f"c{i}") for i in range(20)}, []

    def worker():
        mine = board.Board()
        while r := mine.claim():
            got.append(r["id"])
        mine.close()
    ts = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert sorted(got) == sorted(ids)


def test_finding_a_job_again_keeps_its_status(b):
    jid = job(b, "co", board.DONE)
    r = dict(b.get(jid))
    assert b.add({**r, "title": "New title", "jd": ""}) is False
    assert b.get(jid)["status"] == board.DONE and b.get(jid)["title"] == "New title"


def test_user_moves(b):
    a, m = job(b, "a", board.NEW), job(b, "m", board.NEW, ats="icims")
    assert not b.user_move(a, board.DONE) and not b.user_move(a, board.APPLYING)
    assert b.user_move(a, board.QUEUED) and b.get(a)["status"] == board.QUEUED
    assert b.user_move(m, board.QUEUED) and b.get(m)["status"] == board.MANUAL  # 只能自己投的不进投递队列


def test_web_page_accepts_only_its_own_requests(b):
    jid = job(b, "a", board.NEW)
    srv = board.ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(headers):
        req = urllib.request.Request(base + "/move", json.dumps({"ids": [jid], "to": board.QUEUED}).encode(), headers)
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            return e.code
    try:
        assert post({}) == 403 and post({"X-Token": "wrong"}) == 403
        assert post({"X-Token": board.Handler.token, "Host": "evil.example"}) == 403
        assert b.get(jid)["status"] == board.NEW
        assert post({"X-Token": board.Handler.token}) == 200 and b.get(jid)["status"] == board.QUEUED
        assert json.load(urllib.request.urlopen(base + "/rows"))["rows"][0]["status"] == board.QUEUED
    finally:
        srv.shutdown()


def test_low_ammo_starts_the_finder_once(b, monkeypatch):
    monkeypatch.setattr(board, "low_water", lambda: 3)
    ids = [job(b, f"c{i}", board.NEW) for i in range(3)]
    job(b, "manualco", board.NEW, ats="icims")  # 只能自己投的不算弹药
    assert b.ammo() == 3 and not board.refill_if_low(b) and not STARTED
    b.move(ids[0], board.DROPPED, "test")
    assert board.refill_if_low(b) and STARTED[0][-1] == "refill" and "manager.py" in STARTED[0][-2]
    assert not board.refill_if_low(b) and len(STARTED) == 1  # 一小时内不重复启动


def test_finder_starts_after_submitting(b, monkeypatch):
    monkeypatch.setattr(board, "low_water", lambda: 2)
    job(b, "a"), job(b, "b", board.NEW)
    fake(monkeypatch, {"a": "dry_run"})
    apply_jobs.run("dry_run", 9)
    assert not STARTED
    fake(monkeypatch, {"a": "submitted"})
    apply_jobs.run("submit", 9)
    assert len(STARTED) == 1


def test_refill_stops_at_target_or_when_nothing_is_left(b, monkeypatch):
    import find_jobs
    pool = [{"id": f"p{i}", "category": "数据", "company": f"p{i}", "title": "Data Intern", "url": f"https://x.com/{i}",
             "ats": "icims" if i % 3 == 0 else "greenhouse", "stage": "eligible", "location": "", "jd": f"x{i}", "problem": ""} for i in range(30)]
    monkeypatch.setattr(find_jobs, "pull_if_stale", lambda: "")
    monkeypatch.setattr(find_jobs, "load_jobs", lambda: pool)
    monkeypatch.setattr(find_jobs, "pick", lambda jobs, cfg, on: {"数据": [j for j in jobs if j["id"] not in on]})
    monkeypatch.setattr(find_jobs, "fill", lambda c, per, w, us, on: (c["数据"][:per], 0))
    cfg = {"低于多少个就去找": 5, "补到多少个": 10}
    assert find_jobs.refill(b, cfg, 0) == 0 and b.ammo() == 10
    n = len(b.rows())
    assert find_jobs.refill(b, cfg, 0) == 0 and len(b.rows()) == n  # 够了就什么也不做
    assert find_jobs.refill(b, {"低于多少个就去找": 50, "补到多少个": 60}, 0) == 40 and b.ammo() == 20  # 用完了，差 40 个


def test_the_lists_are_pulled_although_applications_go_out_all_day(tmp_path, monkeypatch):
    """每投一份，那个岗位的“最近看到”就更新一次，补货于是以为榜单是新的，两天没拉。"""
    import find_jobs
    from datetime import datetime, timedelta
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(find_jobs, "AUTOAPPLY", tmp_path)
    ran, ago = [], lambda **k: (datetime.now() - timedelta(**k)).isoformat(timespec="seconds")
    monkeypatch.setattr(find_jobs.subprocess, "run", lambda cmd, **k: ran.append(cmd[1:]) or type("R", (), {"returncode": 0})())
    with closing(DB(tmp_path / "data/jobagent.db")) as db:
        for n, (source, seen) in enumerate((("Manual", ago(minutes=1)), ("Simplify", ago(days=2)))):
            jid = job_id(url := f"https://boards.greenhouse.io/acme/jobs/{n}")
            db.upsert(Posting(source=source, company="Acme", title="Data Intern", url=url))
            db.conn.execute("UPDATE jobs SET last_seen = ?, screened_at = ? WHERE id = ?", (seen, ago(minutes=1), jid))
        db.commit()
        assert find_jobs.pull_if_stale() == "已拉取新列表" and ran == [["fetch"]]  # 刚投过一份（一分钟前），照样拉；只下载
        db.conn.execute("UPDATE jobs SET last_seen = ? WHERE source = 'Simplify'", (ago(minutes=20),)), db.commit()
        assert "不用再拉" in find_jobs.pull_if_stale() and len(ran) == 1
        db.conn.execute("UPDATE jobs SET last_seen = ?, screened_at = ?", (ago(hours=13),) * 2), db.commit()
        assert find_jobs.pull_if_stale() == "已拉取新列表" and ran[-1] == ["run", "--limit", "60"]


def test_refill_takes_workday_only_where_the_program_gets_in(b, monkeypatch):
    """补货不拿 Workday，进得去的 wd12 也一直被压着。"""
    import find_jobs
    import manager
    pool = [{"id": h, "category": "数据", "company": h, "title": "Data Intern", "url": f"https://acme.{h}.myworkdayjobs.com/C/job/x/R1", "ats": "workday",
             "stage": "pending", "location": "", "jd": h, "problem": ""} for h in ("wd12", "wd5", "wd999")]
    plan = {**manager.load_plan(), "库存不算的系统": ["workday"], "Workday进得去的机房": ["wd12"], "Workday也去找的机房": ["wd5"]}
    monkeypatch.setattr(manager, "load_plan", lambda: plan), monkeypatch.setattr(find_jobs, "pull_if_stale", lambda: ""), monkeypatch.setattr(find_jobs, "load_jobs", lambda: pool)
    monkeypatch.setattr(find_jobs, "pick", lambda jobs, cfg, on: {"数据": [j for j in jobs if j["id"] not in on]})
    monkeypatch.setattr(find_jobs, "fill", lambda c, per, w, us, on: (c["数据"][:per], 0))
    find_jobs.refill(b, {"低于多少个就去找": 5, "补到多少个": 10}, 9)
    assert sorted(r["id"] for r in b.rows()) == ["wd12", "wd5"]


def test_unreviewed_resume_waits_and_then_goes(b, monkeypatch):
    wait, go, calls, reviewed = job(b, "waitco"), job(b, "goco"), [], []
    monkeypatch.setattr(runner, "unreviewed_resume", lambda p, row: None if reviewed or row["company"] != "waitco" else "没核对")
    fake(monkeypatch, dict.fromkeys(("waitco", "goco"), "submitted"), calls)
    apply_jobs.run("submit", 9)
    assert calls == [("goco", "submit")] and b.get(wait)["status"] == board.QUEUED and "核对" in b.get(wait)["reason"]
    reviewed.append(True)
    apply_jobs.run("submit", 9)
    assert b.get(wait)["status"] == board.DONE and len(calls) == 2


def test_manual_job_can_be_retried_after_adding_an_answer(b):
    a, c = job(b, "a", board.MANUAL), job(b, "c", board.MANUAL, ats="icims")
    moves = {r["id"]: r["moves"] for r in board.page_rows(b)}
    assert board.QUEUED in moves[a] and board.QUEUED not in moves[c]
    assert b.user_move(a, board.QUEUED) and b.get(a)["status"] == board.QUEUED


def test_every_listed_job_gets_in_whatever_its_category(b, monkeypatch):
    import find_jobs
    base = {"ats": "greenhouse", "stage": "eligible", "location": "NYC", "posted": 1, "fit": None, "note": "", "source": "x"}
    listed = [{**base, "id": f"j{i}", "company": f"c{i}", "title": t, "url": f"https://x.com/{i}", "listed": True}
              for i, t in enumerate(["Data Intern", "Something Odd Intern", "Tax Intern", "Gone Intern", "Twin Intern", "Twin Intern"])]
    other = {**base, "id": "p", "company": "p", "title": "Data Intern", "url": "https://x.com/p", "stage": "pending"}
    monkeypatch.setattr(find_jobs, "load_jobs", lambda: [*listed, other])
    monkeypatch.setattr(find_jobs, "read_job", lambda j: {**j, "jd": "" if "Gone" in j["title"] else j["title"],
                                                          "open": "Gone" not in j["title"], "problem": ""})
    cfg = {"分类": [{"名称": "数据", "岗位名关键词": ["data"]}], "排除": ["tax"]}
    assert find_jobs.sync(b, cfg, 0) == (4, 1)
    got = {r["id"]: (r["category"], r["status"]) for r in b.rows()}
    assert got["j0"] == ("数据", board.NEW) and got["j1"] == got["j2"] == ("其他", board.NEW)
    assert got["j3"][1] == board.CLOSED and sorted(got[i][1] for i in ("j4", "j5")) == sorted([board.NEW, board.DROPPED])
    assert "p" not in got and find_jobs.sync(b, cfg, 0) == (0, 0)  # 没筛过的不算清单里的；再同步一次什么也不变


def test_redirects_are_told_apart():
    from find_jobs import same_page
    sf = "https://jobs.x.com/job/Rock-Hill-Data-Intern-%28Summer-2027%29-Sout/1466037633/"
    assert same_page(sf, "https://jobs.x.com/job/Rock-Hill-Data-Intern-(Summer-2027)-Sout/176232-en_US/")  # 换了编号，还是它
    assert same_page("https://x.com/jobs/39005?a=1", "https://x.com/jobs/39005")
    assert same_page("https://boards.greenhouse.io/x/jobs/4000001", "https://boards.greenhouse.io/x?error=true") is False
    assert same_page("https://careers.x.com/jobs/39005", "https://www.x.com/message/") is None  # 公告页：不能当成已关闭
    assert same_page("https://adp.com/job?jobId=9201314858", "https://online.adp.com/signin/v1/?back=jobId%3D9201314858") is None


def test_same_posting_under_two_company_names(b):
    import find_jobs
    a, c = ({"id": i, "company": n, "location": "Woodruff, SC", "jd": "x  y"} for i, n in (("1", "BMW Group"), ("2", "Rolls-Royce")))
    assert find_jobs.same_posting(a) == find_jobs.same_posting(c) != find_jobs.same_posting({**a, "location": "Boston, MA"})


# ------------------------------------------------------------------ 标签（tag.py）

PASSED = '{"verdict": "符合", "problems": [], "key": "x"}'  # 过了硬性条件关卡（gate.py）的

FIVE = {"DS": {"name": "数据科学", "titles": ["scien"], "for": "ml"}, "IB": {"name": "投行", "titles": ["invest"], "for": "finance"},
        "BA": {"name": "商业分析", "titles": ["analyst"], "for": "analytics", "default": True}}


class FakeLLM:
    asked = 0

    def json_chat(self, system, user, max_tokens=0):
        FakeLLM.asked += 1
        return {"decision": "skip", "reason": "只收本科生", "fit": 50, "resume": "IB", "why": "做估值"}


@pytest.fixture
def five(monkeypatch):
    p = {**config.profile(), "resumes": FIVE}
    profile = lambda: p  # noqa: E731
    profile.cache_clear = lambda: None
    monkeypatch.setattr(config, "profile", profile)
    FakeLLM.asked = 0


def test_tags_say_whether_to_apply_and_with_which_resume(b, five):
    import tag
    ids = {n: job(b, n, board.NEW) for n in ("good", "ask", "unread", "nojd")}
    dropped, done = job(b, "dup", board.DROPPED), job(b, "sent", board.DONE)
    adb = DB(config.DB_PATH)
    pick = json.dumps({"resume_pick": {"key": "DS", "why": "要做模型"}})
    adb.update(ids["good"], stage="eligible", reason="合适", screen_json=pick)
    adb.update(ids["ask"], stage="unsure", reason="没写学期")
    for n in ("unread", "nojd"):  # EasonPilot 没读到 JD 时也标“可投”，不能当成筛过了
        adb.update(ids[n], stage="eligible", reason=tag.JD_UNREAD)
    adb.commit()
    b.conn.execute("UPDATE jobs SET stage = 'pending' WHERE id = ?", (ids["nojd"],))
    b.conn.execute("UPDATE jobs SET jd = 'Undergraduates only' WHERE id IN (?, ?)", (ids["ask"], ids["unread"]))
    b.conn.execute("UPDATE jobs SET hard = ?", (PASSED,))
    tag.tag(b, adb, llm=FakeLLM())
    got = {n: tuple(b.get(i)[k] for k in ("advice", "note", "resume", "resume_why")) for n, i in ids.items()}
    assert got["good"] == ("建议投", "合适", "数据科学", "要做模型")
    assert got["ask"] == ("先确认", "没写学期", "投行", "做估值")  # 岗位名称看不出方向，按 JD 选
    assert got["unread"] == ("不建议投", "只收本科生", "投行", "做估值")
    assert got["nojd"][0] == "没读到 JD"
    assert all(adb.get(i)["resume"] == b.get(i)["resume_key"] for i in ids.values())  # 写的就是会上传的那份
    assert b.get(dropped)["advice"] == b.get(done)["advice"] == ""
    assert {b.get(i)["status"] for i in ids.values()} == {board.NEW}  # 只写标签，不改状态
    asked = FakeLLM.asked
    assert tag.tag(b, adb, llm=FakeLLM()) == 0 and FakeLLM.asked == asked  # 再跑一次什么也不变，也不再问模型
    b.add({**dict(b.get(ids["good"])), "jd": "new"})  # 复查岗位不会冲掉标签
    assert b.get(ids["good"])["resume"] == "数据科学"
    adb.close()


def test_job_judged_on_part_of_its_jd_is_judged_again_once(b, five):
    import tag
    half, full = job(b, "half", board.NEW), job(b, "full", board.NEW)
    jd = "Undergraduates only. " * 60
    b.conn.execute("UPDATE jobs SET jd = ?", (jd,))
    adb = DB(config.DB_PATH)
    for jid, n in ((half, 300), (full, len(jd))):
        adb.update(jid, stage="eligible", reason="合适", screen_json=json.dumps({"jd_chars": n, "resume_pick": {"key": "DS", "why": "x"}}))
    adb.commit()
    b.conn.execute("UPDATE jobs SET hard = ?", (PASSED,))
    tag.tag(b, adb, llm=FakeLLM())
    assert (b.get(half)["advice"], b.get(full)["advice"]) == ("不建议投", "建议投")
    asked = FakeLLM.asked
    assert tag.tag(b, adb, llm=FakeLLM()) == 0 and FakeLLM.asked == asked
    adb.close()


def test_web_job_is_sent_with_the_resume_on_its_tag(b, five, monkeypatch):
    import tag
    url = "https://job-boards.greenhouse.io/webco/jobs/1234567890"
    jid = job_id(url)
    b.add({"id": jid, "category": "x", "company": "webco", "title": "Summer Intern", "url": url, "ats": "greenhouse", "stage": "web", "jd": "Value companies"})
    adb = DB(config.DB_PATH)
    b.conn.execute("UPDATE jobs SET hard = ?", (PASSED,))
    tag.tag(b, adb, llm=FakeLLM())
    assert (b.get(jid)["advice"], b.get(jid)["resume"]) == ("先确认", "投行")
    monkeypatch.setattr(apply_jobs.pipeline, "add", lambda db, u, c, t: db.upsert(Posting("Manual", c, t, u)))
    b.move(jid, board.QUEUED, "本人")
    seen = []
    monkeypatch.setattr(runner, "run_apply", lambda db, mode, ids, **k: seen.append(db.get(ids[0])["resume"]) or [])
    adb.close()
    apply_jobs.run("dry_run", 1)
    assert seen == ["IB"]


def test_old_board_gets_the_tag_columns(tmp_path):
    import sqlite3
    c = sqlite3.connect(tmp_path / "old.db")
    c.executescript(board.SCHEMA.split("    advice TEXT")[0].replace("DEFAULT '',       --", "DEFAULT ''  --") + ");")
    c.close()
    x = board.Board(tmp_path / "old.db")
    assert {"advice", "resume", "resume_key", "resume_why"} <= {r["name"] for r in x.conn.execute("PRAGMA table_info(jobs)")}
    x.close()


def test_jobs_that_exclude_the_visa_itself_need_checking():
    import tag
    f1, citizen = ({"work_authorization": {"us_citizen_or_permanent_resident": v}} for v in (False, True))
    bad = ["X does not provide sponsorship for this role. This includes any work authorization requiring a written submission (e.g., H-1B, OPT, CPT)",
           "authorized to work without requiring immigration sponsorship now or in the future.\nThis includes holders of H-1B, TN, OPT, CPT",
           "will not provide any assistance or sign any documentation, including curricular practical training (CPT)",
           "work authorization that does not require sponsorship (i.e., H1-B visa, F-1 visa (OPT) or any other non-immigrant status)",
           "evaluate foreign nationals under U.S. Government export control requirements"]
    fine = ["We do not offer visa sponsorship for this position.", "H-1B sponsorship available; OPT/CPT candidates welcome.",
            "X does not provide immigration sponsorship; however, eligible F-1 students who obtain CPT may be considered",
            "open to students authorized to work, including through CPT or OPT. We are not able to provide visa sponsorship"]
    assert all(tag.status_limit(t, f1) for t in bad) and not any(tag.status_limit(t, f1) for t in fine)
    assert not any(tag.status_limit(t, citizen) for t in bad)


def test_ammo_ignores_jobs_not_worth_applying_to(b):
    a, c = job(b, "a", board.NEW), job(b, "c", board.NEW)
    b.conn.execute("UPDATE jobs SET advice = '不建议投'")
    assert b.ammo() == 0
    assert b.user_move(a, board.QUEUED) and b.ammo() == 1  # 本人点了要投的照算


def test_resume_by_jd_beats_the_title(b, five, monkeypatch):
    import tag
    config.profile()["resume_by"] = "jd"
    known, nojd = job(b, "known", board.NEW), job(b, "nojd", board.NEW)
    b.conn.execute("UPDATE jobs SET jd = 'Value companies' WHERE id = ?", (known,))
    adb = DB(config.DB_PATH)
    for i in (known, nojd):
        adb.conn.execute("UPDATE jobs SET title = 'Analyst Intern', stage = 'eligible', reason = 'ok' WHERE id = ?", (i,))
    adb.commit()
    web = {"id": "w1", "category": "x", "company": "w", "title": "Analyst Intern", "url": "https://x.com/1", "ats": "other", "stage": "web", "jd": "Value"}
    b.add(web)
    b.conn.execute("UPDATE jobs SET hard = ?", (PASSED,))
    tag.tag(b, adb, llm=FakeLLM())
    assert [b.get(i)["resume_key"] for i in (known, "w1", nojd)] == ["IB", "IB", "BA"]  # 没有 JD 的才看岗位名称
    asked = FakeLLM.asked
    assert asked == 2 and tag.tag(b, adb, llm=FakeLLM()) == 0 and FakeLLM.asked == asked
    adb.close()


def test_waiting_for_the_emailed_code_cannot_apply_twice(b, monkeypatch):
    """窗口停着等本人输验证码时，岗位是 投递中：不能再点要投，也不能被别的进程领走。没输码就记 需手动投，不会自己再投。"""
    jid, seen = job(b, "co"), []

    def run_apply(db, mode, target=None, ids=None, headless=None, **kw):
        other = board.Board()
        seen.append((headless, b.get(jid)["status"], other.user_move(jid, board.QUEUED), other.claim(jid)))
        other.close()
        row = db.get(ids[0])
        out = runner.Outcome("blocked", "网站要本人输入邮箱验证码，10 分钟内没有输入，申请没有提交", [], [], "u")
        runner._record(db, row, out, mode)
        return [(row, out)]
    monkeypatch.setattr(runner, "run_apply", run_apply)
    apply_jobs.run("submit", 99, jid, headed=True)
    apply_jobs.run("submit", 99, jid, headed=True)
    assert seen == [(False, board.APPLYING, False, None)]
    assert b.get(jid)["status"] == board.MANUAL and "本人输入" in b.get(jid)["reason"]


def test_workday_past_the_reading_limit_still_gets_the_public_copy(monkeypatch, tmp_path):
    import find_jobs
    from jobagent import jd
    monkeypatch.setattr(find_jobs, "CACHE", tmp_path)
    j = {"id": "x1", "url": "https://a.wd1.myworkdayjobs.com/S/job/NY/Intern_R1", "ats": "workday", "company": "A", "title": "Intern", "location": ""}
    monkeypatch.setattr(find_jobs, "public_copy", lambda j: jd.JobDetail(text="full text", via="freehire", location="New York"))
    got = find_jobs.read_copy_only(j)
    assert (got["jd"], got["open"], got["location"], got["problem"]) == ("full text", True, "New York", find_jobs.FROM_COPY)
    monkeypatch.setattr(find_jobs, "public_copy", lambda j: None)
    monkeypatch.setattr(find_jobs, "taken_down", lambda j: ("", None))
    got = find_jobs.read_copy_only(j)
    assert (got["jd"], got["open"], got["problem"]) == ("", None, find_jobs.NO_COPY)
    monkeypatch.setattr(find_jobs, "taken_down", lambda j: ("2026-12-18", jd.JobDetail(text="old text", via="freehire")))  # 转载记着官网哪天撤下的：不一定准，JD 拿来，不当成已关闭
    got = find_jobs.read_copy_only(j)
    assert got["open"] is None and got["jd"] == "old text" and "2026-12-18" in got["problem"]
    monkeypatch.setattr(find_jobs, "workday_direct", lambda: False)  # 不准直接读官网：平时读也只看转载，不再撞一次
    monkeypatch.setattr(jd, "fetch_detail", lambda *a: pytest.fail("不该去 Workday 官网"))
    assert find_jobs.read_job({**j, "id": "x2"})["jd"] == "old text"


def test_a_filled_position_is_closed_wherever_the_page_says_so(monkeypatch, tmp_path):
    """SuccessFactors：前面两千字是菜单，后面才写“Sorry, this position has been filled”。"""
    import find_jobs
    from jobagent import jd
    monkeypatch.setattr(find_jobs, "CACHE", tmp_path), monkeypatch.setattr(find_jobs, "landed", lambda url: True)
    menu = "Career Opportunities Finance Supply Chain Locations Language " * 35
    j = {"id": "s1", "url": "https://careers.acme.com/job/Houston-Intern-TX-77056/1428780300/", "ats": "successfactors", "company": "Acme", "title": "Intern", "location": ""}
    for n, (text, is_open) in enumerate({menu + "Sorry, this position has been filled": False, menu + "This job posting is no longer available. View All Jobs": False,
                                         menu + "You will help keep positions filled and report jobs that are no longer available to clients. Requirements: SQL. Responsibilities: reports.": True}.items()):
        monkeypatch.setattr(jd, "fetch_detail", lambda *a, text=text: jd.JobDetail(text=text, via="page", location=""))
        got = find_jobs.read_job({**j, "id": f"s{n}"})
        assert got["open"] is is_open and bool(got["jd"]) is is_open, text[-60:]


def test_missing_descriptions_are_filled_from_copies_first(b, monkeypatch, tmp_path):
    """没核对的 251 个里 197 个缺 JD。先找转载；上次拒绝过程序的官网不再去；别的官网一个网站一次只开一页。"""
    import find_jobs
    from jobagent import jd
    ids = {n: job(b, n, board.NEW, ats) for n, ats in (("copy", "workday"), ("twin", "icims"), ("gone", "workday"), ("refused", "other"), ("site", "other"), ("site2", "other"), ("sent", "other"))}
    b.conn.execute("UPDATE jobs SET problem = '网站拒绝程序读取（403），请自己点开看' WHERE id = ?", (ids["refused"],))
    b.move(ids["sent"], board.DROPPED, "test")
    monkeypatch.setattr(find_jobs, "CACHE", tmp_path), monkeypatch.setattr(find_jobs, "GAP", 0)
    text = "Same posting, full text. " * 30
    monkeypatch.setattr(find_jobs, "public_copy", lambda j: jd.JobDetail(text=text, via="freehire", location="Boston, MA") if j["company"] in ("copy", "twin") else None)
    monkeypatch.setattr(find_jobs, "taken_down", lambda j: ("2026-12-18", jd.JobDetail(text=text[:-1] + "!", via="freehire")) if j["company"] == "gone" else ("", None))
    visited = []
    def read_job(j):  # noqa: E306
        visited.append(j["company"])
        return {**j, "jd": "", "open": None, "problem": "网站拒绝程序读取（403），请自己点开看"}
    monkeypatch.setattr(find_jobs, "read_job", read_job)
    got = find_jobs.read_missing(b)
    assert dict(got) == {"补上了": 2, "重复": 1, "还是没有": 3}
    assert b.get(ids["copy"])["jd"] == text and b.get(ids["copy"])["problem"] == find_jobs.FROM_COPY
    assert b.get(ids["twin"])["status"] == board.DROPPED and b.get(ids["gone"])["status"] == board.NEW and "可能已经关了" in b.get(ids["gone"])["problem"]
    assert "403" in b.get(ids["refused"])["problem"] and visited == ["site"]  # site 拒绝了，同一个网站的 site2 就不去了


def test_descriptions_and_verdicts_can_be_taken_from_another_copy(b, tmp_path):
    import find_jobs
    ids = {n: job(b, n, board.NEW) for n in ("empty", "own", "dropped")}
    b.conn.execute("UPDATE jobs SET jd = ? WHERE id = ?", ("My own text. " * 40, ids["own"]))
    b.move(ids["dropped"], board.DROPPED, "test")
    path = tmp_path / "other.db"
    other = board.Board(path)
    for r in map(dict, b.rows()):
        other.add({**r, "jd": "Their text. " * 40})
    other.conn.execute("UPDATE jobs SET hard = '{\"verdict\": \"符合\", \"problems\": [], \"key\": \"k\"}'")
    other.close()
    assert dict(find_jobs.take_from(b, path)) == {"JD": 1, "结论": 1} and not find_jobs.take_from(b, path)
    assert b.get(ids["empty"])["hard"] and not b.get(ids["own"])["hard"]  # JD 不一样的，结论不能照搬
    assert not b.get(ids["dropped"])["jd"]


def test_every_workday_job_is_looked_up_again_when_only_copies_are_read(b, monkeypatch):
    """原来一轮只复查 10 个 Workday：那是读官网的次数限制，转载不占次数。"""
    import find_jobs
    for n in range(5):
        job(b, f"w{n}", board.NEW, "workday")
    b.conn.execute("UPDATE jobs SET checked_at = '2026-01-01'")
    monkeypatch.setattr(find_jobs, "read_job", lambda j: {**j, "open": None, "problem": "x"}), monkeypatch.setattr(find_jobs, "read_in_browser", lambda jobs: None)
    monkeypatch.setattr(find_jobs, "workday_direct", lambda: True)
    assert find_jobs.recheck(b, 2)[0] == 2
    monkeypatch.setattr(find_jobs, "workday_direct", lambda: False)
    assert find_jobs.recheck(b, 2)[0] == 3


def test_filling_descriptions_can_run_without_the_model(b, monkeypatch, capsys):
    """--jd --limit 0：额度不够的时候只补 JD、照规则定，不问模型，也不写要读 JD 的标签。"""
    import find_jobs
    import gate
    import tag
    jid = job(b, "a", board.NEW)
    monkeypatch.setattr(find_jobs, "read_missing", lambda b: b.conn.execute("UPDATE jobs SET jd = ?", ("Full text. " * 60,)) and {"补上了": 1})
    monkeypatch.setattr(gate, "model", lambda: pytest.fail("不该问模型")), monkeypatch.setattr(tag, "tag_all", lambda b: pytest.fail("不该问模型"))
    find_jobs.finish(b, limit=0)
    assert "有 JD、还等着核对的 1 个" in capsys.readouterr().out and not b.get(jid)["hard"]
    # --limit 1：核对过的那个连建议一起写好。原来标着“没读到 JD”的也要重写，不然符合了也不会被挑去投
    b.conn.execute("UPDATE jobs SET advice = ? WHERE id = ?", (tag.UNREAD, jid))
    monkeypatch.setattr(gate, "model", lambda: type("M", (), {"json_chat": lambda self, system, user: {"complete": True, "who_may_apply": "", "problems": []}})())
    monkeypatch.setattr(tag.pipeline, "match_resumes", lambda *a, **k: 0)
    find_jobs.finish(b, limit=1)
    assert gate.verdict(b.get(jid)) == gate.PASS and b.get(jid)["advice"] == tag.GO


def test_an_old_failure_does_not_come_back_after_a_fix(b):  # noqa: F811
    """改好以后放回 新找到 的，不能被更早那次没投成的记录打回去；投出去过的照样补上。"""
    failed, sent = job(b, "failed", board.NEW), job(b, "sent", board.NEW)
    with closing(DB(config.DB_PATH)) as adb:
        for j, status in ((failed, "failed"), (sent, "submitted")):
            adb.conn.execute("INSERT INTO attempts (job_id, at, mode, status, reason, answers, screenshots, final_url) VALUES (?, '2020-01-01T00:00:00', 'submit', ?, 'x', '[]', '[]', '')", (j, status))
        adb.conn.commit()
        apply_jobs.catch_up(b, adb)
    assert b.get(failed)["status"] == board.NEW and b.get(sent)["status"] == board.DONE


@pytest.mark.parametrize("status, reason, trial, want", [
    ("blocked", "有必填题答不了：Why?", "", board.NEW), ("failed", "必填项填写失败：School", "", board.NEW), ("blocked", "总核对 agent 发现问题，没有提交：公司名写错了", "", board.NEW),
    ("blocked", "人机验证 2 分钟内没有完成，申请没有提交，请手动投", "", board.MANUAL), ("failed", "提交后页面报错：Phone", "", board.FAILED),
    ("blocked", "有必填题答不了：Why?", "12-23 20:00 试填完成，没有提交", board.MANUAL)])
def test_filled_and_sent_in_one_go(b, monkeypatch, status, reason, trial, want):
    """没填完的放回去等改好，不算只能自己投，也不算连着出错。"""
    import manager
    jid = job(b, "co")
    b.conn.execute("UPDATE jobs SET trial = ? WHERE id = ?", (trial, jid))

    def run_apply(db, mode, target=None, ids=None, **kw):
        assert mode == "submit"
        row, out = db.get(ids[0]), runner.Outcome(status, reason, [], [], "u")
        runner._record(db, row, out, mode)
        return [(row, out)]
    monkeypatch.setattr(runner, "run_apply", run_apply)
    apply_jobs.run("submit", 9)
    apply_jobs.run("submit", 9)  # 再运行一次，补记录的那步不会把它改掉
    r = b.get(jid)
    assert r["status"] == want and b.submitted_today() == 0
    if want == board.NEW:
        assert "试填没完成" in r["trial"] and reason in r["trial"] and manager.bad_streak(b) == 0


def test_a_lane_stops_between_jobs_when_the_program_changed(b, monkeypatch):
    """毛病 08:20 修好了，08:04 开的三路还在用旧程序。投完手上这份就停，rounds.py 会用新的再开。"""
    ids = [job(b, c) for c in ("oneco", "twoco")]
    calls = []
    fake(monkeypatch, dict.fromkeys(("oneco", "twoco"), "submitted"), calls)
    monkeypatch.setattr(apply_jobs, "newest_code", lambda: apply_jobs.STARTED + 1)
    apply_jobs.run("submit", 99)
    assert len(calls) == 1 and [b.get(i)["status"] for i in ids].count(board.QUEUED) == 1
    apply_jobs.run("submit", 99)
    assert len(calls) == 2


def test_a_test_site_becomes_the_real_one(b):
    """公司的甲骨文测试网站：放进总表和以后再刷新，都是正式网站的地址。"""
    at = "https://ejko{}.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/job/14781"
    assert job_id(at.format("-dev5")) == job_id(at.format(""))
    for _ in range(2):
        b.add({"id": "ora1", "company": "Acme", "title": "Intern", "url": at.format("-dev5")})
        assert b.get("ora1")["url"] == at.format("")


def test_a_login_page_never_replaces_a_jd_that_was_read(b):
    """复查时 SuccessFactors 给的是登录页：盖掉正文以后认不出是投过的岗位，旧结论“符合”还在，几秒内就又去投了。"""
    jd = "You will prepare monthly reports for the finance team. Requirements: a master degree, strong skills in Excel and some experience with SQL databases. " * 4
    login = "We use cookies to offer you the best possible website experience. Modify Cookie Preferences. Employee Login. Email Address. Password. Forgot your password? Create an account. " * 4
    jid = job(b, "munich", board.NEW)
    b.conn.execute("UPDATE jobs SET jd = ?, hard = ? WHERE id = ?", (jd, PASSED, jid))
    b.add({**dict(b.get(jid)), "jd": login})
    assert b.get(jid)["jd"] == jd and b.get(jid)["hard"] == PASSED
    b.add({**dict(b.get(jid)), "jd": jd + " Apply by March 1."})  # 改了一句：换上新的，结论留着，tag.py 会再看
    assert b.get(jid)["jd"].endswith("March 1.") and b.get(jid)["hard"] == PASSED
    b.add({**dict(b.get(jid)), "jd": "We need undergraduates only. Requirements: bachelor degree, experience, skills, qualifications and responsibility for the whole shop floor. " * 4})
    assert "undergraduates" in b.get(jid)["jd"] and not b.get(jid)["hard"]  # 整篇换了：核对完新的才会被挑去投


def test_a_copy_without_the_requirements_never_replaces_the_full_jd(b):
    """官网一时没读到，改读转载，转载少了“要求”那一段：在等本人定的岗位判成“符合”，自己投出去了。"""
    duties = "As an intern you will help plan picnics, scavenger hunts and team building programs for corporate clients across the Midwest. Responsibilities: work with planners. " * 3
    full = duties + "Requirements: daily access to a car. Strong communication skills. Duration of internship: Mid-May through Mid-September, 45 hours per week with nights and weekends."
    asks = json.dumps({"verdict": "拿不准", "problems": [{"kind": "time", "sure": False, "quote": "Mid-May through Mid-September", "why": "九月才结束"}], "key": "k"}, ensure_ascii=False)
    jid = job(b, "windycity", board.NEW)
    b.conn.execute("UPDATE jobs SET jd = ?, hard = ? WHERE id = ?", (full, asks, jid))
    b.add({**dict(b.get(jid)), "jd": duties})
    assert b.get(jid)["jd"] == full and b.get(jid)["hard"] == asks
    b.add({**dict(b.get(jid)), "jd": full.replace("Mid-September", "Mid-August")})  # 公司改了日期：换上新的
    assert "Mid-August" in b.get(jid)["jd"]
    b.conn.execute("UPDATE jobs SET jd = ?, hard = ? WHERE id = ?", (duties, PASSED, jid))
    b.add({**dict(b.get(jid)), "jd": full})  # 反过来，多读到了要求：换上，重新核对
    assert b.get(jid)["jd"] == full


@pytest.mark.parametrize("page", [
    "Language English (US) View Profile " * 60 + "You can't view this job because it's not available at this time. Imprint",
    "Sign in Create Profile Back to Search This job is not available.",
    "Jobs " * 500 + "Summer 2027 - Accounting Intern Date: Dec 18, 2026 Thank you for your interest. This job is currently unposted. Careers Home",
    "Careers Sign In We Couldn’t Find This Job Return to Job Listings",
    "Current Openings\nThanks for checking out our job openings. See something that interests you?",
    "Sign in Ooops... We're sorry. We couldn't find the page you're looking for."])
def test_more_ways_to_say_a_job_is_gone(page):
    import find_jobs
    assert find_jobs.closed(page)


def test_a_jd_that_speaks_of_openings_is_still_open():
    import find_jobs
    assert not find_jobs.closed("Summer Intern. This job is available in Austin. You will keep our list of current openings up to date. " * 5)
