"""招聘系统正在要人机验证、先停一会儿的时候：没打开过的岗位，状态和试填结果都不动。不打开网页。"""
import pytest
from test_board import apply_jobs, b, board  # noqa: F401  先导入它：它把资料夹换成临时的
from test_manager import put

from jobagent.apply import pause, runner


@pytest.fixture
def quiet(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "write_review", lambda *a: "x")
    monkeypatch.setattr(apply_jobs, "HERE", tmp_path)
    monkeypatch.setattr(apply_jobs, "accounts_ok", lambda: False)
    monkeypatch.setattr(runner, "run_apply", lambda db, mode, ids=None, **kw: [(db.get(i), runner.Outcome("held", "workday 先停到 22:15")) for i in ids])


def test_held_jobs_keep_their_state(b, monkeypatch, quiet):  # noqa: F811
    monkeypatch.setattr(pause, "why", lambda row: "")
    old, queued = put(b, "old", ats="workday"), put(b, "queued", status=board.QUEUED, ats="workday")
    b.conn.execute("UPDATE jobs SET trial = '12-23 18:00 试填完成，没有提交' WHERE id = ?", (old,))
    apply_jobs.rehearse([old])
    assert b.get(old)["trial"] == "12-23 18:00 试填完成，没有提交" and b.get(old)["status"] == board.NEW
    apply_jobs.run("submit", 9)
    assert b.get(queued)["status"] == board.QUEUED and "22:15" in b.get(queued)["reason"] and b.submitted_today() == 0


def test_a_paused_system_is_not_even_claimed(b, monkeypatch, quiet):  # noqa: F811
    queued = put(b, "queued", status=board.QUEUED, ats="workday")
    monkeypatch.setattr(pause, "why", lambda row: "workday 先停到 22:15")
    monkeypatch.setattr(runner, "run_apply", lambda *a, **k: pytest.fail("不该打开"))
    apply_jobs.run("submit", 9)
    assert b.get(queued)["status"] == board.QUEUED and b.get(queued)["reason"] == "workday 先停到 22:15"
