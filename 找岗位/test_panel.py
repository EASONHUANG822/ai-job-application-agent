"""侧边面板的接口：不联网，不碰真实数据。"""
import board
import panel
import pytest
from test_board import b, job  # noqa: F401


def test_shows_one_page_sorted_by_advice(b, monkeypatch):  # noqa: F811
    monkeypatch.setattr(panel, "running", lambda: [])
    ids = [job(b, f"c{i}", board.NEW) for i in range(10)]
    b.conn.execute("UPDATE jobs SET advice = '不建议投', resume = '商业分析'")
    b.conn.execute("UPDATE jobs SET advice = '建议投', resume = '数据科学' WHERE id = ?", (ids[7],))
    got = panel.show(b, "new", "", "", 0)
    assert got["rows"][0]["id"] == ids[7] and len(got["rows"]) == 8 and (got["total"], got["pages"]) == (10, 2)
    assert got["options"] == {"advice": ["建议投", "不建议投"], "resume": ["商业分析", "数据科学"]} and got["counts"]["new"] == 10
    assert len(panel.show(b, "new", "", "", 99)["rows"]) == 2  # 页数超出就给最后一页
    assert [r["id"] for r in panel.show(b, "new", "", "数据科学", 0)["rows"]] == [ids[7]]
    assert "jd" not in got["rows"][0]


def test_buttons_only_do_what_the_person_may(b):  # noqa: F811
    jid = job(b, "co", board.NEW)
    assert panel.move(b, jid, board.QUEUED) == {"ok": False, "status": board.NEW}  # 投哪个是跟大总管说的
    assert b.get(jid)["status"] == board.NEW and board.page_rows(b)[0]["moves"] == {}
    b.user_move(jid, board.QUEUED)
    assert panel.move(b, jid, board.NEW) == {"ok": True, "status": board.NEW}
    b.user_move(jid, board.QUEUED)
    assert panel.move(b, jid, board.APPLYING)["ok"] is False and b.get(jid)["status"] == board.QUEUED
    assert panel.move(b, "nope", board.QUEUED) == {"ok": False, "status": ""}
    assert "本人（侧边面板）" in [r[0] for r in b.conn.execute("SELECT who FROM log")]


@pytest.mark.parametrize("line,want", [
    ("/x/.venv/bin/python -B 找岗位/apply_jobs.py --trial", ["正在试填"]), ("/x/Python 找岗位/find_jobs.py --refill", ["正在找岗位"]),
    ("/bin/zsh -c python find_jobs.py", []), ("vim tag.py", [])])
def test_tells_what_is_running(monkeypatch, line, want):
    monkeypatch.setattr(panel.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": line.encode()})())
    assert panel.running() == want
