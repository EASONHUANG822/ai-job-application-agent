import json

import board
import manager
import pytest
import rounds


class Ran(list):
    slow: list
    between: object


@pytest.fixture
def r(tmp_path, monkeypatch):
    for name in ("STATE", "LOG", "MARK"):
        monkeypatch.setattr(rounds, name, tmp_path / name)
    ran, slow = Ran(), []
    ran.slow = slow

    class P:
        def __init__(self, cmd, **k):
            assert cmd[:3] == ["/usr/bin/caffeinate", "-i", "-s"]  # 没有 -s，合着盖子每分钟睡 17 秒
            ran.append(cmd[cmd.index("-B") + 1:])

        def wait(self, seconds=None):
            if seconds and slow:  # 一轮要投很久
                raise rounds.subprocess.TimeoutExpired("auto", slow.pop())
            return 0
    monkeypatch.setattr(rounds.subprocess, "Popen", P)
    ran.between = rounds.between
    monkeypatch.setattr(rounds, "between", lambda now: "")  # 它会看真的总表，单独测
    monkeypatch.setattr(rounds, "supply", lambda: (200, 200, 0))
    return ran


def test_a_round_starts_when_the_allowance_resets(r, monkeypatch):
    monkeypatch.setattr(rounds, "ask", lambda: (True, 20_000.0))
    rounds.save(next=2_000)
    rounds.MARK.write_text("x")
    assert rounds.tick(1_999) == "没到时间" and r == []
    assert rounds.tick(2_000) == "投了一轮" and [c[1:4] for c in r] == [["auto", "--only-ats", rounds.MAIN[0]], ["workday"]]
    assert rounds.load()["next"] == 20_060 and not rounds.MARK.exists()
    assert rounds.tick(2_300) == "没到时间" and len(r) == 2


def test_no_round_without_allowance_or_when_switched_off(r, monkeypatch):
    monkeypatch.setattr(rounds, "ask", lambda: (False, 9_000.0))
    assert rounds.tick(5_000) == "用不了" and rounds.load()["next"] == 9_060
    monkeypatch.setattr(rounds, "ask", lambda: (False, 0.0))
    assert rounds.tick(10_000) == "用不了" and rounds.load()["next"] == 10_000 + rounds.RETRY
    rounds.save(off=True)
    assert rounds.tick(99_000) == "没到时间" and r == []


def test_it_goes_on_looking_for_jobs_while_nothing_is_sent(r):
    rounds.save(off=True, look=True, next=1)
    assert rounds.tick(10_000) == "去找岗位" and r == [[*r[0][:1], "refill"]] and "manager.py" in r[0][0]
    assert rounds.tick(10_020) == "没到时间" and rounds.tick(10_000 + rounds.LOOK) == "去找岗位" and len(r) == 2
    rounds.MARK.write_text("")  # Claude 额度用完了：等重置
    assert rounds.tick(99_000) == "没到时间" and len(r) == 2


def test_reads_what_claude_reports():
    lines = [json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": 1798098600}}), "junk", json.dumps({"type": "result", "is_error": False})]
    assert rounds.limits(lines) == (True, 1798098600.0) and rounds.limits([]) == (False, 0.0)


class Board:
    """总表的替身：jobs 是 {编号: 状态}，投一家以后变成 after 里写的。"""
    jobs: dict
    back: list

    def close(self): pass
    def get(self, jid): return {"status": self.jobs[jid]}
    def rows(self, *want): return [{"id": i, "ats": "greenhouse" if i[0] == "g" else "workday", "company": i, "status": s, "url": f"https://x.{'wd5' if i[0] == 'x' else 'wd12'}.myworkdayjobs.com/{i}"} for i, s in self.jobs.items() if s in want]
    def move(self, jid, to, who, why, only_from): self.jobs[jid] = to; self.back.append(jid)


def lane(monkeypatch, tmp_path, jobs, after, room=9, plan={}):
    """专门投 Workday 的那一路跑一次。返回（投了哪几家，放回去的，说了什么）。"""
    monkeypatch.setattr(rounds, "HERE", tmp_path), monkeypatch.setattr(board, "Board", Board), monkeypatch.setattr(manager, "load_plan", lambda: plan)
    Board.jobs, Board.back, went = dict(jobs), [], []
    monkeypatch.setattr(manager, "auto_block", lambda b, p: ""), monkeypatch.setattr(manager, "room", lambda b, p: room)
    monkeypatch.setattr(manager, "pick", lambda b, p, n, trial: b.rows(board.NEW))
    monkeypatch.setattr(manager, "queue", lambda b, ids, who: (b.jobs.update({i: board.QUEUED for i in ids}), (ids, []))[1])

    def program(name, *args, **k):
        assert name == "apply_jobs.py" and args[:4] == ("--submit", "--only-ats", "workday", "--id")
        went.append(args[4]), Board.jobs.update({args[4]: after[args[4]]})
        return type("P", (), {"wait": lambda self: 0})()
    monkeypatch.setattr(rounds, "program", program)
    return went, Board.back, rounds.workday()


def test_workday_goes_through_its_jobs_one_after_another(r, tmp_path, monkeypatch):
    """一路专门投 Workday，没投成的放一边接着投下一家，不要卡住。"""
    jobs = {"g": board.NEW, "w1": board.NEW, "w2": board.NEW, "w3": board.NEW, "w4": board.QUEUED}
    went, back, said = lane(monkeypatch, tmp_path, jobs, {"w1": board.NEW, "w2": board.DONE, "w3": board.MANUAL, "w4": board.NEW})
    assert went == ["w4", "w1", "w2", "w3"] and back == [] and said == "投完" and "workday_after" not in rounds.load()
    assert lane(monkeypatch, tmp_path, {"g": board.NEW}, {}) == ([], [], "没有能投的")


@pytest.mark.parametrize("ends", [board.QUEUED, board.UNSURE])
def test_workday_rests_after_a_security_check_or_an_unconfirmed_one(r, tmp_path, monkeypatch, ends):
    """还排着 = 网站在休息，没有打开过。半小时后再来；排着的放回去，不占今天的名额。"""
    went, back, said = lane(monkeypatch, tmp_path, {"w1": board.QUEUED, "w2": board.QUEUED, "g": board.QUEUED}, {"w1": ends})
    assert went == ["w1"] and said == "歇一会儿" and back == (["w1", "w2"] if ends == board.QUEUED else ["w2"]) and Board.jobs["g"] == board.QUEUED
    assert rounds.load()["workday_after"] > rounds.time.time() + rounds.RETRY - 60


def test_workday_rests_after_three_in_a_row_that_failed(r, tmp_path, monkeypatch):
    jobs = {f"w{i}": board.NEW for i in range(5)}
    went, _, said = lane(monkeypatch, tmp_path, jobs, dict.fromkeys(jobs, board.FAILED))
    assert went == ["w0", "w1", "w2"] and said == "歇一会儿"
    went, _, said = lane(monkeypatch, tmp_path, jobs, dict.fromkeys(jobs, board.NEW))  # 有题答不了、停在提交前的：接着投下一家
    assert len(went) == 5 and said == "投完"


def test_workday_already_queued_goes_even_when_the_day_is_full(r, tmp_path, monkeypatch):
    """排着 12 个 Workday，名额正好被它们自己占满，一个都没开始。每天的上限由 apply_jobs 把关。"""
    assert lane(monkeypatch, tmp_path, {"w1": board.QUEUED, "w2": board.NEW}, {"w1": board.DONE}, room=0)[0] == ["w1"]


def test_a_job_waiting_for_its_window_is_left_to_the_window(r, tmp_path, monkeypatch):
    """某公司：弹窗口那一路刚排上，这一路就抢去了；没有窗口会被拦，整个 Workday 停两小时。歇的时候也不放回去。"""
    went, back, _ = lane(monkeypatch, tmp_path, {"x1": board.QUEUED, "w1": board.QUEUED}, {"w1": board.UNSURE}, plan={"Workday进得去的机房": ["wd12"]})
    assert went == ["w1"] and back == [] and Board.jobs["x1"] == board.QUEUED


def test_newly_cleared_systems_stop_at_the_first_failure(r, monkeypatch):
    """先投某公司，它没投成就不再投某公司；别的系统不受影响。"""
    jobs = {"m": ["https://jobs.dayforcehcm.com/en-US/m", board.NEW], "v": ["https://jobs.dayforcehcm.com/en-US/v", board.NEW], "s": ["https://stripe.com/jobs/s", board.QUEUED], "h": ["https://jobs.howmet.com/h", board.NEW], "old": ["https://jobs.dayforcehcm.com/o", board.DROPPED]}

    class B:
        def close(self): pass
        def get(self, jid): return {"status": jobs[jid][1], "url": jobs[jid][0], "company": jid} if jid in jobs else None
        def rows(self, status): return [{"url": u} for u, s in jobs.values() if s == status]
    queued = []
    monkeypatch.setattr(board, "Board", B), monkeypatch.setattr(manager, "auto_block", lambda b, p: ""), monkeypatch.setattr(manager, "room", lambda b, p: 9)
    monkeypatch.setattr(manager, "load_plan", lambda: {"放行的岗位": ["old", "gone", "m", "v", "s", "h"]})
    monkeypatch.setattr(manager, "queue", lambda b, ids, who, cleared: (queued.extend(ids), (ids, []))[1])
    rounds.cleared()
    assert [c[1:] for c in r] == [["--submit", "--id", "m"], ["--submit", "--id", "s"], ["--submit", "--id", "h"]] and queued == ["m", "h"]
    # 某公司：这个系统投成过，一家没填好不耽误别家
    r.clear(), jobs.update(old=["https://jobs.dayforcehcm.com/o", board.DONE])
    rounds.cleared()
    assert [c[-1] for c in r] == ["m", "v", "s", "h"]


def test_it_keeps_looking_until_there_are_enough_and_rests_a_day_when_nothing_turns_up(r, monkeypatch):
    """马上能投的要在 200 个以上，不够就一直找；连着 10 小时没找到，停一天再找。"""
    now, half, found = 1_000_000, rounds.SHORT, 0
    monkeypatch.setattr(rounds, "supply", lambda: (199, 200, found))
    assert [rounds.look(now + i * half) for i in range(20)] == ["去找岗位"] * 20 and rounds.look(now + 19 * half + 60) == "没到时间"
    found = now + 9 * 3600  # 第 9 小时找到过一个：从那时重新数
    assert rounds.look(now + 10 * 3600) == "去找岗位" and rounds.look(now + 18 * 3600) == "去找岗位"
    assert rounds.look(now + 19 * 3600) == "停一天" and rounds.look(now + 42 * 3600) == "没到时间" and "停一天" in rounds.LOG.read_text()
    assert rounds.look(now + 43 * 3600) == "去找岗位" and rounds.look(now + 44 * 3600) == "去找岗位"  # 歇完重新数 10 小时
    monkeypatch.setattr(rounds, "supply", lambda: (200, 200, found))
    assert rounds.look(now + 44 * 3600 + half) == "没到时间" and rounds.look(now + 45 * 3600) == "去找岗位" and rounds.load()["short_since"] == 0


def test_confirmation_letters_are_collected_while_a_long_round_runs(r, monkeypatch):
    """今天投的都没写“收到确认信”。邮箱一天只读一次，一轮又要投很久。"""
    monkeypatch.setattr(rounds, "ask", lambda: (True, 9e9)), monkeypatch.setattr("sys.argv", ["rounds.py", "tick"])
    rounds.main()  # 开始一轮不等它投完，下一次 tick 照样收信
    rounds.save(letters=0), rounds.main()
    assert [c[0].rsplit("/", 1)[-1] for c in r if "--letters" in c] == ["mail_report.py"] * 2


def test_letters_come_with_every_tick(r, monkeypatch):
    monkeypatch.setattr("sys.argv", ["rounds.py", "tick"])
    rounds.save(next=9e12)
    rounds.main()
    assert [c[1:] for c in r] == [["--letters"], ["open", "--quiet"]]  # 作战室断了也在这时候重开


def test_jobs_found_between_rounds_go_out_right_away(r, monkeypatch):
    """那天到中午有 7.8 小时投递程序空着，新岗位要等下一轮才投。"""
    state = {"sent": 3, "busy": False, "block": "", "queued": [], "new": [{"id": "g", "ats": "greenhouse", "company": "G"}, {"id": "w", "ats": "workday", "company": "W"}]}

    class B:
        def close(self): pass
        def submitted_today(self): return state["sent"]
        def rows(self, *a): return state["queued"]
    monkeypatch.setattr(board, "Board", B), monkeypatch.setattr(manager, "load_plan", lambda: {"每天投几个": 100}), monkeypatch.setattr(manager, "room", lambda b, p: 9)
    monkeypatch.setattr(manager, "busy", lambda name: state["busy"]), monkeypatch.setattr(manager, "auto_block", lambda b, p: state["block"])
    monkeypatch.setattr(manager, "pick", lambda b, p, n, trial: state["new"]), monkeypatch.setattr(rounds, "waiting", lambda r: r.get("why", ""))
    monkeypatch.setattr(manager, "after_maintenance", lambda b: 0), monkeypatch.setattr(manager, "top_up", lambda b, p, only: 0)
    look, go = ["refill"], ["auto", "--only-ats", rounds.MAIN[0], "--chrome", "ashby", "dayforce"]
    rounds.save(workday_after=9e12)  # Workday 那一路单独测
    assert r.between(10_000) == "接着投" and [c[1:] for c in r] == [look, go]
    assert r.between(10_020) == "" and len(r) == 2  # 每 20 秒看一次：还是同样那几个就不重复叫
    assert r.between(10_300) == "接着投" and [c[1:] for c in r[2:]] == [go]  # 找新的一小时一次
    for change in ({"busy": True}, {"busy": False, "block": "连着没投成"}, {"block": "", "sent": 100}, {"sent": 3, "new": [{"ats": "workday", "company": "W"}]}, {"queued": [{"ats": "ashby", "company": "A", "why": "等核对简历"}]}):
        state.update(change)
        assert r.between(10_600) == "" and len(r) == 3, change
    assert r.between(10_000 + rounds.LOOK) == "" and [c[1:] for c in r[3:]] == [look]
    state["new"], state["queued"] = [{"id": "n", "ats": "ashby", "company": "N"}], []
    assert r.between(10_000 + rounds.LOOK + 20) == "接着投" and [c[1:] for c in r[4:]] == [go]  # 换了新的，马上投
    rounds.MARK.write_text("x")
    assert r.between(99_000) == "" and len(r) == 5  # 额度用完了，什么都不开


def test_a_free_lane_is_filled_while_the_others_are_busy(r, monkeypatch):
    """一份慢的占着一路，别的路不等它；Workday 那一路空着，5 分钟内叫它看一眼。"""
    class B:
        def close(self): pass
        def submitted_today(self): return 0
        def rows(self, *a): return []
    busy = {"投递", "投递-2"}
    monkeypatch.setattr(board, "Board", B), monkeypatch.setattr(manager, "load_plan", lambda: {"每天投几个": 700}), monkeypatch.setattr(manager, "room", lambda b, p: 9)
    monkeypatch.setattr(manager, "busy", lambda name: name in busy), monkeypatch.setattr(manager, "auto_block", lambda b, p: "")
    monkeypatch.setattr(manager, "pick", lambda b, p, n, trial: [{"id": "o", "ats": "oracle", "company": "O"}])
    monkeypatch.setattr(manager, "top_up", lambda b, p, only: 0)
    rounds.save(looked=10_000)
    assert r.between(10_000) == "接着投" and [c[1] for c in r] == ["workday", "auto"]
    busy.update(("投递-3", "投递-4"))
    assert r.between(10_400) == "" and len(r) == 2


def test_new_jobs_are_queued_while_every_lane_waits_for_a_resting_site(r, monkeypatch):
    """三路都在等 Dayforce 歇完，新放回来的岗位没人去排，要等它们空出来。"""
    state, asked = {"queued": [{"id": "d", "ats": "dayforce", "company": "D", "why": ""}], "block": "", "sent": 0}, []

    class B:
        def close(self): pass
        def submitted_today(self): return state["sent"]
        def rows(self, *a): return state["queued"]
    monkeypatch.setattr(board, "Board", B), monkeypatch.setattr(manager, "load_plan", lambda: {"每天投几个": 700}), monkeypatch.setattr(manager, "after_maintenance", lambda b: 0)
    monkeypatch.setattr(manager, "busy", lambda name: True), monkeypatch.setattr(manager, "auto_block", lambda b, p: state["block"])
    monkeypatch.setattr(rounds, "waiting", lambda r: r.get("why", "")), monkeypatch.setattr(manager, "top_up", lambda b, p, only: asked.append(only) or 1)
    rounds.save(looked=10_000, workday_after=9e12)
    assert r.between(10_000) == "" and len(asked) == 1 and set(asked[0]) == set(rounds.MAIN[0].split(",")) and "又排上 1 个" in rounds.LOG.read_text()
    assert r.between(10_020) == "" and len(asked) == 1  # 一分钟看一次
    for change in ({"block": "连着没投成"}, {"block": "", "sent": 700}):  # 该停的照停
        state.update(change)
        assert r.between(10_200) == "" and len(asked) == 1, change
    assert len(r) == 0  # 不多开一路


def test_every_system_that_has_worked_goes_out_by_itself():
    import manager
    assert set(rounds.MAIN[0].split(",")) == manager.TESTED and {"avature", "paycor"} <= manager.TESTED
