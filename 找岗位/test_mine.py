"""mine.py：只能本人自己投的那一页。都是编的岗位，不联网。"""
import json

import pytest
from test_board import PASSED, b, job  # noqa: F401  要最先读：它把资料文件夹换成编的
from test_line import home  # noqa: F401

import board
import mine


def put(b, name, ats="icims", status=board.NEW, **more):  # noqa: F811
    jid = job(b, name, status)
    for k, v in ({"ats": ats, "hard": PASSED, "company": f"{name} Inc", "url": f"https://careers-{name}.icims.com/jobs/1/job"} | more).items():
        b.conn.execute(f"UPDATE jobs SET {k} = ? WHERE id = ?", (v, jid))
    return jid


NO = json.dumps({"verdict": "拿不准", "problems": [{"kind": "time", "sure": False, "quote": "q", "why": "w"}], "key": "k"}, ensure_ascii=False)


@pytest.mark.parametrize("more, listed", [
    ({}, True), ({"ats": "ukg"}, True), ({"ats": "greenhouse"}, False), ({"ats": "jazzhr"}, False), ({"hard": NO}, False), ({"hard": ""}, False),
    ({"deadline": "2020-01-01"}, False), ({"advice": "不建议投"}, False), ({"status": board.DONE}, False), ({"status": board.DROPPED}, False),
    ({"ats": "oracle", "status": board.MANUAL, "reason": "这家网站拒绝程序（403）"}, True), ({"ats": "oracle", "status": board.MANUAL, "reason": "必须填推荐人"}, False),
    ({"status": board.MANUAL, "reason": "要交本科成绩单"}, False)])
def test_only_jobs_he_can_send_and_the_program_cannot(b, more, listed):  # noqa: F811
    jid = put(b, "acme", **more)
    assert [r["id"] for r in mine.rows(b)] == [jid] * listed


def test_the_best_come_first_and_the_same_job_only_once(b):  # noqa: F811
    low, top = put(b, "lowco", sponsor="D", category="其他"), put(b, "topco", sponsor="B", category="量化")
    put(b, "again", sponsor="D", company="topco Inc", title=b.get(top)["title"])
    assert [r["id"] for r in mine.rows(b)] == [top, low]


def test_he_marks_it_as_sent(b):  # noqa: F811
    jid = put(b, "acme")
    assert b.user_move(jid, board.BY_HAND) and b.get(jid)["status"] == board.BY_HAND and mine.rows(b) == []
