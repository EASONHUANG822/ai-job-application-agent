"""质检第 49 批（弹窗第 4、5 条）：位置、和自动投抢不抢同一个岗位。不联网，不打开网页，用临时的总表。放在 找岗位/ 里跑。"""
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from test_board import apply_jobs, b, board  # noqa: F401  先导入它：它把资料夹换成临时的
from test_lanes import held
from test_manager import put

import together
from jobagent import config
from jobagent.apply import runner


@pytest.fixture(autouse=True)
def own_places(monkeypatch, tmp_path):
    monkeypatch.setattr(apply_jobs, "LOCKS", tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(together, "AGAIN", 0.05)


def next_one(b, **k):
    with closing(apply_jobs.DB(config.DB_PATH)) as adb:
        r, mine = apply_jobs.next_job(b, adb, k.pop("only", None), set(), 99, **k)
        if r:
            mine.release()
        return r and r["id"], mine if r is None else True


# ---- 3. 会不会和自动投、Workday 那一路抢

@pytest.mark.parametrize("ats, systems", [("successfactors", ("greenhouse", "successfactors")), ("workday", ("workday",)), ("ashby", ())])
def test_the_automatic_line_leaves_a_job_that_is_about_to_come_forward(b, ats, systems):  # noqa: F811
    """放进待投、窗口那一路还没领走的一两秒里，自动投来领：没有窗口，弹了真人检查就白填一遍，Dayforce 还要歇三小时。"""
    jid, seen = put(b, "Acme", ats=ats), []

    def run(cmd):  # 窗口那一路刚要开始
        seen.append(next_one(b, systems=systems)), seen.append(next_one(b, only=cmd[-1]))
        b.move(jid, board.DONE, "test")
    together.go([dict(b.get(jid))], run)
    assert seen == [(None, False), (jid, True)]  # 自动投那一路也不为它等着


def test_after_two_minutes_somebody_has_to_take_it(b):  # noqa: F811
    """窗口的程序断在半路：岗位不能永远留在待投里没人投。"""
    jid = put(b, "Acme", ats="successfactors")
    b.move(jid, board.QUEUED, "一起点", apply_jobs.FOR_HIM)
    assert next_one(b) == (None, False)
    b.conn.execute("UPDATE jobs SET status_at = ? WHERE id = ?", (f"{datetime.now() - timedelta(minutes=3):%Y-%m-%dT%H:%M:%S}", jid))
    assert next_one(b)[0] == jid


# ---- 5. 锁数和位置数

def test_there_is_a_lock_for_every_place_and_no_place_twice():
    places = [p for name, ps in apply_jobs.PLACES.items() if name != "试填" for p in ps]
    assert len(places) == len(set(places)) == len(set(runner.LANES["submit"][0])) == 12 and together.LANES == len(apply_jobs.PLACES["本人点"])


def test_full_places_wait_and_nothing_hangs_or_is_skipped(b, tmp_path):  # noqa: F811
    """没人看的两个位置都占着，四路一起等；空出一个就接着投，一份不漏，也不会互相等死。"""
    jobs, ran = [dict(b.get(put(b, f"co{n}", ats="workday" if n % 2 else "ashby"))) for n in range(5)], []
    taken = [held(tmp_path, p) for p in apply_jobs.PLACES["没人看"]]

    def run(cmd):
        try:
            with apply_jobs.alone("没人看", "满了"):
                time.sleep(0.05), ran.append(cmd[-1])
                with closing(board.Board()) as own:
                    own.move(cmd[-1], board.DONE, "test")
                return SimpleNamespace(returncode=0)
        except SystemExit as e:
            return SimpleNamespace(returncode=e.code)
    t = threading.Thread(target=together.go, args=(jobs, run, False, 4), daemon=True)
    t.start(), time.sleep(0.4)
    assert not ran and t.is_alive()
    taken[0].close(), t.join(20)
    assert not t.is_alive() and sorted(ran) == sorted(j["id"] for j in jobs)
    taken[1].close()


def test_his_six_places_are_not_taken_by_the_two_nobody_watches(b, tmp_path):  # noqa: F811
    hold = [held(tmp_path, p) for p in apply_jobs.PLACES["没人看"]]
    assert apply_jobs.room("本人点") and not apply_jobs.room("没人看") and hold


def test_a_plan_without_limits_or_with_odd_ones_does_not_stop_the_windows(b, monkeypatch):  # noqa: F811
    real = together.manager.load_plan()
    for limits in (None, {}, {"dayforcehcm.com": None}, {"dayforcehcm.com": {"两家之间隔几秒": 5}}):
        monkeypatch.setattr(together.manager, "load_plan", lambda limits=limits: {**real, "网站限速": limits})
        jid = put(b, f"co{str(limits)[:30]}", ats="dayforce", url="https://jobs.dayforcehcm.com/x")
        together.go([dict(b.get(jid))], lambda cmd: b.move(cmd[-1], board.DONE, "test"))
        assert b.get(jid)["status"] == board.DONE
