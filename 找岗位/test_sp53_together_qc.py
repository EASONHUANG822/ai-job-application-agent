"""质检第 46 批：together.py 这一边。放进 找岗位/ 里跑（test_board 要先导入）。"""
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import pytest
from test_board import b  # noqa: F401
from test_lanes import held
from test_manager import put

import apply_jobs
import board
import manager
import together
from jobagent import config
from jobagent.apply import person


@pytest.fixture(autouse=True)
def own_places(monkeypatch, tmp_path):
    monkeypatch.setattr(apply_jobs, "LOCKS", tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(together, "AGAIN", 0.05)
    monkeypatch.setattr(manager, "REST", 0.01)  # 分钟


def settle(jid, status, reason=""):
    with closing(board.Board()) as own:
        own.move(jid, status, "投递 agent", reason, only_from=(board.QUEUED,))


def some(b, systems):  # noqa: F811
    return [dict(b.get(put(b, f"co{n}", ats=a, status=board.MANUAL, reason="人机验证"))) for n, a in enumerate(systems)]


def test_the_brake_is_no_rest_of_the_system(b):  # noqa: F811
    """到 19:36：歇一次、刹车还没松，就当成“在休息”，四个系统一个个跳过去，12 份一份没弹。"""
    jobs, ran = some(b, ["clearcompany", "clearcompany", "avature"]), []

    def run(cmd):
        ran.append(cmd[-1])
        if len(ran) <= 2:
            return SimpleNamespace(returncode=together.BRAKED)
        settle(cmd[-1], board.DONE)
    together.go(jobs, run)
    assert [b.get(r["id"])["status"] for r in jobs] == [board.DONE] * 3


def test_while_it_rests_nothing_stands_in_the_queue(b, monkeypatch):  # noqa: F811
    """歇着的时候留在 待投，会被自动投的那几路领走，在没人看的窗口里撞上验证。"""
    monkeypatch.setattr(manager, "REST", 0.03)
    jobs, ran, seen = some(b, ["jazzhr"]), [], []

    def run(cmd):
        ran.append(cmd[-1])
        if len(ran) == 1:
            return SimpleNamespace(returncode=together.BRAKED)
        settle(cmd[-1], board.DONE)
    t = threading.Thread(target=together.go, args=(jobs, run))
    t.start(), time.sleep(0.7)
    seen.append((len(ran), b.get(jobs[0]["id"])["status"], b.get(jobs[0]["id"])["reason"]))
    t.join(10)
    assert seen == [(1, board.MANUAL, "人机验证")] and b.get(jobs[0]["id"])["status"] == board.DONE


def test_a_brake_that_never_lets_go_is_said_and_everything_is_put_back(b, capsys):  # noqa: F811
    jobs, ran = some(b, ["clearcompany", "avature", "successfactors", "ashby"]), []
    together.go(jobs, lambda cmd: ran.append(cmd[-1]) or SimpleNamespace(returncode=together.BRAKED), lanes=3)
    assert len(ran) <= 9 and {b.get(r["id"])["status"] for r in jobs} == {board.MANUAL}
    out = capsys.readouterr().out
    assert "刹车还没松" in out and "在休息" not in out


def test_a_window_that_was_shown_and_then_the_brake(b):  # noqa: F811
    jobs, ran = some(b, ["jazzhr"] * 6), []

    def run(cmd):
        ran.append(cmd[-1])
        settle(cmd[-1], board.FAILED, "网站不收")
        return SimpleNamespace(returncode=together.BRAKED)
    together.go(jobs, run)
    assert ran == [r["id"] for r in jobs]  # 每份都弹过，只是中间歇一歇：不算“一直没松”


def test_stop_ends_the_rest_too(b, monkeypatch):  # noqa: F811
    monkeypatch.setattr(manager, "REST", 5)
    jobs, ran = some(b, ["jazzhr"] * 2), []
    t = threading.Thread(target=together.go, args=(jobs, lambda cmd: ran.append(cmd[-1]) or SimpleNamespace(returncode=together.BRAKED)))
    t.start(), time.sleep(0.5), person.nobody_came()
    t.join(5)
    assert not t.is_alive() and len(ran) == 1 and {b.get(r["id"])["status"] for r in jobs} == {board.MANUAL}


def test_done_is_done_whoever_has_the_places(b, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setitem(apply_jobs.PLACES, "本人点", ("投递-5",))
    jobs = some(b, ["jazzhr"])
    with held(tmp_path, "投递-6"):
        gone = threading.Event()

        def run(cmd):
            settle(cmd[-1], board.DONE)
            place = held(tmp_path, "投递-5")
            place.__enter__(), gone.set()
            run.place = place
        t = threading.Thread(target=together.go, args=(jobs, run), daemon=True)
        t.start(), gone.wait(5)
        t.join(3)
        alive = t.is_alive()
        run.place.__exit__(None, None, None)
        t.join(5)
    assert not alive


@pytest.mark.parametrize("lanes", [1, 6])
def test_every_job_is_opened_once_and_ends_where_it_belongs(b, lanes):  # noqa: F811
    """位置时有时没有、断网、刹车混着来：每份只真的开一次，没有一份留在 待投。"""
    jobs, tries, opened, lock = some(b, ["jazzhr", "bamboohr", "avature", "dayforce"] * 4), {}, [], threading.Lock()

    def run(cmd):
        jid = cmd[-1]
        with lock:
            n = tries[jid] = tries.get(jid, 0) + 1
        if n == 1 and int(jid[-1], 16) % 3 == 0:
            return SimpleNamespace(returncode=together.FULL)
        if n == 1 and int(jid[-1], 16) % 3 == 1:
            with closing(board.Board()) as own:
                own.conn.execute("UPDATE jobs SET reason = ? WHERE id = ?", (f"{together.OFFLINE}，没有提交", jid))
            return SimpleNamespace(returncode=0)
        with lock:
            opened.append(jid)
        settle(jid, board.DONE)
        return SimpleNamespace(returncode=0)
    together.go(jobs, run, lanes=lanes)
    assert sorted(opened) == sorted(r["id"] for r in jobs) and {b.get(r["id"])["status"] for r in jobs} == {board.DONE}
