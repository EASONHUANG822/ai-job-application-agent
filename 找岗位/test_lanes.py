"""试填和投递同时跑：不联网，不打开网页，用临时的总表。要紧的地方，另一边是真的另一个程序。"""
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import types
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest
from test_board import apply_jobs, b, board, fake, job  # noqa: F401  先导入它：它把资料夹换成临时的
from test_manager import PLAN, manager, put

import together
from jobagent import config, shared
from jobagent.apply import runner

HERE = Path(__file__).resolve().parent
Popen = subprocess.Popen  # 总表的测试把它换成了假的


@pytest.fixture(autouse=True)
def own_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(apply_jobs, "HERE", tmp_path)
    monkeypatch.setattr(apply_jobs, "LOCKS", tmp_path)
    monkeypatch.setattr(manager, "HERE", tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(apply_jobs, "accounts_ok", lambda: False)


def held(folder, name):
    f = (folder / f"{name}.lock").open("a")
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return f


def two_programs(tmp_path, ids, sent_too=lambda jid: "submitted", args=(("", 99), ("", 99))):
    """两个真的投递程序同时跑同一张总表，只有打开网页那一步是假的。返回 [(开始, 结束, 进程, 岗位)]。args：每个程序的 --only-ats 和上限。"""
    code = f"""
import os, sys, time
sys.path[:0] = [{str(HERE)!r}, {str(HERE.parent / "EasonPilot/src")!r}]
from pathlib import Path
from jobagent import config, site_pace
import apply_jobs, board
from jobagent.apply import runner
T = Path({str(tmp_path)!r})
config.DATA_DIR, config.DB_PATH, config.APPLICATIONS_CSV, board.DB_PATH, apply_jobs.HERE = T / "data", T / "auto.db", T / "applications.csv", T / "t.db", T
apply_jobs.LOCKS = T
site_pace._folder, site_pace.LIMITS = (lambda: T / "site_visits"), {{"": site_pace.Limit(9, 0, 60)}}
apply_jobs.accounts_ok, board.refill_if_low, board.Board.export = (lambda: False), (lambda b: False), (lambda self: None)
apply_jobs.online = lambda: True
apply_jobs.report.write_manual_list, runner.write_review = (lambda db: None), (lambda *a: "x")
def run_apply(db, mode, ids=None, **kw):
    with (T / "sent").open("a") as f:
        f.write(f"{{time.time()}} {{os.getpid()}} {{ids[0]}}\\n")
    time.sleep(0.1)
    with (T / "sent").open("a") as f:
        f.write(f"{{time.time()}} {{os.getpid()}} end\\n")
    return [(db.get(ids[0]), runner.Outcome({json.dumps({i: sent_too(i) for i in ids})}[ids[0]], ""))]
runner.run_apply = run_apply
print("ready", flush=True); only, limit = sys.stdin.readline().rstrip("\\n").split("|")
sys.argv = ["apply_jobs.py", "--submit", "--max", limit, *(["--only-ats", only] if only else [])]
apply_jobs.main()
"""
    (tmp_path / "site_visits").mkdir()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    ps = [Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) for _ in range(2)]
    assert [p.stdout.readline() for p in ps] == ["ready\n"] * 2
    [(p.stdin.write(f"{only}|{limit}\n"), p.stdin.flush()) for p, (only, limit) in zip(ps, args)]
    for p in ps:
        assert p.wait(60) in (0, apply_jobs.BRAKED), p.stderr.read()
    out, open_ = [], {}
    for at, pid, what in (line.split() for line in (tmp_path / "sent").read_text().splitlines()):
        if what == "end":
            out.append((open_[pid][1], float(at), pid, open_[pid][0]))
        else:
            open_[pid] = (what, float(at))
    return out


def test_two_programs_never_take_the_same_job(b, tmp_path):  # noqa: F811
    """每个岗位只投一次；同一家公司不同时投；后开的那个不把先开的“投递中”当成中断。"""
    ids = [job(b, f"co{i}") for i in range(12)]
    b.conn.execute("UPDATE jobs SET company = 'Twin' WHERE id IN (?, ?)", ids[:2])
    b.conn.execute("UPDATE jobs SET title = 'Risk Intern' WHERE id = ?", (ids[1],))  # 同公司又同标题的是同一个岗位，只投一条（test_twins.py）
    with closing(apply_jobs.DB(config.DB_PATH)) as adb:
        adb.conn.execute("UPDATE jobs SET company = 'Twin' WHERE id IN (?, ?)", ids[:2]), adb.commit()
    sent = two_programs(tmp_path, ids)
    assert Counter(jid for *_, jid in sent) == Counter(ids) and len({pid for _, _, pid, _ in sent}) == 2
    assert {b.get(i)["status"] for i in ids} == {board.DONE}
    assert not b.conn.execute("SELECT 1 FROM log WHERE old = ? AND new = ?", (board.APPLYING, board.QUEUED)).fetchone()
    one, two = sorted(s[:2] for s in sent if s[3] in ids[:2])
    assert one[1] <= two[0]
    assert any(x[0] < y[0] < x[1] for x in sent for y in sent)  # 真的同时在投


def test_two_programs_share_the_daily_cap(b, tmp_path):  # noqa: F811
    ids = [job(b, f"co{i}") for i in range(9)]
    assert len(two_programs(tmp_path, ids, args=(("", 5), ("", 5)))) == 5 and b.submitted_today() == 5 and b.counts()[board.QUEUED] == 4


@pytest.mark.parametrize("status, trial, most", [("unconfirmed", "", manager.BRAKE), ("failed", "12-23 试填完成，没有提交", manager.BRAKE), ("failed", "", apply_jobs.UNFINISHED)])
def test_two_programs_share_the_brake(b, tmp_path, status, trial, most):  # noqa: F811
    """一边没确认，或者两边加起来连着几份没投成、没填完：都不再领新的，只把手上的那份投完。"""
    ids = [job(b, f"co{i}") for i in range(14)]
    b.conn.execute("UPDATE jobs SET trial = ?", (trial,))
    assert most <= len(two_programs(tmp_path, ids, lambda jid: status)) <= most + 1 and b.counts()[board.QUEUED] >= 13 - most and not b.counts()[board.APPLYING]


def test_two_programs_divide_the_recruiting_systems(b, tmp_path):  # noqa: F811
    green, other = [job(b, f"g{i}") for i in range(4)], [job(b, f"a{i}", ats="ashby") for i in range(3)] + [job(b, "o", ats="oracle")]
    left = job(b, "wd", ats="workday")
    sent = two_programs(tmp_path, [*green, *other], args=(("greenhouse", 99), ("ashby, oracle", 99)))
    by = {}
    for _, _, pid, jid in sent:
        by.setdefault(pid, set()).add(jid)
    assert sorted(by.values(), key=lambda x: green[0] not in x) == [set(green), set(other)] and b.get(left)["status"] == board.QUEUED


def test_starting_a_second_one_leaves_the_first_alone(b):  # noqa: F811
    live, dead = job(b, "live"), job(b, "dead")
    b.claim(live), b.claim(dead)
    mine = shared.hold("job-" + live)
    with closing(apply_jobs.DB(config.DB_PATH)) as adb:
        adb.add_attempt(live, "submit", runner.SUBMITTING, "", [], [], ""), adb.commit()  # 刚点了提交
        apply_jobs.catch_up(b, adb)
        assert b.get(live)["status"] == board.APPLYING and b.get(dead)["status"] == board.QUEUED
        mine.release()
        apply_jobs.catch_up(b, adb)
        assert b.get(live)["status"] == board.UNSURE  # 那个程序没了，也没留下结果


def test_submitting_goes_on_while_a_trial_run_is_open_and_the_other_way_round(b, monkeypatch, tmp_path):  # noqa: F811
    queued, new, calls = job(b, "queued"), put(b, "new"), []
    fake(monkeypatch, {"queued": "submitted"}, calls)
    with held(tmp_path, "试填"):
        monkeypatch.setattr(sys, "argv", ["apply_jobs.py", "--submit", "--max", "9"])
        apply_jobs.main()
        with pytest.raises(SystemExit, match="试填"):
            apply_jobs.rehearse([new])
    assert b.get(queued)["status"] == board.DONE
    monkeypatch.setattr(runner, "run_apply", lambda db, mode, ids=None, **kw: [(db.get(i), runner.Outcome("dry_run", "")) for i in ids])
    with held(tmp_path, "投递"), held(tmp_path, "投递-2"), held(tmp_path, "投递-3"):
        assert apply_jobs.TRIAL_OK in apply_jobs.rehearse([new])[new]
        with pytest.raises(SystemExit, match="投递已经开满了"):
            apply_jobs.main()
        monkeypatch.setattr(sys, "argv", ["apply_jobs.py", "--submit", "--max", "9", "--only-ats", "workday"])
        apply_jobs.main()  # 专门投 Workday 的那一路还空着
        with held(tmp_path, "投递-4"), pytest.raises(SystemExit, match="投递已经开满了"):
            apply_jobs.main()
        with held(tmp_path, "投递-4"):  # 本人在，弹窗口投：另有两路，自动投开满了也进得去
            monkeypatch.setattr(sys, "argv", ["apply_jobs.py", "--submit", "--max", "9", "--headed", "--id", "nobody"])
            apply_jobs.main()
            with contextlib.ExitStack() as all_six, pytest.raises(SystemExit, match="投递已经开满了"):
                for place in apply_jobs.PLACES["本人点"]:
                    all_six.enter_context(held(tmp_path, place))
                apply_jobs.main()
    assert len(apply_jobs.PLACES["本人点"]) == together.LANES and len(runner.LANES["submit"][0]) >= sum(len(p) for n, p in apply_jobs.PLACES.items() if n != "试填")


def test_a_trial_result_is_on_the_board_before_the_batch_is_over(b, monkeypatch):  # noqa: F811
    first, second, seen = put(b, "first"), put(b, "second"), []

    def run_apply(db, mode, ids=None, on_result=None, **kw):
        on_result(db.get(first), runner.Outcome("dry_run", ""))
        with closing(board.Board()) as other:
            seen.extend(r["id"] for r in manager.pick(other, PLAN, 9, trial="ok"))
        return [(db.get(first), runner.Outcome("dry_run", "")), (db.get(second), runner.Outcome("blocked", "x"))]
    monkeypatch.setattr(runner, "run_apply", run_apply)
    apply_jobs.rehearse([first, second])
    assert seen == [first] and "试填没完成" in b.get(second)["trial"]


def test_a_company_on_trial_is_passed_over_until_that_is_done(b, monkeypatch):  # noqa: F811
    busy, free, calls = job(b, "busy"), job(b, "free"), []
    trial = shared.hold("company-busy")
    monkeypatch.setattr(apply_jobs.time, "sleep", lambda s: trial.release())
    fake(monkeypatch, {"busy": "submitted", "free": "submitted"}, calls)
    apply_jobs.run("submit", 9)
    assert len(calls) == 2 and {b.get(i)["status"] for i in (busy, free)} == {board.DONE}
    who = [r["job_id"] for r in b.conn.execute("SELECT job_id FROM log WHERE new = ? ORDER BY n", (board.APPLYING,))]
    assert who == [free, busy]


def test_what_was_submitted_meanwhile_is_not_tried(b):  # noqa: F811
    a, c, mine = put(b, "a"), put(b, "c"), put(b, "mine", status=board.BY_HAND)
    still = apply_jobs.untouched({a: board.NEW, c: board.NEW, mine: board.BY_HAND})
    b.move(a, board.APPLYING, "投递 agent")
    assert not still({"id": a}) and still({"id": c}) and still({"id": mine})
    b.move(a, board.DONE, "投递 agent")
    assert not still({"id": a})


def test_the_site_limits_come_from_the_plan(monkeypatch, tmp_path):
    got = {}
    monkeypatch.setattr(apply_jobs.site_pace, "configure", got.update)
    (tmp_path / "总管计划.yaml").write_text((HERE / "总管计划.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    apply_jobs.site_limits()
    assert got["myworkdayjobs.com"].at_once in (1, 2) and got["myworkdayjobs.com"].gap >= 20 and (got["myworkdayjobs.com"].first, got["myworkdayjobs.com"].rest) == (1800, 7200) and got[""].at_once == 4


class Program:
    """manager.run 开的程序：过几次再看才结束，结束时做一件事。"""

    def __init__(self, cmd, turns, end):
        self.cmd, self.turns, self.end, self.returncode = cmd, turns, end, None

    def poll(self):
        self.turns -= 1
        if self.turns <= 0 and self.returncode is None:
            self.returncode = 0
            self.end(self.cmd)
        return self.returncode


def drive(b, monkeypatch, plan, on_trial, on_submit):  # noqa: F811
    """跑一遍 manager.run，记下每次开了什么程序、当时还有什么在跑。"""
    started = []

    def popen(cmd, **kw):
        trial = "rehearse" in cmd
        p = Program(cmd, 5 if trial else 2, on_trial if trial else on_submit)
        started.append(("试填" if trial else "投递", [k for k, q in alive if q.returncode is None], cmd))
        alive.append(("试填" if trial else "投递", p))
        return p
    alive: list = []
    monkeypatch.setattr(manager.subprocess, "Popen", popen)
    monkeypatch.setattr(manager, "load_plan", lambda: plan)
    return started, manager.run(["ashby"], {"lever"}, every=0)


def test_run_submits_with_two_programs_while_the_rest_is_on_trial(b, monkeypatch):  # noqa: F811
    plan = {**PLAN, "每天投几个": 1, "投之前给我看一眼名单": False, "同时试填几个": 2, "同时投几份": 2}
    ready, new, lever = put(b, "ready", trial="12-23 20:00 试填完成，没有提交"), put(b, "new"), put(b, "lever", ats="lever", trial="12-23 20:00 试填完成，没有提交")

    def submitted(cmd):
        for r in b.rows(board.QUEUED):
            b.claim(r["id"]), b.move(r["id"], board.DONE, "投递 agent")
    started, why = drive(b, monkeypatch, plan, lambda cmd: b.conn.execute("UPDATE jobs SET trial = '12-23 20:01 试填完成，没有提交' WHERE id = ?", (new,)), submitted)
    assert not why and [s[0] for s in started] == ["投递", "投递", "试填"] and started[2][1] == ["投递", "投递"]
    assert started[0][2][-2:] == ["--chrome", "ashby"] and started[2][2][-1] == new
    assert b.get(ready)["status"] == board.DONE and {b.get(i)["status"] for i in (new, lever)} == {board.NEW}  # 今天的上限用完了


def test_run_stops_when_something_is_unconfirmed(b, monkeypatch):  # noqa: F811
    plan = {**PLAN, "每天投几个": 1, "投之前给我看一眼名单": False, "同时投几份": 2}
    put(b, "ready", trial="12-23 20:00 试填完成，没有提交"), put(b, "new")

    put(b, "u1", status=board.UNSURE), put(b, "u2", status=board.UNSURE)

    def unsure(cmd):
        for r in b.rows(board.QUEUED):
            b.claim(r["id"]), b.move(r["id"], board.UNSURE, "投递 agent")
    started, why = drive(b, monkeypatch, plan, lambda cmd: None, unsure)
    assert "没确认" in why and [s[0] for s in started] == ["投递", "投递", "试填"]  # 不再开新的，手上的试填让它填完


def test_after_the_brake_even_an_open_one_ends(b, monkeypatch):  # noqa: F811
    """--watch 以前过一分钟又自己接着投，等于没有刹车。"""
    for i in range(4):
        job(b, f"co{i}")
    fake(monkeypatch, {f"co{i}": "unconfirmed" for i in range(4)}, calls := [])
    monkeypatch.setattr(sys, "argv", ["apply_jobs.py", "--submit", "--watch"])
    with pytest.raises(SystemExit) as e:
        apply_jobs.main()
    assert e.value.code == apply_jobs.BRAKED == 3 and len(calls) == manager.BRAKE


def test_a_new_one_does_not_start_after_the_brake_until_somebody_has_looked(b, monkeypatch):  # noqa: F811
    """两个对话都是一份开一个程序：一边刹车了，另一边新开的也要停。"""
    calls = []
    fake(monkeypatch, {"a1": "unconfirmed", "a2": "unconfirmed", "a3": "unconfirmed", "b": "submitted"}, calls)
    for i in ("a1", "a2", "a3"):
        job(b, i)
    apply_jobs.run("submit", 9)
    job(b, "b"), apply_jobs.run("submit", 9, stopped=(why := []))
    assert len(calls) == 3 and "没看到确认" in why[0]
    apply_jobs.run("submit", 9, checked=True)
    assert len(calls) == 4 and b.counts()[board.QUEUED] == 0


def test_one_unconfirmed_does_not_stop_the_line(b, monkeypatch):  # noqa: F811
    """某公司：一份没确认，四路全停了 4 分钟。它自己放一边、不重投，别的接着投。"""
    fake(monkeypatch, {"a": "unconfirmed", "b": "submitted", "c": "submitted"}, calls := [])
    job(b, "a"), job(b, "b"), job(b, "c"), apply_jobs.run("submit", 9, stopped=(why := []))
    assert len(calls) == 3 and not why and b.counts()[board.UNSURE] == 1 and not manager.auto_block(b, {**PLAN, "投之前给我看一眼名单": False})


def test_after_a_rest_it_goes_on_by_itself(b):  # noqa: F811
    for i in range(manager.BRAKE):
        b.move(put(b, f"f{i}", status=board.APPLYING), board.FAILED, "投递 agent")
    assert manager.bad_streak(b) == manager.BRAKE
    b.conn.execute("UPDATE log SET at = ?", (f"{manager.datetime.now() - manager.timedelta(minutes=manager.REST + 1):%Y-%m-%dT%H:%M:%S}",))
    assert manager.bad_streak(b) == 0


def test_auto_queues_and_submits_only_its_own_systems(b, monkeypatch):  # noqa: F811
    g, a, wd = put(b, "g"), put(b, "a", ats="ashby"), put(b, "wd", ats="workday")
    started = []
    monkeypatch.setattr(manager, "load_plan", lambda: {**PLAN, "投之前给我看一眼名单": False})
    monkeypatch.setattr(manager.subprocess, "Popen", lambda cmd, **k: started.append(cmd[3:]) or types.SimpleNamespace(wait=lambda: 0))
    monkeypatch.setattr(sys, "argv", ["manager.py", "auto", "--only-ats", "ashby, oracle", "--chrome", "ashby"])
    with pytest.raises(SystemExit) as e:
        manager.main()
    assert e.value.code == 0 and started == [["--submit", "--only-ats", "ashby,oracle", "--chrome", "ashby"]]
    assert [b.get(i)["status"] for i in (g, a, wd)] == [board.NEW, board.QUEUED, board.NEW]


def test_run_keeps_to_the_daily_cap(b, monkeypatch):  # noqa: F811
    plan = {**PLAN, "每天投几个": 2, "投之前给我看一眼名单": False}
    put(b, "done", status=board.APPLYING), b.conn.execute("UPDATE jobs SET hard = hard")
    for i in range(4):
        put(b, f"ok{i}", trial="12-23 20:00 试填完成，没有提交")
    assert manager.room(b, plan) == 1 and manager.top_up(b, plan) == 1 and manager.room(b, plan) == 0 and manager.top_up(b, plan) == 0
    assert json.loads(b.rows(board.QUEUED)[0]["hard"])["verdict"] == "符合"


@pytest.mark.parametrize("at_once, lanes", [(None, 1), (1, 1), (2, 1), (4, 1)])
def test_workday_has_its_own_single_lane(b, monkeypatch, at_once, lanes):  # noqa: F811
    """三路投跑通了的，一路专门投 Workday。它只有一把锁，多开的也只会马上退出。"""
    for i in range(3):
        put(b, f"wd{i}", ats="workday", status=board.QUEUED)
    started = []
    monkeypatch.setattr(manager.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or types.SimpleNamespace(wait=lambda: 0))
    limits = {"网站限速": {"myworkdayjobs.com": {"同时开几个": at_once}}} if at_once else {}
    assert manager.send(b, {**PLAN, "同时投几份": 4, **limits}, ("workday",), []) == 0 and len(started) == lanes


def test_a_site_can_rest_after_every_application(b, monkeypatch):  # noqa: F811
    """Dayforce：歇过以后第一份投成，16 分钟后第二份就弹真人检查。投完一份就让它歇着，投递线跳过去投别的；没写的网站、没投出去的不歇。"""
    rests, status = [], ["submitted"]
    monkeypatch.setattr(apply_jobs, "plan", lambda: {"网站限速": {"dayforcehcm.com": {"投完一份歇几分钟": 180}, "greenhouse.io": {"同时开几个": 3}}})
    monkeypatch.setattr(apply_jobs.site_pace, "rest", lambda url, why, seconds=None: rests.append((url, seconds)))
    monkeypatch.setattr(runner, "run_apply", lambda db, mode, ids=None, **kw: [(db.get(i), runner.Outcome(status[0], "x")) for i in ids])
    with closing(apply_jobs.DB(apply_jobs.config.DB_PATH)) as adb:
        for n, (url, how) in enumerate([("https://jobs.dayforcehcm.com/a", "submitted"), ("https://jobs.dayforcehcm.com/b", "unconfirmed"), ("https://jobs.dayforcehcm.com/c", "blocked"),
                                        ("https://job-boards.greenhouse.io/x/jobs/1", "submitted"), ("https://jobs.example.com/1", "submitted")]):
            jid, status[0] = put(b, f"one{n}", ats="dayforce", status=board.QUEUED), how
            b.conn.execute("UPDATE jobs SET url = ? WHERE id = ?", (url, jid))
            apply_jobs.apply_one(b, adb, b.get(jid), "submit")
    assert rests == [("https://jobs.dayforcehcm.com/a", 10800.0), ("https://jobs.dayforcehcm.com/b", 10800.0)]


def test_a_site_that_refuses_the_program_is_left_alone_for_a_while(b, monkeypatch):  # noqa: F811
    """某公司拒绝了，一分钟后又去了某公司：整个系统先停，不一家家去试；拒绝过的公司不再去。"""
    rests, jid = [], put(b, "rpm", ats="oracle")
    b.conn.execute("UPDATE jobs SET url = 'https://rpm.fa.us2.oraclecloud.com/hcmUI/1' WHERE id = ?", (jid,))
    monkeypatch.setattr(apply_jobs.site_pace, "rest", lambda url, why, *a: rests.append(url))
    monkeypatch.setattr(apply_jobs.site_pace, "rest_after_check", lambda url, why: rests.append(url))
    from jobagent.apply import ats_oracle
    out = runner.Outcome("blocked", ats_oracle._REFUSED.format(status=403))
    monkeypatch.setattr(runner, "run_apply", lambda db, mode, ids=None, **kw: [(db.get(i), out) for i in ids])
    with closing(apply_jobs.DB(apply_jobs.config.DB_PATH)) as adb:
        apply_jobs.apply_one(b, adb, b.get(jid), "trial")
        assert rests == ["https://rpm.fa.us2.oraclecloud.com/hcmUI/1"] and "rpm.fa.us2.oraclecloud.com" in manager.doors(b)[0]
        out.reason = "有必填题答不了：x"
        apply_jobs.apply_one(b, adb, b.get(jid), "trial")
        assert len(rests) == 1
        out.reason, out.wall = runner.NEEDS_PERSON, True
        apply_jobs.apply_one(b, adb, b.get(jid), "trial")
        assert len(rests) == 1  # 别的系统的整页检查：连着两家才停（pause.py）
        b.conn.execute("UPDATE jobs SET url = 'https://lilly.wd115.myworkdayjobs.com/x', ats = 'workday' WHERE id = ?", (jid,))  # 礼来弹了一次整页检查，一分钟后又去了某公司：一次就停，不等第二家
        apply_jobs.apply_one(b, adb, b.get(jid), "trial")
        out.reason, out.wall = "提交时出现人机验证（不会自动处理）：…", False
        b.conn.execute("UPDATE jobs SET url = 'https://jobs.dayforcehcm.com/x', ats = 'dayforce' WHERE id = ?", (jid,))
        apply_jobs.apply_one(b, adb, b.get(jid), "trial")
        assert len(rests) == 2  # 没点名的系统照旧
        monkeypatch.setitem(apply_jobs.site_pace.LIMITS, "dayforcehcm.com", apply_jobs.site_pace.Limit(1, 60, 60))
        apply_jobs.apply_one(b, adb, b.get(jid), "trial")
    assert len(rests) == 3
