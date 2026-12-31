"""断网保护，质检另写的（第 42 批）。重点：可能已经交出去的，绝不自己再投一次。"""
import sys
import time
from datetime import datetime, timedelta

import pytest
from test_board import apply_jobs, b, board, fake, job  # noqa: F401  先导入它：它把资料夹换成临时的

from jobagent import pipeline
from jobagent.apply import runner

GOTO = "浏览器操作出错：Page.goto: net::ERR_NAME_NOT_RESOLVED at https://x.example"


def told(monkeypatch, status, reason, mark=None, **more):
    def run_apply(db, mode, ids=None, **kw):
        row = db.get(ids[0])
        if mark:
            mark(db, row["id"])
        out = runner.Outcome(status, reason, [], [], "u")
        for k, v in more.items():
            setattr(out, k, v)
        runner._record(db, row, out, mode)
        return [(row, out)]
    monkeypatch.setattr(runner, "run_apply", run_apply)


@pytest.fixture
def down(monkeypatch):
    monkeypatch.setattr(apply_jobs, "online", lambda: False)
    monkeypatch.setattr(apply_jobs, "wait_online", lambda *a, **k: False)


@pytest.mark.parametrize("status, reason", [("failed", GOTO), ("failed", "页面上没有找到申请表"), ("blocked", "页面上没有找到申请表"), ("retry", "网页自己卡死了，已断开")])
def test_next_was_pressed_and_no_page_came(b, monkeypatch, down, status, reason):  # noqa: F811
    """American Farm Bureau最后一个按钮就叫“下一页”，点完申请就交了，没有“点过提交”的记录。这时断网，不能放回去再投。"""
    jid = job(b, "acme")
    told(monkeypatch, status, reason, turned="x")
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] in (board.NEW, board.FAILED)


def test_the_mark_counts_whatever_the_clock_says(b, monkeypatch, down):  # noqa: F811
    """点提交的记录比开始投还早：时钟被拨回去过（夏令时结束那一小时，或者断网好了重新对时）。"""
    jid = job(b, "acme")

    def mark(db, i):
        db.add_attempt(i, "submit", runner.SUBMITTING, "", [], [], "")
        db.conn.execute("UPDATE attempts SET at = ?", (f"{datetime.now() - timedelta(minutes=55):%Y-%m-%dT%H:%M:%S}",))
    told(monkeypatch, "failed", GOTO, mark)
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] == board.NEW


def test_an_old_mark_is_not_this_one(b, monkeypatch, down):  # noqa: F811
    """早先那次没确认、本人看过说“没投成，再投一次”的：这次没点过提交，照样放回。"""
    jid = job(b, "acme")
    adb = apply_jobs.DB(apply_jobs.config.DB_PATH)
    adb.add_attempt(jid, "submit", "unconfirmed", "点了提交但没看到确认", [], [], "")
    adb.conn.execute("UPDATE attempts SET at = '2026-12-01T10:00:00'")
    adb.close()
    told(monkeypatch, "failed", GOTO)
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] == board.QUEUED
    with apply_jobs.closing(apply_jobs.DB(apply_jobs.config.DB_PATH)) as adb:
        apply_jobs.catch_up(b, adb)
    assert b.get(jid)["status"] == board.QUEUED


def test_the_next_program_leaves_it_in_the_queue(b, monkeypatch, down):  # noqa: F811
    """放回去以后，说明会被“等你核对简历”“这个系统要休息到几点”盖掉；下一路一开始补结果，不能又把它记成没投成。"""
    jid = job(b, "acme")
    told(monkeypatch, "failed", GOTO)
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] == board.QUEUED
    monkeypatch.setattr(runner, "left_alone", lambda row: "greenhouse 要休息到 19:00，之后再试；这个岗位没有打开，状态不变")
    apply_jobs.run("submit", 99)
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] == board.QUEUED


def test_what_was_sent_past_the_board_is_still_caught_up(b):  # noqa: F811
    """排着的时候直接用 EasonPilot 投出去了：照旧补成投递成功。"""
    jid = job(b, "acme")
    b.conn.execute("UPDATE jobs SET status_at = '2026-12-01T10:00:00' WHERE id = ?", (jid,))
    with apply_jobs.closing(apply_jobs.DB(apply_jobs.config.DB_PATH)) as adb:
        adb.add_attempt(jid, "submit", "submitted", "提交成功", [], [], "")
        apply_jobs.catch_up(b, adb)
    assert b.get(jid)["status"] == board.DONE


def test_waiting_for_a_turn_does_not_ask_every_two_seconds(b, monkeypatch):  # noqa: F811
    """网站要隔一分钟才轮到下一份：等的这一分钟里不用每两秒去问一次网。"""
    job(b, "acme")
    asked, turns, clock = [], [], [1000.0]
    monkeypatch.setattr(apply_jobs, "online", lambda: asked.append(1) or True)
    monkeypatch.setattr(apply_jobs, "next_job", lambda *a, **k: (None, len(turns) < 30))
    monkeypatch.setattr(apply_jobs.time, "sleep", lambda s: (turns.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(apply_jobs.time, "monotonic", lambda: clock[0])
    apply_jobs.run("submit", 99)
    assert len(turns) == 30 and len(asked) <= 4


def test_nothing_is_taken_while_the_net_stays_down(b, monkeypatch):  # noqa: F811
    """半小时还没好：这一路收工，不拿一个岗位去试（每 20 秒会再叫一次）。"""
    jid, clock = job(b, "acme"), [1000.0]
    monkeypatch.setattr(apply_jobs, "online", lambda: False)
    monkeypatch.setattr(apply_jobs.time, "time", lambda: clock[0])
    monkeypatch.setattr(apply_jobs.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(runner, "run_apply", lambda *a, **k: pytest.fail("断着网还去投"))
    assert apply_jobs.run("submit", 99) == 0
    assert b.get(jid)["status"] == board.QUEUED and clock[0] >= 1000 + 1800


def test_a_job_that_could_not_be_looked_up_is_put_back_too(b, monkeypatch, down):  # noqa: F811
    """EasonPilot 还不认识的岗位，开投前要先上网读一遍它的页面：断网时读不到，不是岗位的毛病。"""
    jid = "ff00ff00ff00"
    b.add({"id": jid, "category": "数据", "company": "newco", "title": "Data Intern", "url": "https://job-boards.greenhouse.io/newco/jobs/1234567", "ats": "greenhouse", "stage": "eligible"})
    assert b.move(jid, board.QUEUED, "test")

    def add(*a, **k):
        raise SystemExit("读不到这个链接")
    monkeypatch.setattr(pipeline, "add", add)
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] == board.QUEUED
    monkeypatch.setattr(apply_jobs, "online", lambda: True)  # 网是好的：照旧记成没投成
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] == board.FAILED


def test_an_error_after_the_form_was_opened_is_left_to_the_record(b, monkeypatch, down):  # noqa: F811
    """填到一半程序自己出错，不知道停在哪一步：照原来的规矩，按 EasonPilot 的记录来，不放回去。"""
    jid = job(b, "acme")

    def boom(db, mode, ids=None, **kw):
        db.add_attempt(ids[0], "submit", runner.SUBMITTING, "", [], [], "")
        raise OSError("ERR_INTERNET_DISCONNECTED")
    monkeypatch.setattr(runner, "run_apply", boom)
    apply_jobs.run("submit", 99)
    assert b.get(jid)["status"] == board.UNSURE


@pytest.mark.parametrize("why, rests", [(apply_jobs.OFFLINE + "，没有提交，网好了再投：x", False), ("Workday 要休息到 19:00，之后再试", True)])
def test_the_workday_lane_does_not_rest_for_an_outage(b, monkeypatch, tmp_path, why, rests):  # noqa: F811
    """断网放回“待投”的那份，被当成“网站要歇”：排着的 Workday 全退回，歇半小时。"""
    import manager
    import rounds
    jid, other = job(b, "acme", ats="workday"), job(b, "beta", ats="workday")
    saved, sent = {}, []
    monkeypatch.setattr(rounds, "HERE", tmp_path)
    monkeypatch.setattr(rounds, "MARK", tmp_path / "none")
    monkeypatch.setattr(rounds, "cleared", lambda: None)
    monkeypatch.setattr(rounds, "say", lambda *a: None)
    monkeypatch.setattr(rounds, "save", lambda **k: saved.update(k))
    monkeypatch.setattr(manager, "load_plan", lambda: {"每天投几个": 700})
    monkeypatch.setattr(manager, "auto_block", lambda b, plan: "")
    monkeypatch.setattr(manager, "let_in", lambda r, plan: True)
    monkeypatch.setattr(manager, "pick", lambda *a, **k: [])

    class Done:
        def wait(self):
            with apply_jobs.closing(board.Board()) as x:
                x.move(sent[-1], board.APPLYING, apply_jobs.WHO)
                x.move(sent[-1], board.QUEUED if sent[-1] == jid else board.DONE, apply_jobs.WHO, why if sent[-1] == jid else "")
    monkeypatch.setattr(rounds, "program", lambda name, *a, **k: sent.append(a[-1]) or Done())
    rounds.workday()
    assert (sent == [jid]) is rests and bool(saved.get("workday_after")) is rests
    assert b.get(other)["status"] == (board.NEW if rests else board.DONE)
    assert b.get(jid)["status"] == (board.NEW if rests else board.QUEUED)


def test_the_probe_sends_nothing_of_his(monkeypatch):
    """只问一声通不通：不带钥匙，不带任何内容。"""
    import requests
    seen = []
    monkeypatch.undo()
    monkeypatch.setattr(requests.Session, "send", lambda self, r, **k: seen.append((r, k)) or requests.Response())
    assert apply_jobs.online()
    r, k = seen[0]
    assert r.method == "HEAD" and r.body is None and not {"authorization", "x-api-key"} & {h.lower() for h in r.headers} and k["verify"] is not False


assert sys and time
