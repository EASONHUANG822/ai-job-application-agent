"""书记员：不联网，不碰真实数据。最后一个测试用真的浏览器填一张本机上的假申请表。"""
import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_board import b, job  # noqa: F401  要在 jobagent 之前：它把 EasonPilot 的文件夹换成临时的

import apply_jobs
import board
import clerk
import pytest
from jobagent import config
from jobagent.apply import runner, timing
from jobagent.db import DB


POPEN = subprocess.Popen  # b 把它换成了假的，开浏览器要用真的


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(clerk, "DB_PATH", tmp_path / "督办.db")
    monkeypatch.setattr(timing, "sink", clerk.note)


def put(name="Acme", mode=clerk.TRIAL, seconds=300.0, minutes_ago=30, **kw):
    """假装记过一份：几分钟前开始，花了多少秒。"""
    start = datetime.now() - timedelta(minutes=minutes_ago)
    at = (start + timedelta(seconds=seconds)).isoformat(timespec="seconds")
    clerk.note({"job_id": f"id-{name}", "company": name, "title": "Data Intern", "ats": "other", "mode": mode, "start": start.isoformat(timespec="seconds"), "end": at, "status": "dry_run", "reason": "",
                "step": "", "step_at": at, "steps": {"大模型想答案": seconds * 0.6, "填": seconds * 0.4}, "pid": 0, **kw})


def out(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", ["clerk.py", *map(str, args)])
    clerk.main()
    return capsys.readouterr().out


def test_steps_add_up_and_the_same_step_twice_counts_once(book, monkeypatch):
    now = [0]
    monkeypatch.setattr(timing.time, "monotonic", lambda: now[0])
    timing.start({"id": "j1", "company": "Acme", "title": "Intern", "ats": "other"}, "submit")
    for now[0], step in ((10, "填"), (20, "填"), (25, "大模型想答案"), (30, "填")):
        timing.mark(step)
    (r,) = clerk.runs()
    assert (r["step"], r["end"], clerk.alive(r)) == ("填", "", True)  # 还没做完就能看到停在哪一步
    now[0] = 100
    timing.stop("submitted", "提交成功")
    (r,) = clerk.runs()
    assert r["steps"] == {"打开网页": 10, "填": 85, "大模型想答案": 5} and r["seconds"] == 100 and r["status"] == "submitted" and not clerk.alive(r)


def test_nothing_the_clerk_does_can_hurt_an_application(book, monkeypatch, caplog):
    timing.mark("填"), timing.stop("submitted")  # 没有开始过
    tried = []

    def broken(rec):
        tried.append(rec["step"])
        raise OSError("硬盘满了")
    monkeypatch.setattr(timing, "sink", broken)
    timing.start({"id": "j1", "company": "A", "title": "T", "ats": "o"}, "submit")
    for step in ("填", "翻页", "填"):
        timing.mark(step)
    timing.stop("submitted")
    assert tried == ["打开网页", ""]  # 坏过一次就不再试，免得每一步都等；最后再试一次
    timing.start({}, "submit"), timing.mark("填"), timing.stop("failed")  # 连岗位都读不出来
    monkeypatch.setattr(timing, "sink", clerk.note)
    lock = clerk.connect()
    lock.execute("BEGIN IMMEDIATE")  # 别人正占着记录文件
    start = time.time()
    timing.start({"id": "j2", "company": "A", "title": "T", "ats": "o"}, "submit")
    for k in range(50):
        timing.mark(f"步骤{k}")
    assert time.time() - start < 1.5
    lock.execute("ROLLBACK"), lock.close()
    timing.stop("submitted")
    assert clerk.runs()[0]["status"] == "submitted" and len(clerk.runs()[0]["steps"]) == 51


def test_now_tells_what_is_running_and_never_raises(book, tmp_path, monkeypatch):
    assert clerk.now() == {"doing": "", "number": "", "found": []}
    put("Acme", seconds=320, minutes_ago=1), put("Beta", clerk.SUBMIT, seconds=100, minutes_ago=2)
    gone = subprocess.Popen(["true"])
    gone.wait()
    put("Dead", end="", pid=gone.pid), put("Live", minutes_ago=3, end="", step="登录", pid=os.getpid())
    n = clerk.now()
    assert n["doing"] == "正在记：Live，已经 3 分钟，在「登录」" and n["number"] == "今天记了 2 份，中位 3 分 30 秒" or datetime.now().hour == 0
    assert {"text": "Acme — Data Intern", "note": "试填总共 5 分 20 秒：大模型想答案 3 分 12 秒，填 2 分 8 秒"} == {k: v for k, v in n["found"][0].items() if k != "at"} and len(n["found"]) == 2
    (tmp_path / "督办.db").write_text("坏了")
    for f in tmp_path.glob("督办.db-*"):
        f.unlink()
    assert clerk.now() == {"doing": "", "number": "", "found": []}


def test_list_and_show(book, monkeypatch, capsys):
    assert "还没有记录" in out(monkeypatch, capsys, "list")
    put("Acme", seconds=320), put("Beta", clerk.SUBMIT, seconds=100)
    assert "Beta" in out(monkeypatch, capsys, "list", "--n", 1) and "Acme" not in out(monkeypatch, capsys, "list", "--n", 1)
    shown = out(monkeypatch, capsys, "show", "id-Acme")
    assert "试填 Acme — Data Intern（id-Acme）：填到底，总共 5 分 20 秒" in shown and "    大模型想答案 3 分 12 秒" in shown and "Beta" not in shown


def test_span():
    assert [clerk.span(s) for s in (5, 60, 320, 900, 3600, 7500, 200000)] == ["5 秒", "1 分钟", "5 分 20 秒", "15 分钟", "1 小时", "2 小时 5 分钟", "2 天"]


def test_the_past_is_filled_in_and_marked_as_a_guess(book, b, tmp_path, monkeypatch, capsys):  # noqa: F811
    sent, tried, unknown = job(b, "Sent"), job(b, "Tried", board.NEW), job(b, "Unknown", board.NEW)
    b.claim(sent), b.move(sent, board.DONE, "投递 agent")
    b.conn.execute("UPDATE log SET at = CASE new WHEN '投递中' THEN '2026-12-20T10:00:00' WHEN '投递成功' THEN '2026-12-20T10:02:02' ELSE at END")
    adb = DB(config.DB_PATH)
    for jid, mode, status, at in ((sent, "submit", "submitting", "2026-12-20T10:01:30"), (sent, "submit", "submitted", "2026-12-20T10:02:00"),
                                  (tried, "dry_run", "blocked", "2026-12-20T09:04:00"), (unknown, "dry_run", "dry_run", "2026-12-20T09:05:00")):
        adb.conn.execute("INSERT INTO attempts (job_id, at, mode, status, reason) VALUES (?, ?, ?, ?, '')", (jid, at, mode, status))
    adb.commit(), adb.close()
    log = tmp_path / "run.log"
    log.write_text("09:01:00 apply-2 → [w2] Tried — Data Intern（greenhouse，DS 简历）\n09:02:00    别的\n", encoding="utf-8")
    end = datetime(2026, 12, 20, 9, 10).timestamp()
    os.utime(log, (end, end))
    assert "补了 2 份" in out(monkeypatch, capsys, "backfill", log) and "补了 0 份" in out(monkeypatch, capsys, "backfill", log)  # 再补一次不会重复
    assert [(r["company"], r["mode"], r["seconds"], r["est"], r["steps"]) for r in clerk.runs()] == [
        ("Tried", "dry_run", 180, 1, {clerk.EST_FILL: 180}), ("Sent", "submit", 120, 1, {clerk.EST_FILL: 90, clerk.EST_SEND: 30})]  # 没人记几点开始的，不编
    assert "（估的）" in out(monkeypatch, capsys, "list")


FORM = """<title>Data Intern</title><form><h1>Apply</h1><div id=one><label>First Name* <input name=first required></label><label>Last Name* <input name=last required></label>
<label>Email* <input name=email type=email required></label><label>Resume/CV* <input type=file name=resume required></label><button type=button onclick="one.remove();two.hidden=false">Next</button></div>
<div id=two hidden><label>Phone* <input name=phone type=tel required></label><button type=button onclick="setTimeout(()=>{document.body.innerHTML='<h1>Thank you for applying!</h1>'},300)">Submit application</button></div></form>"""


class LLM:
    usage = {}

    def json_chat(self, system, user, max_tokens=0):
        time.sleep(0.3)
        return {"ok": True, "problems": [], "answers": {}}


def test_a_real_form_is_timed_step_by_step(book, b, monkeypatch, caplog):  # noqa: F811
    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200), self.send_header("Content-Type", "text/html; charset=utf-8"), self.end_headers()
            self.wfile.write(FORM.encode())

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(subprocess, "Popen", POPEN)
    config.DATA_DIR.mkdir(exist_ok=True)
    jid = job(b, "Local", ats="other")
    for r in config.profile()["resumes"].values():
        for p in filter(None, (r.get("pdf"), r.get("docx"))):
            (config.ROOT / p).parent.mkdir(exist_ok=True)
            (config.ROOT / p).write_bytes(b"%PDF-1.4 test")
    adb = DB(config.DB_PATH)
    adb.conn.execute("UPDATE jobs SET url = ?, ats = 'other' WHERE id = ?", (f"http://127.0.0.1:{srv.server_address[1]}/apply", jid))
    adb.commit()
    with caplog.at_level(logging.INFO):
        ((_, result),) = runner.run_apply(adb, "submit", ids=[jid], workers=1, llm=LLM(), reviewer=lambda row, sheet: [])
    adb.close(), srv.shutdown()
    assert result.status == "submitted", (result.reason, caplog.text)
    (r,) = clerk.runs()
    assert r["status"] == "submitted" and list(r["steps"])[0] == "打开网页" and list(r["steps"])[-1] == "等确认页"
    assert {"进申请入口", "读表单", "填", "上传简历", "翻页", "提交前核对", "总核对", "点提交"} <= set(r["steps"])
    assert abs(r["seconds"] - clerk.ago(r["start"], datetime.fromisoformat(r["end"]))) < 2.5  # 每一步加起来就是总时间
    assert apply_jobs.timing is timing and json.dumps(r["steps"])
