"""作战室：不联网，不碰真实数据，不打开网页。"""
import json
import os
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
import sys
import types
from datetime import date, datetime, timedelta

import board
import company
import hearing
import mail_report
import manager
import mentor
import pytest
from test_board import b, job  # noqa: F401
from test_mentor import adb, attempt, cases  # noqa: F401


@pytest.fixture
def co(tmp_path, monkeypatch, b, adb, cases):  # noqa: F811
    monkeypatch.setattr(company, "RUNS", tmp_path / "没有.db"), monkeypatch.setattr(company, "WORK", tmp_path / "副本")
    monkeypatch.setattr(company, "DB_PATH", tmp_path / "公司.db")
    monkeypatch.setattr(mentor, "DB_PATH", tmp_path / "导师.db")
    monkeypatch.setattr(company, "running", lambda: []), monkeypatch.setattr(company.rounds, "STATE", tmp_path / "自动开始.json")
    monkeypatch.setattr(company, "_kept", {"body": "", "pulse": (), "at": 0.0}), monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.setattr(mail_report, "since_last", lambda today: company.datetime(2026, 12, 23))
    c = company.Company()
    yield c
    c.close()


@pytest.fixture
def web(co):
    srv = board.ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None, **headers):
        req = urllib.request.Request(base + path, None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
    call.port = srv.server_address[1]
    yield call
    srv.shutdown()


OK = {"X-Token": board.Handler.token}


def run(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", ["company.py", *map(str, args)])
    company.main()
    return capsys.readouterr().out


def waiting(cases, title="录音可以吗", key="题：录音"):  # noqa: F811
    now = board.now()
    return cases.conn.execute("INSERT INTO cases (key, title, status, ask, opened, changed) VALUES (?, ?, ?, ?, ?, ?)", (key, title, mentor.USER, "同意录音吗？", now, now)).lastrowid


def test_every_team_keeps_its_own_line(co, monkeypatch, capsys):
    for text in ("在修 Dayforce", "注册一组：在注册 UKG", "Oracle组: 在试 2 家", "注册二组 卡在激活邮件", "工程部：修好了 Dayforce"):
        run(monkeypatch, capsys, "report", "工程", text)  # 以前的叫法，还收，按组名分到注册和填表
    run(monkeypatch, capsys, "report", "投递", "在等名单：3 个"), run(monkeypatch, capsys, "report", "注册", "三组：在试 Taleo")
    said = lambda desk: [(r["team"], r["text"]) for r in co.reports(desk)]  # noqa: E731
    assert said("填表") == [("", "修好了 Dayforce"), ("Oracle 组", "在试 2 家")] and said("投递") == [("", "在等名单：3 个")]
    assert sorted(said("注册")) == sorted([("注册一组", "在注册 UKG"), ("注册二组", "卡在激活邮件"), ("三组", "在试 Taleo")])
    assert [d["name"] for d in company.page_data()["desks"]] == ["情报", "注册", "填表", "提速", "质检", "投递", "秘书"]
    co.conn.execute("UPDATE reports SET at = '2026-01-01T00:00:00' WHERE team != ''")
    assert said("填表") == [("", "修好了 Dayforce")]  # 早就收工的组不再占地方
    with pytest.raises(SystemExit):
        run(monkeypatch, capsys, "report", "没有这个部门", "x")


def test_numbers_come_from_the_inspectors_or_not_at_all(co, monkeypatch, capsys):
    number = lambda: {d["name"]: d["number"] for d in company.page_data()["desks"]}  # noqa: E731
    assert number()["注册"] == "" and "验收" not in number()["质检"]  # 还没验收过，不编数字
    for args in (("注册", "UKG", "通过", "登录进去了"), ("注册", "Oracle", "退回", "停在验证码"), ("填表", "Jobvite", "退回", "简历没传上"), ("填表", "Jobvite", "通过", "填到提交前")):
        run(monkeypatch, capsys, "check", *args)
    assert number()["注册"] == "能登录进去的网站系统 1 个" and number()["质检"].startswith("验收通过 2 个系统，退回 1 个")  # 同一个系统只算最近一次
    with pytest.raises(SystemExit):
        run(monkeypatch, capsys, "check", "投递", "UKG", "通过", "")


class Ears:
    """假的识别程序。"""

    def __init__(self, text=""):
        self.text, self.error, self.got, self.warmed = text, None, [], 0

    def warm(self):
        self.warmed += 1

    def hear(self, sound, words):
        self.got.append((sound, words))
        if self.error:
            raise self.error
        return self.text


def test_voice_becomes_text_for_him_to_check(co, web, b, monkeypatch, capfd):  # noqa: F811
    job(b, "Snowflake", board.NEW), job(b, "Unrelated", board.NEW)
    co.ask("Snowflake 要成绩单，有吗？")
    ears = Ears(" 没有成绩单 ")
    monkeypatch.setattr(hearing, "EAR", ears)
    webm = {**OK, "Content-Type": "audio/webm;codecs=opus"}
    assert web("/room/voice", b"abc", **{"Content-Type": "audio/webm"})[0] == 403 and web("/room/voice", b"abc", **{**webm, "Host": "evil.example"})[0] == 403
    assert web("/room/voice", b"abc", **OK, **{"Content-Type": "text/plain"})[0] == 415
    assert web("/room/voice", b"abc", **webm, **{"Content-Length": str(company.SOUND + 1)})[0] == 413 and web("/room/voice", b"", **webm)[0] == 400
    assert ears.got == [] and web("/room/voice/warm", b"")[0] == 403 and ears.warmed == 0
    assert web("/room/voice/warm", b"", **OK)[0] == 200 and ears.warmed == 1  # 点了麦克风就先开起来
    status, body = web("/room/voice", b"abc", **webm)
    assert status == 200 and json.loads(body) == {"text": "没有成绩单"}
    ((sound, words),) = ears.got
    assert sound == b"abc" and "CPT" in words and words.split("、")[-1] == "Snowflake" and "Unrelated" not in words
    assert co.unread() == [] and co.rows("SELECT status FROM asks")[0][0] == "等回答"  # 只给文字，不替他发
    ears.text = words + "。第二个选不可以"
    assert json.loads(web("/room/voice", b"abc", **webm)[1])["text"].endswith("第二个选不可以") and "OISS" not in web("/room/voice", b"abc", **webm)[1]  # 先念提示词、再听到话的，只留话
    for nothing in ("", "  ", "。", company.WORDS, words + "。"):  # 没人说话的时候，模型会把提示词念回来
        ears.text = nothing
        status, body = web("/room/voice", b"abc", **webm)
        assert status == 422 and "再说一次" in json.loads(body)["error"]
    ears.error = RuntimeError("sk-secret 没有额度")
    status, body = web("/room/voice", b"abc", **webm)
    assert status == 502 and "先打字" in body and "sk-secret" not in body
    out = "".join(capfd.readouterr())
    assert "RuntimeError" in out and "sk-secret" not in out and "成绩单" not in out


FAKE_EAR = r"""
import json, socket, sys
line = socket.socket(fileno=int(sys.argv[1]))
f = line.makefile("rb")
while head := f.readline():
    want = json.loads(head); sound = f.read(want["size"])
    if sound == b"die": sys.exit()
    if sound == b"hang": import time; time.sleep(30)
    line.sendall(json.dumps({"error": "InvalidDataError"} if sound == b"bad" else {"text": f"{len(sound)} {want['words']}"}).encode() + b"\n")
"""


def test_the_ear_stays_open_and_comes_back(tmp_path, monkeypatch):
    (tmp_path / "ear.py").write_text(FAKE_EAR)
    monkeypatch.setattr(hearing, "command", lambda: [sys.executable, str(tmp_path / "ear.py")])
    ear = hearing.Ear()
    ear.warm(), ear.warm()
    first = ear.proc
    assert ear.hear(b"x" * 900_000, "担保") == "900000 担保" and ear.hear(b"abc", "") == "3 " and ear.proc is first  # 一直是同一个，不用每句都开
    with pytest.raises(RuntimeError, match="InvalidDataError"):
        ear.hear(b"bad", "")
    assert ear.proc is first
    first.kill(), first.wait()  # 闲着自己关了：再开一个，这句话不丢
    assert ear.hear(b"abc", "") == "3 " and ear.proc is not first
    with pytest.raises(OSError):  # 每次都开不起来：不一直试
        ear.hear(b"die", "")
    monkeypatch.setattr(hearing, "WAIT", 1)
    with pytest.raises(TimeoutError):
        ear.hear(b"hang", "")
    assert ear.proc is None and ear.hear.__self__.lock.acquire(blocking=False)


def test_the_ear_can_not_reach_the_network_or_the_disk(tmp_path):
    for code in ("import socket; socket.create_connection(('127.0.0.1', 1), 1)", f"open({str(tmp_path / 'x')!r}, 'w')"):
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", hearing.CAGE, sys.executable, "-I", "-c", code], capture_output=True, text=True)
        assert "Operation not permitted" in r.stderr
    assert hearing.command()[:3] == ["/usr/bin/sandbox-exec", "-p", hearing.CAGE] and not (tmp_path / "x").exists()


def test_questions_from_the_ceo(co, monkeypatch, capsys):
    run(monkeypatch, capsys, "ask", "GPA 多少？", "--why", "1 个岗位", "--options", "3.5|不填")
    run(monkeypatch, capsys, "ask", "再问一个"), run(monkeypatch, capsys, "ask", "第三个")
    assert "记下了" in run(monkeypatch, capsys, "answered", 2, "可以") and "没有这个" in run(monkeypatch, capsys, "answered", 2, "改口")
    assert "不问了" in run(monkeypatch, capsys, "close", 3)
    out = run(monkeypatch, capsys, "asks")
    assert "1. [等回答] GPA 多少？" in out and "2. [答了] 再问一个\n   原话：可以" in out and "3. [不用问了]" in out
    assert [(x["ref"], x["options"]) for x in company.page_data()["need"]] == [("ceo:1", ["3.5", "不填"])]


def test_the_ceo_hears_a_message_and_replies(co, cases, monkeypatch, capsys):  # noqa: F811
    assert not co.listening() and company.wait(co, 0) == [] and "没有新留言" in run(monkeypatch, capsys, "inbox")
    threading.Timer(0.3, lambda: company.page_said("", "先别投 Lyft")).start()
    start = time.time()
    (m,) = company.wait(co, 1, nap=0.05)
    assert m["text"] == "先别投 Lyft" and time.time() - start < 5 and co.listening() and co.unread() == []  # 等的时候报过“在听”，读过就不再提醒
    run(monkeypatch, capsys, "reply", m["n"], "好，不投")
    assert [(x["who"], x["text"]) for x in company.page_data()["chat"]] == [("你", "先别投 Lyft"), ("CEO", "好，不投")]
    co.conn.execute("UPDATE beat SET at = at - 60")
    assert not co.listening()
    n = co.ask("GPA 多少？")
    assert company.page_said(f"ceo:{n}", "3.0")
    out = run(monkeypatch, capsys, "wait", "--minutes", "0")
    assert "回答 CEO 问题 1「GPA 多少？」" in out and "原话：3.0" in out


def test_page_takes_words_only_from_itself(co, web):
    status, page = web("/room")
    assert status == 200 and board.Handler.token in page and "__TOKEN__" not in page
    say = {"ref": "", "text": "你好"}
    assert web("/room/say", say)[0] == 403 and web("/room/say", say, **{"X-Token": "wrong"})[0] == 403
    for path, body in (("/room", None), ("/room/data", None), ("/room/say", say)):
        assert web(path, body, Host="evil.example", **OK)[0] == 403
    for bad in (b"x", b"[]", {"text": "没有 ref"}, {"ref": "", "text": "  "}, {"ref": "", "text": "长" * (company.MOST + 1)}):
        assert web("/room/say", bad, **OK)[0] == 400
    assert co.rows("SELECT * FROM mail") == []
    assert web("/room/say", say, **OK)[0] == 200 and [m["text"] for m in co.unread()] == ["你好"]
    assert json.loads(web("/room/data")[1])["chat"][0]["text"] == "你好"


def test_a_site_that_refuses_the_program_is_no_click_of_his():
    """Oracle 回 403 的，和“等你点一下”的分开写：点了也进不去，督办不算成要改的，导师也不用看。原来那几处照旧认得它。"""
    import apply_jobs
    import flow
    from jobagent.apply import ats_oracle, runner
    said = ats_oracle._REFUSED.format(status=403)
    assert said == "网站拒绝程序访问（403），没有绕过，只能自己投"
    assert not flow.HUMAN.search(said) and flow.HUMAN.search(runner.NEEDS_PERSON)
    assert flow.NOT_OURS.search(said) and apply_jobs.REFUSED.search(said) and apply_jobs.ONLY_PERSON.search(said)
    assert mentor.problems(said, "https://x.fa.us2.oraclecloud.com/hcmUI/1") == [("限制：拒绝程序访问", "网站拒绝程序访问")]
    assert mentor.problems("遇到人机验证，请手动投", "") == [("限制：人机验证", "人机验证或要登录的网站")]
    assert company.plain_reason(said).startswith("网站拒绝程序访问（403），点一下也没用")
    assert company.plain_reason("网站拒绝了这次操作（403），没有绕过，请手动投") == company.plain_reason(said)   # 以前记下的五十几个
    assert company.plain_reason("网站拒绝访问（不会尝试绕过），请手动投").startswith("网站拒绝程序访问，点一下也没用")
    assert "人机验证" in company.plain_reason("遇到人机验证或网站拒绝自动访问（不会尝试绕过），请手动投")


def test_answering_the_mentor_hands_it_back_to_claude(co, web, cases):  # noqa: F811
    n = waiting(cases)
    assert [x["text"] for x in company.page_data()["need"]] == ["同意录音吗？"]
    assert web("/room/say", {"ref": f"mentor:{n}", "text": "同意"}, **OK)[0] == 200
    c = cases.get(n)
    assert c["status"] == mentor.WORKING and c["ask"] == "" and [(t["who"], t["text"]) for t in cases.talk(n)] == [(mentor.ME, "同意")]
    assert co.unread()[0]["about"] == "同意录音吗？" and company.page_data()["need"] == []
    for ref in (f"mentor:{n}", "mentor:999", "ceo:999", "mentor:x", "ceo:²", "别的:1"):  # 已经答过的、没有的、乱写的
        assert web("/room/say", {"ref": ref, "text": "再说一次"}, **OK)[0] == 409
    assert len(co.unread()) == 1


def test_the_page_shows_what_goes_next_but_never_submits(co, web, b, monkeypatch):  # noqa: F811
    j = job(b, "Lyft", board.NEW)
    b.conn.execute("UPDATE jobs SET advice = '建议投', trial = '12-23 试填完成，没有提交', final_check = '12-23 通过', hard = '{\"verdict\": \"符合\", \"problems\": []}' WHERE id = ?", (j,))
    monkeypatch.setattr(manager, "auto_block", lambda b, plan: "有 1 个没确认的，先查邮箱")
    d = company.page_data()
    assert [r["text"] for r in d["next"]] == ["Lyft — Data Intern"] and d["need"] == [] and d["block"] == "有 1 个没确认的，先查邮箱"  # 只列出来，不找他点头
    for ref in ("", j, f"job:{j}"):
        web("/room/say", {"ref": ref, "text": "投 Lyft"}, **OK)
    assert b.get(j)["status"] == board.NEW and b.rows(board.QUEUED) == []
    page = (company.HERE / "room.html").read_text(encoding="utf-8")
    assert "/move" not in page and "innerHTML" not in page  # 页面上没有改岗位状态的请求；别处来的字只当文字显示


def test_room_shows_numbers_problems_and_the_battle(co, b, adb, cases, monkeypatch):  # noqa: F811
    done, stuck, wall = job(b, "Done"), job(b, "Stuck", board.NEW, "other"), job(b, "Wall", board.NEW, "other")
    b.claim(done), b.move(done, board.DONE, "投递 agent")
    b.conn.execute("UPDATE jobs SET advice = '建议投' WHERE id IN (?, ?)", (stuck, wall))
    attempt(adb, stuck, "浏览器操作出错：x"), attempt(adb, wall, "遇到人机验证或网站拒绝自动访问（不会尝试绕过），请手动投")
    (n,) = mentor.collect(b, adb, cases)
    t = waiting(cases, "先修哪个", mentor.TOPIC + "x")
    cases.update(t, status=mentor.SOLVED, ask="")
    cases.say(t, mentor.CLAUDE, "谈拢了：先修 UKG")
    monkeypatch.setattr(company, "running", lambda: [("填表", "正在试填")])
    d = company.page_data()
    assert (d["done"], d["cap"], d["need"]) == (1, manager.load_plan()["每天投几个"], []) and [(s["text"], len(s["note"])) for s in d["sent"]] == [("Done — Data Intern", 5)]
    late = job(b, "Late")  # 先没看到确认，后来 CEO 查到确认信：上面的数和下面的名单都要算上
    b.claim(late), b.move(late, board.UNSURE, "投递 agent")
    d = company.page_data()
    assert (d["done"], len(d["sent"])) == (1, 2)
    b.move(late, board.DONE, "CEO")
    d = company.page_data()
    assert (d["done"], len(d["sent"])) == (2, 2)
    b.conn.execute("UPDATE log SET at = '2026-01-01T00:00:00'")
    assert company.sent_today(b) == []  # 只列今天的
    job(b, "Queued")
    assert company.going(b, manager.load_plan())[0]["note"].startswith("已经排上了")
    (g,) = [g for g in d["groups"] if g["items"]]
    assert g["name"] == "讨论中" and g["items"][0]["who"] == "Stuck" and (g["items"][0]["mentor"], g["items"][0]["ceo"]) == ("还没看", "还没表态")
    assert [h["text"] for h in d["hand"]] == ["Wall — Data Intern"]
    assert [(x["title"], x["decision"], x["open"]) for x in d["topics"]] == [("先修哪个", "先修 UKG", False)]
    assert {x["name"]: x["live"] for x in d["desks"]}["填表"] == "正在试填" and [x["name"] for x in d["desks"]] == list(company.DESKS)


def test_jobs_that_did_not_go_out_say_why(co, b, adb, cases):  # noqa: F811
    wall, wrong, later = job(b, "Wall"), job(b, "Wrong"), job(b, "Later")
    for j, status, why in ((wall, board.MANUAL, "提交时出现人机验证（不会自动处理）：用 --headed 运行"), (wrong, board.FAILED, "总核对 agent 发现问题，没有提交：写成带过团队"), (later, board.FAILED, "网页超时")):
        b.claim(j), b.move(j, status, "投递 agent", why)
    b.move(later, board.QUEUED, "投递", "", only_from=(board.FAILED,))  # 又排上了，不算没投出去
    fell = {x["text"].split(" — ")[0]: x["note"] for x in company.page_data()["fell"]}
    assert set(fell) == {"Wall", "Wrong"} and "先放着" in fell["Wall"] and "写成带过团队" in fell["Wrong"] and "--headed" not in fell["Wall"]


def test_the_chart_has_everyone_and_survives_a_broken_watcher(co, monkeypatch, capsys):
    run(monkeypatch, capsys, "report", "CEO", "在画组织图")
    monkeypatch.setitem(sys.modules, "flow", None), monkeypatch.setitem(sys.modules, "clerk", None)  # 督办、书记员出错，页面照样打开
    d = company.page_data()
    assert list(d["heads"]) == ["CEO", "导师", "研究员", "督办", "书记员"] and d["heads"]["督办"]["stuck"] == [] and d["heads"]["书记员"]["found"] == []
    assert d["heads"]["CEO"]["busy"] and d["heads"]["CEO"]["said"][0]["text"] == "在画组织图"
    co.conn.execute("UPDATE reports SET at = '2026-01-01T00:00:00'")
    assert not company.page_data()["heads"]["CEO"]["busy"]
    page = (company.HERE / "room.html").read_text(encoding="utf-8")
    assert all(f'"{n}"' in page for n in ("你", *d["heads"], "填表", "质检", "投递"))


def test_urgent_mail_comes_first(co, adb, monkeypatch):  # noqa: F811
    todo = [{"text": "测评", "note": "明天截止", "link": "https://x.example/1", "urgent": True}, {"text": "面试", "note": "", "link": None, "urgent": False}]
    real = mail_report.report
    monkeypatch.setattr(mail_report, "report", lambda *a, **k: {**real(*a, **k), mail_report.TODO: todo})
    co.ask("GPA 多少？")
    assert [x["text"] for x in company.page_data()["need"]] == ["测评", "GPA 多少？", "面试"]


def test_when_leaves_out_todays_date():
    assert company.when(f"{date.today().isoformat()}T19:05:00") == "19:05" and company.when("2026-01-02T03:04:05") == "01-02 03:04"


def test_opening_never_kills_someone_elses_program(monkeypatch):
    class Out:
        def __init__(self, stdout):
            self.stdout = stdout
    monkeypatch.setattr(company, "_answers", lambda: 404)
    monkeypatch.setattr(company.os, "kill", lambda *a: pytest.fail("关了别人的程序"))
    monkeypatch.setattr(company.subprocess, "run", lambda cmd, **k: Out("123\n" if cmd[0] == "lsof" else "python other_server.py"))
    with pytest.raises(SystemExit, match="端口被别的程序占着"):
        company.serve()


def test_the_page_says_who_is_being_filled_right_now(co, b, monkeypatch, tmp_path):  # noqa: F811
    """说正在试填，就要写出是哪家、哪个网站；几路同时填的都写。"""
    monkeypatch.setattr(company, "crew", dict)
    jobs = [job(b, name, status, "greenhouse") for name, status in (("Acme", board.NEW), ("Beta", board.APPLYING), ("Gone", board.NEW), ("Copy", board.NEW))]
    folder = tmp_path / "副本" / "fill1" / "找岗位"
    folder.mkdir(parents=True)
    for path, rows in ((company.RUNS, ((0, "dry_run", "Acme", "读表单", os.getpid()), (1, "submit", "Beta", "填", os.getpid()), (2, "dry_run", "Gone", "填", 99999999))), (folder / "督办记录.db", ((3, "dry_run", "Copy", "", os.getpid()),))):
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE runs (job_id TEXT, start TEXT, mode TEXT, company TEXT, title TEXT, ats TEXT, end TEXT DEFAULT '', step TEXT DEFAULT '', step_at TEXT DEFAULT '', pid INTEGER)")
            conn.executemany("INSERT INTO runs (job_id, start, mode, company, title, step, pid) VALUES (?, ?, ?, ?, 'Intern', ?, ?)", [(jobs[k], (datetime.now() - timedelta(seconds=71)).isoformat(timespec="seconds"), mode, name, step, pid) for k, mode, name, step, pid in rows])
    d = company.page_data()
    assert [(x["company"], x["real"], x["step"], x["who"]) for x in d["filling"]] == [("Beta", True, "填", "投递"), ("Acme", False, "读表单", "投递"), ("Copy", False, "刚开始", "填表一组")]
    assert d["filling"][0]["step_at"] == d["filling"][0]["since"] < board.now() and d["filling"][0]["site"]  # 过了多久由页面自己走
    desk = {x["name"]: x for x in d["desks"]}
    assert desk["投递"]["live"].startswith("同时在填 2 家：Beta（") and "Acme（" in desk["投递"]["live"]  # 真的填和投都是投递部
    assert desk["填表"]["live"].startswith("正在填 Copy（") and [t["live"][:8] for t in desk["填表"]["teams"]] == ["正在填 Copy", ""]


def test_each_team_shows_what_it_does_now_not_an_old_report(co, monkeypatch, capsys):
    """质检 20:21 写的“余额用完了”挂了 20 分钟，老板以为它停工了。"""
    run(monkeypatch, capsys, "report", "质检", "余额用完了")
    co.conn.execute("UPDATE reports SET at = ?", ((datetime.now() - timedelta(minutes=30)).isoformat(timespec="seconds"),))
    steps = {"质检部": (0.2, "在跑一条长命令", "重填 Midwest", False), "Oracle 组": (4, "在干等", "等锁", False), "提速组": (0.1, "在跑一条长命令", "Run all tests", False), "质检二组": (9, "说完话停着", "", True)}
    fake = types.SimpleNamespace(DONE_TALKING="说完话停着", WAITING="在干等", now=dict, _last_step=lambda path, s: steps[path][1:3],
                                 teams=lambda now: [{"name": n, "task": "", "mins": v[0], "path": n, "finished": v[3]} for n, v in steps.items()])
    monkeypatch.setitem(sys.modules, "flow", fake)
    desk = {x["name"]: x for x in company.page_data()["desks"]}
    team = {t["name"]: t for x in desk.values() for t in x["teams"]}
    assert team["质检一组"]["live"] == "正在做：重填 Midwest" and team["质检一组"]["busy"] and not team["质检一组"]["said"] and "余额" not in str(desk["质检"])
    assert team["填表二组"]["live"] == "在等：等锁（4 分钟没动静）" and not team["填表二组"]["busy"]
    assert team["质检二组"]["live"].startswith("手上的做完了") and not team["质检二组"]["busy"] and desk["提速"]["live"] == "正在干活" and desk["质检"]["busy"]


def test_groups_on_the_chart_are_the_ones_he_was_told(co, monkeypatch, capsys):
    for text in ("注册一组：做完了 SuccessFactors", "提速组：分成两条线", "Oracle 组：在试 2 家"):
        run(monkeypatch, capsys, "report", "工程", text)
    run(monkeypatch, capsys, "report", "质检", "Lyft 对了")
    desk = {x["name"]: x for x in company.page_data()["desks"]}
    told = {t["name"]: [s["text"] for s in t["said"]] for x in desk.values() for t in x["teams"]}
    assert told == {"注册一组": ["做完了 SuccessFactors"], "填表一组": [], "填表二组": ["在试 2 家"], "质检一组": ["Lyft 对了"], "质检二组": []}
    assert [s["text"] for s in desk["提速"]["said"]] == ["分成两条线"]


def test_a_job_is_never_in_two_lists(co, b, cases):  # noqa: F811
    """没投成的也列在“投出去的”里；会自动投的又写着“只能你自己投”。"""
    fell, next_ = job(b, "Fell", board.APPLYING, "greenhouse"), job(b, "Next", board.NEW, "greenhouse")
    b.set_status(fell, board.UNSURE, "投递 agent", "没看到确认") if hasattr(b, "set_status") else b.move(fell, board.UNSURE, "投递 agent", "没看到确认")
    b.set_status(fell, board.MANUAL, "投递 agent", "表单被清空") if hasattr(b, "set_status") else b.move(fell, board.MANUAL, "投递 agent", "表单被清空")
    b.conn.execute("UPDATE jobs SET status = ?, advice = '建议投' WHERE id = ?", (board.QUEUED, next_))
    cases.conn.execute("INSERT INTO cases (key, title, status, jobs, opened, changed) VALUES ('k', 't', ?, ?, '2026-12-23T10:00:00', '2026-12-23T10:00:00')", (mentor.BY_HAND, json.dumps([next_])))
    d = company.page_data()
    assert d["sent"] == [] and [x["text"][:4] for x in d["fell"]] == ["Fell"] and [x["text"][:4] for x in d["next"]] == ["Next"] and d["hand"] == []


def test_a_sent_job_is_not_listed_as_only_by_hand(co, b, cases):  # noqa: F811
    """某公司第一次弹验证记成了只能自己投，换窗口投成以后还挂在那份名单里。"""
    sent, left = job(b, "Goaly", board.DONE, "ashby"), job(b, "Zed", board.MANUAL, "ashby")
    cases.conn.execute("INSERT INTO cases (key, title, status, jobs, opened, changed) VALUES ('g', 't', ?, ?, '2026-12-23T10:00:00', '2026-12-23T10:00:00')", (mentor.BY_HAND, json.dumps([sent, left])))
    b.conn.execute("UPDATE jobs SET advice = '建议投'")
    hand = [x["link"] for x in company.page_data()["hand"]]
    assert b.get(sent)["url"] not in hand and b.get(left)["url"] in hand


def test_changes_are_pushed_to_the_open_page(co, web, monkeypatch):
    monkeypatch.setattr(company, "SOON", 0)
    port = web.port
    assert web("/room/live", Host="evil.example")[0] == 403
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/room/live", timeout=10) as r:
        assert r.headers["Content-Type"].startswith("text/event-stream")
        def nxt(want):
            while not (line := r.readline().decode()).startswith(want):
                assert line, "断了"
            return line
        assert json.loads(nxt("data: {")[6:])["need"] == []
        nxt("event: tick")
        co.ask("GPA 多少？")
        assert [x["text"] for x in json.loads(nxt("data: {")[6:])["need"]] == ["GPA 多少？"]


def test_nothing_is_computed_again_while_nothing_moved(co, monkeypatch):
    ran, moved = [], [1]
    monkeypatch.setattr(company, "page_data", lambda: ran.append(1) or {"n": len(ran)}), monkeypatch.setattr(company, "pulse", lambda: tuple(moved))
    assert [json.loads(company.latest())["n"] for _ in range(3)] == [1, 1, 1]
    moved.append(2)
    assert json.loads(company.latest())["n"] == 1  # 刚算过，隔两秒再算
    company._kept["at"] -= company.SOON
    assert json.loads(company.latest())["n"] == 2
    company._kept["at"] -= company.LATEST
    assert json.loads(company.latest())["n"] == 3  # 没有文件动过，“几分钟没动静”也要跟着走


def test_old_words_come_off_the_page(co, monkeypatch, capsys):
    monkeypatch.setattr(company, "crew", lambda paused="": {})
    for name in ("情报", "投递", "CEO"):
        run(monkeypatch, capsys, "report", name, "正在做一件事")
    said = lambda: [len(x["said"]) for d in [company.page_data()] for x in [*d["desks"], d["heads"]["CEO"]] if x is d["heads"]["CEO"] or x["name"] in ("情报", "投递")]  # noqa: E731
    assert said() == [1, 1, 1]
    co.conn.execute("UPDATE reports SET at = ?", ((datetime.now() - timedelta(minutes=company.BUSY + 1)).isoformat(timespec="seconds"),))
    assert said() == [0, 0, 0]


def test_applying_says_what_came_last_and_when_it_goes_on(co, b, monkeypatch):  # noqa: F811
    monkeypatch.setattr(company, "crew", lambda paused="": {})
    desk = lambda: next(x for x in company.page_data()["desks"] if x["name"] == "投递")  # noqa: E731
    acme, held = job(b, "Acme", board.APPLYING, "greenhouse"), job(b, "Salesforce", board.QUEUED, "workday")
    b.move(acme, board.DONE, "投递 agent", "") if not hasattr(b, "set_status") else b.set_status(acme, board.DONE, "投递 agent", "")
    later = time.time() + 1800
    company.rounds.save(next=later, workday_after=later - 600)
    x = desk()
    assert not x["busy"] and x["live"].startswith("现在没有在投；上一份 ") and "Acme，投递成功" in x["live"] and "再试 Workday 的 Salesforce" in x["live"] and x["live"].endswith("自动开始")
    company.rounds.save(off=True)
    assert "自动开始" not in desk()["live"] and held


def test_a_pause_says_why_and_ends_by_itself(co, monkeypatch, capsys):
    """额度快用完时 CEO 让各组先停，页面却写“空着，等 CEO 派活”。"""
    step = {"质检部": (30, "说完话停着", "", True)}
    fake = types.SimpleNamespace(DONE_TALKING="说完话停着", WAITING="在干等", LONG="长", now=dict, _last_step=lambda path, s: step[path][1:3],
                                 teams=lambda now: [{"name": n, "task": "", "mins": v[0], "path": n, "finished": v[3]} for n, v in step.items()])
    monkeypatch.setitem(sys.modules, "flow", fake)
    live = lambda: next(t["live"] for x in company.page_data()["desks"] for t in x["teams"] if t["name"] == "质检一组")  # noqa: E731
    assert live().startswith("手上的做完了，空着")
    soon = datetime.now() + timedelta(minutes=5)
    assert "接着做" in run(monkeypatch, capsys, "pause", "额度用了 88%", "--until", f"{soon:%H:%M}") and live().startswith("先停着：额度用了 88%，")
    co.pause("额度用了 88%", board.now())
    assert live().startswith("手上的做完了，空着")


def test_the_ceo_is_seen_working_without_writing_a_report(co, monkeypatch, tmp_path):
    (tmp_path / "abc.jsonl").write_text("{}")
    state = ["在跑一条长命令", "改作战室页面"]
    monkeypatch.setitem(sys.modules, "flow", types.SimpleNamespace(SESSIONS=tmp_path, DONE_TALKING="说完话停着", WAITING="在干等", LONG="在跑一条长命令", now=dict, teams=lambda now: [], _last_step=lambda path, s: tuple(state)))
    me = lambda: company.page_data()["heads"]["CEO"]  # noqa: E731
    assert me()["live"] == ""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "abc")
    company.wait(co, 0)
    assert me()["live"] == "正在做：改作战室页面" and me()["busy"]
    state[:] = ["说完话停着", ""]
    assert not me()["busy"] and "等你说话" in me()["live"]


def test_a_stopped_team_is_shown_as_stopped(monkeypatch):
    """被停掉 17 分钟的组还写着“大模型还没有回话”。"""
    fake = types.SimpleNamespace(DONE_TALKING="停着", WAITING="在干等", LONG="长命令", _last_step=lambda p, s: ("大模型还没有回话", "旧的一步"),
                                 teams=lambda now: [{"name": "质检部", "task": "", "mins": 17, "path": "p", "finished": False, "stopped": True}])
    monkeypatch.setattr(company.importlib, "import_module", lambda name: fake)
    got = company.crew()["质检一组"]
    assert got["text"].startswith("停了") and not got["busy"] and "旧的一步" not in got["text"]


def test_a_watcher_that_is_off_costs_nothing(monkeypatch):
    """督办停用了一个星期，页面每次还替它算 50 秒，浏览器 12 秒没消息就重连，作战室一直是“正在连”。"""
    import flow
    monkeypatch.setattr(flow, "now", lambda: {"doing": "算过了"})
    monkeypatch.setattr(flow, "on", lambda: False)
    assert company._now("flow") == {}
    monkeypatch.setattr(flow, "on", lambda: True)
    assert company._now("flow") == {"doing": "算过了"}


def test_a_page_that_takes_long_is_not_worked_out_all_the_time(monkeypatch):
    n = []
    monkeypatch.setattr(company, "pulse", lambda: (len(n),)), monkeypatch.setattr(company, "page_data", lambda: n.append(1) or {"n": len(n)})
    company.latest()
    company._kept["cost"] = 5
    company._kept["at"] -= company.LATEST
    assert json.loads(company.latest())["n"] == 1
    company._kept["at"] -= 20
    assert json.loads(company.latest())["n"] == 2
