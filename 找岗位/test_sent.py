"""“已投”那一页：不联网，不碰真实数据。"""
import json

import board
import pytest
import sent
from jobagent import config
from test_board import b, job  # noqa: F401
from test_company import co, web  # noqa: F401
from test_mentor import adb, cases  # noqa: F401


@pytest.fixture
def data(tmp_path, monkeypatch, b, adb):  # noqa: F811
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    shots = tmp_path / "screenshots"
    shots.mkdir()
    (shots / "x-submitted.png").write_bytes(b"png"), (tmp_path / "secret.png").write_bytes(b"no")
    ids = [job(b, "Acme", board.DONE), job(b, "Globex", board.BY_HAND), job(b, "Initech", board.NEW)]
    said = [{"label": "City", "value": "", "nth": 0}, {"label": "City", "value": "St. Louis", "nth": 0}, {"label": "Resume", "kind": "file", "value": "resume"},
            {"label": "I agree", "value": True}, {"label": "Middle name", "value": ""}]
    adb.conn.execute("INSERT INTO attempts (job_id, at, mode, status, answers, screenshots) VALUES (?, '2026-12-24T07:44:11', 'submit', 'submitted', ?, ?)",
                     (ids[0], json.dumps(said), json.dumps([str(shots / "x-submitted.png"), str(tmp_path / "secret.png")])))
    b.conn.execute("UPDATE jobs SET reason = '你的投递表：2026-12-21 提交' WHERE id = ?", (ids[1],))
    for n, (day, kind) in enumerate((("2026-12-20", "interview"), ("2026-12-24", "applied"), ("2026-12-25", "rejection"))):
        adb.conn.execute("INSERT INTO inbox_items (msg_id, received, company, kind, summary) VALUES (?, ?, 'Acme, Inc.', ?, '信')", (str(n), day + "T09:00:00-06:00", kind))
    adb.conn.commit(), b.conn.commit()
    return ids


def test_lists_only_what_went_out(b, adb, data):  # noqa: F811
    got = sent.rows(b, adb)
    assert [(r["company"], r["at"], r["mine"], r["filled"]) for r in got] == [("Acme", "2026-12-24 07:44", False, True), ("Globex", "2026-12-21", True, False)]
    assert got[0]["reply"]["label"] == "没通过" and got[1]["reply"] == {}  # 投递以前来的面试邀请不算这一次的


def test_finds_the_letter_however_the_company_is_written(b, adb, data):  # noqa: F811
    """今天 78 个里先只对上 43 个：信里写的是某公司 LLC Internships，或者只在标题里写了某公司。"""
    mails = [{"kind": "applied", "at": "2026-12-24T09:00:00-06:00", "text": "", "company": c, "subject": sent._squash(s)} for c, s in (("Verition Group LLC Internships", "Thank you"), ("Greenhouse-Mail", "Perpay | Thank you for applying"))]
    assert [len(sent._from(mails, c)) for c in ("Verition", "Perpay", "Globex")] == [1, 1, 0]
    assert sent._reply(mails, "2026-12-24T08:59:00")["label"] == "已收到确认信" and sent._reply(mails, "2026-12-24T09:30:00") == {}  # 同一家后来又投的，前一封不算它的


def test_shows_the_final_answers(adb, data):  # noqa: F811
    x = sent.one(adb, data[0])
    assert [(a["q"], a["a"]) for a in x["answers"]] == [("City", "St. Louis"), ("Resume", "上传了简历"), ("I agree", "勾选")]
    assert x["shots"][0]["name"] == "确认页" and sent.one(adb, "nope")["answers"] == []


def test_only_screenshots_of_applications_are_served(b, adb, data, web):  # noqa: F811
    n = sent.one(adb, data[0])["n"]
    assert sent.shot(adb, n, 0) == b"png" and sent.shot(adb, n, 1) is None and sent.shot(adb, n, 9) is None and sent.shot(adb, 999, 0) is None
    assert web(f"/sent/shot/{n}/0") == (200, "png") and web(f"/sent/shot/{n}/1")[0] == 404 and web("/sent/shot/../../x")[0] == 404
    assert web("/sent/data", Host="evil.example")[0] == 403


def test_page_and_table(b, adb, data, web):  # noqa: F811
    assert "已投的岗位" in web("/sent")[1] and len(json.loads(web("/sent/data")[1])) == 2 and json.loads(web(f"/sent/one/{data[0]}")[1])["answers"]
    b.conn.execute("UPDATE jobs SET title = '=1+1' WHERE id = ?", (data[0],))
    b.conn.commit()
    lines = web("/sent.csv")[1].splitlines()
    assert lines[0].startswith("\ufeff投递时间,公司") and "'=1+1" in lines[1] and "你自己" in lines[2]
