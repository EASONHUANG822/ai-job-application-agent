"""督办：不联网，不碰真实数据，不看这台电脑上正在跑什么。"""
import json
import os
import time
from datetime import datetime, timedelta

from test_board import STARTED, b, job  # noqa: F401  要在 jobagent 之前：它把 EasonPilot 的文件夹换成临时的

import board
import clerk
import company
import flow
import manager
import mentor
import pytest
from jobagent import config
from jobagent.db import DB

PLAN = {"每天投几个": 100, "分类": [], "实习时间": [], "不投的公司": [], "同一家公司一次最多": 1, "投以前投过的公司": False, "投要注册账号的网站": True, "拿不准也投的岗位": [], "投之前给我看一眼名单": False, "备注": []}
SUBMITTER = (1, 3.0, "/x/python 找岗位/apply_jobs.py --submit")
WINDOW = (2, 3.0, "/x/Python 找岗位/apply_jobs.py --submit --headed --id 1")


def at(minutes: float) -> str:
    """几分钟以前。"""
    return (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")


class World:
    """一家假公司：正常运转，没有卡点。测试再往里放问题。"""

    def __init__(self, b, monkeypatch, tmp_path):  # noqa: F811
        self.b, self.ps, self.hold = b, [], []
        plan = tmp_path / "计划.yaml"
        plan.write_text(json.dumps(PLAN, ensure_ascii=False), encoding="utf-8")
        old = time.time() - 86400
        os.utime(plan, (old, old))
        monkeypatch.setattr(manager, "PLAN", plan)
        monkeypatch.setattr(flow, "programs", lambda: self.ps)
        monkeypatch.setattr(flow, "holders", lambda: self.hold)
        monkeypatch.setattr(flow, "room_page", lambda: ("", None))
        self.adb, self.cases, self.co = DB(config.DB_PATH), mentor.Cases(), company.Company()

    def job(self, name, status=board.NEW, minutes=0.0, ats="greenhouse", **cols):
        jid = job(self.b, name, status, ats)
        cols = {"advice": "建议投", "hard": '{"verdict": "符合", "problems": [], "key": "x"}', "status_at": at(minutes), "found_at": at(minutes), **cols}
        self.b.conn.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", (*cols.values(), jid))
        return jid

    def passed(self, name, minutes):
        t = at(minutes)
        jid = self.job(name, minutes=minutes, trial=f"{t[5:16].replace('T', ' ')} 试填完成，没有提交", final_check="12-23 19:00 通过")
        self.tried(jid, minutes, "dry_run")
        return jid

    def tried(self, jid, minutes, status="blocked", reason="", mode="dry_run"):
        self.adb.conn.execute("INSERT INTO attempts (job_id, at, mode, status, reason, final_url) VALUES (?, ?, ?, ?, ?, 'https://x.example/')", (jid, at(minutes), mode, status, reason))
        self.adb.commit()

    def busy(self):
        """有一批刚做完：全公司没有闲着。"""
        self.tried("别的岗位", 0.1, "dry_run")

    def run(self, name, step, step_s, start_s, mode=clerk.TRIAL, jid="", done=False, **steps):
        """书记员记的一份：开始 start_s 秒了，现在这一步 step_s 秒了。done 就是已经做完的，steps 是每一步几秒。"""
        ago = lambda s: (datetime.now() - timedelta(seconds=s)).isoformat()  # noqa: E731
        clerk.note({"job_id": jid or name, "company": name, "title": "Data Intern", "ats": "greenhouse", "mode": mode, "start": ago(start_s), "end": ago(1) if done else "", "status": "dry_run" if done else "",
                    "reason": "", "step": "" if done else step, "step_at": ago(step_s), "steps": steps, "pid": os.getpid()}, est=name.startswith("Est"))

    def team(self, name, minutes, *entries, finished=False, stopped=False):
        """CEO 派出去的一个后台组，记录几分钟没变了。"""
        folder = flow.SESSIONS / "s1" / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"agent-{name[:4]}.meta.json").write_text(json.dumps({"description": f"{name}：修好 UKG", **({"finished": True} if finished else {}), **({"stoppedByUser": True} if stopped else {})}, ensure_ascii=False), encoding="utf-8")
        path = folder / f"agent-{name[:4]}.jsonl"
        path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8")
        os.utime(path, (time.time() - minutes * 60,) * 2)

    def found(self, only=""):
        return [f for f in flow.look() if f["key"].startswith(only)]


@pytest.fixture
def w(b, tmp_path, monkeypatch):  # noqa: F811
    for mod, name in ((mentor, "导师.db"), (company, "公司.db"), (flow, "督办.db"), (clerk, "督办.db")):
        monkeypatch.setattr(mod, "DB_PATH", tmp_path / name)
    monkeypatch.setattr(flow, "COMPANY_DB", tmp_path / "公司.db")
    monkeypatch.setattr(flow, "_memo", (0.0, {})), monkeypatch.setattr(flow, "SESSIONS", tmp_path / "会话")
    monkeypatch.setattr(flow.rounds, "load", dict)  # 没开每 5 小时一轮的
    monkeypatch.setattr(board, "low_water", lambda: 0), monkeypatch.setattr(flow, "LLM", lambda **k: 1 / 0)
    x = World(b, monkeypatch, tmp_path)
    yield x
    x.adb.close(), x.cases.close(), x.co.close()


def run(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", ["flow.py", *map(str, args)])
    flow.main()
    return capsys.readouterr().out


# ------------------------------------------------------------------ 每种卡点都能自己发现

def test_he_said_start_but_no_window_came(w, monkeypatch, capsys):
    w.job("McKinstry", board.MANUAL, 11, reason="提交时出现人机验证（不会自动处理）"), w.job("Netflix", board.MANUAL, 60, reason="等你来填：提交前有人机验证"), w.job("Essay", board.MANUAL, 60, reason="要写求职信")
    w.job("Later", board.MANUAL, 60, ats="jobvite", reason="人机验证")
    w.busy()
    assert w.found() == []  # 他说了先不弹：攒着不算卡
    assert "先不弹" in run(monkeypatch, capsys, "window", "off") and w.found() == []
    run(monkeypatch, capsys, "window", "on")
    notes = flow.Notes()
    old = lambda m: notes.conn.execute("UPDATE did SET at = ? WHERE what = 'window on'", (at(m),)) and notes.conn.execute("UPDATE did SET at = ? WHERE what = 'window off'", (at(30),))  # noqa: E731
    old(0.3)
    assert w.found() == []
    old(4), run(monkeypatch, capsys, "pause", "Jobvite", "一直", "他要以后研究")
    (f,) = w.found()
    assert f["key"] == "没人开窗口" and f["level"] == 3 and f["size"] == 2 and "他说开始" not in f["text"] and "用户说开始已经 4 分钟" in f["text"] and "Essay" not in f["note"] and "Later" not in f["note"]
    w.b.conn.execute("INSERT INTO log (job_id, at, who, old, new, reason) VALUES ('x', ?, '投递', '需手动投', '新找到', '打开窗口，由本人点人机验证')", (at(0.2),))
    assert w.found() == []  # 正一家一家开着
    notes.conn.execute("DELETE FROM did"), notes.close()


def test_a_system_on_hold_is_not_stuck(w, monkeypatch, capsys):
    """Workday 今晚先停：没试填的不算空转，没投成的、挡住几家的也不算。公司自己的网址跳到 Workday 的一样。"""
    ids = [w.job("Direct", ats="workday"), w.job("Failed", board.FAILED, 60, ats="workday"), w.job("Through", trial="12-23 19:41 试填没完成")]
    w.job("Queued", board.QUEUED, 60, ats="workday")
    w.tried(ids[1], 15, "failed", "Workday 页面上找不到 Apply 按钮"), w.tried(ids[2], 15, "failed", "Workday 页面上找不到 Apply 按钮")
    w.adb.conn.execute("UPDATE attempts SET final_url = 'https://x.wd1.myworkdayjobs.com/a'"), w.adb.commit()
    assert {f["key"][:3] for f in w.found()} == {"没人投", "空转", "没投成", "同一个"}
    assert "以前不算卡着" in run(monkeypatch, capsys, "pause", "workday", (datetime.now() + timedelta(minutes=2)).strftime("%H:%M"), "访问太多") and w.found() == []
    notes = flow.Notes()
    notes.conn.execute("UPDATE pause SET until = ?", (at(1),)), notes.close()
    assert len(w.found()) == 4  # 到点了，照常盯
    run(monkeypatch, capsys, "pause", "workday", "一直", "x"), run(monkeypatch, capsys, "resume", "workday")
    assert len(w.found()) == 4


def test_a_window_is_open_but_he_may_not_know(w):
    w.ps = [WINDOW]
    jid = w.job("Port Authority", board.APPLYING, 3)
    w.job("Netflix", board.MANUAL, 60, reason="人机验证")
    w.tried(jid, 0.3, "submitting", mode="submit")
    assert w.found() == []  # 刚点提交，正常
    w.adb.conn.execute("UPDATE attempts SET at = ?", (at(2.5),)), w.adb.commit()
    (f,) = w.found()
    assert f["key"] == "窗口在等他" and "Port Authority 的窗口开着" in f["text"] and f["level"] == 3
    w.adb.conn.execute("DELETE FROM attempts"), w.adb.commit()
    w.b.conn.execute("UPDATE jobs SET status_at = ? WHERE id = ?", (at(5), jid))
    assert w.found()[0]["key"] == "窗口在等他"  # 还没到点提交：在等他打勾


def test_an_empty_account_is_the_only_thing_to_say(w):
    """余额 20:18 用完，督办报的是“没有人投”，没说为什么。"""
    w.job("Lyft", board.QUEUED, 12)
    note = config.DATA_DIR / "llm_no_credit"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(at(4), encoding="utf-8")
    try:
        (f,) = w.found()
        assert f["key"] == "余额用完" and f["level"] == 3 and "充值" in f["note"] and "大模型" in manager.auto_block(w.b, manager.load_plan())
    finally:
        note.unlink()
    assert w.found()[0]["key"] == "没人投" and manager.auto_block(w.b, manager.load_plan()) == ""


def test_a_long_queue_is_reported_with_how_long_it_takes(w):
    for k in range(5):
        w.job(f"C{k}", board.QUEUED, 9)
    w.job("Now", board.APPLYING, 1)
    w.ps = [SUBMITTER]
    (f,) = w.found()
    assert f["key"] == "排队太长" and f["size"] == 5 and "投递一次只投一份" in f["note"]


def test_a_round_that_is_moving_is_not_a_long_queue(w, monkeypatch):
    """第一轮自动投一次排上几十家，正常在投，督办却每几分钟叫一次。"""
    for k in range(5):
        w.job(f"C{k}", board.QUEUED, 9)
    w.job("Now", board.APPLYING, 1), w.passed("Lyft", 60)
    w.ps = [SUBMITTER]
    on = {"next": time.time() + 3600}
    monkeypatch.setattr(flow.rounds, "load", lambda: on)
    assert [f["key"] for f in w.found()] == ["排队太长"]  # 半小时一份都没投，照样报
    for name in ("Done", "Done2"):
        w.b.move(w.job(name, board.APPLYING, 3), board.DONE, "投递 agent")
    assert w.found() == []
    w.b.conn.execute("DELETE FROM jobs WHERE company = 'Now'"), w.b.conn.execute("UPDATE log SET at = ?", (at(9),))
    assert [f["key"] for f in w.found()] == ["没人投"]  # 一轮投到一半断了
    on["done"] = time.time() - 60
    assert w.found() == []  # 投完以后才放进来的，等下一轮
    on["next"] = time.time() - 3600  # 过了点还没开始
    assert {f["key"] for f in w.found()} == {"没人投", "排队太长", "没排上"}


def test_he_is_not_told_to_click_without_a_window(w):
    n = w.cases.conn.execute("INSERT INTO cases (key, title, status, ask, opened, changed) VALUES ('k', 't', ?, '请手动完成这三个岗位的人机验证', ?, ?)", (mentor.USER, at(1), at(1))).lastrowid
    (f,) = w.found()
    assert f["key"] == "叫他点却没窗口" and f["level"] == 3
    w.cases.update(n, ask="你最早哪天能开始？")
    assert w.found() == []


def test_the_mentor_does_not_send_him_clicking(w):
    """导师的结论里要用户动手的，先交给 CEO，不直接放到他页面上。"""
    n = case(w, "人机验证", mentor.NEW, 1)
    mentor.conclude(w.cases, n, {"kind": "本人", "cause": "要人机验证", "ask": "请手动完成三个岗位的人机验证", "message": "请本人点一下"})
    assert w.cases.get(n)["status"] == mentor.TALKING and w.found() == []


def test_the_page_says_applying_but_nothing_runs(w):
    w.job("Lyft", board.APPLYING, 1)
    w.ps = [(5, 1.0, "/bin/zsh -c python 找岗位/apply_jobs.py --submit"), (6, 1.0, "/x/python 找岗位/mentor.py review")]  # 外壳里写着这几个字，不算
    (f,) = w.found()
    assert f["text"] == "页面写着正在投 Lyft，其实没有程序在投" and f["level"] == 3
    w.ps = [SUBMITTER]
    assert w.found() == []


def test_the_numbers_on_the_page_do_not_move(w):
    w.job("New"), w.tried("别的岗位", 9, "dry_run")
    w.ps = w.hold_by = [(7, 12.0, "/x/python 找岗位/manager.py rehearse")]
    w.hold = [7]
    (f,) = w.found()
    assert f["text"] == "有程序占着投递的位置 9 分钟，却没有在填任何一份" and f["level"] == 3
    w.run("Big", "填", 20, 100, 读表单=9)
    (f,) = w.found()
    assert f["text"] == "页面上的数字 9 分钟没动过" and "Big 停在「填」20 秒" in f["note"]
    w.busy()
    assert w.found() == []


def test_he_said_something_and_nobody_answered(w):
    w.busy()
    say = lambda who, m, seen: w.co.conn.execute("INSERT INTO mail (at, who, text, seen) VALUES (?, ?, '为什么没有窗口', ?)", (at(m), who, seen))  # noqa: E731
    say("你", 0.5, 0)
    assert w.found() == []
    w.co.conn.execute("UPDATE mail SET at = ?", (at(2),))
    (f,) = w.found()
    assert f["text"] == "用户留了 1 句话，2 分钟没有人看" and f["level"] == 3
    w.co.conn.execute("UPDATE mail SET seen = 1")
    assert w.found() == []
    w.co.conn.execute("UPDATE mail SET at = ?", (at(6),))
    assert "CEO 6 分钟没有回" in w.found()[0]["text"]
    say("CEO", 1, 1)
    assert w.found() == []
    w.co.beat()
    assert w.found() == []
    w.co.conn.execute("UPDATE beat SET at = ?", (time.time() - 300,))
    assert w.found()[0]["text"] == "页面写着“CEO 现在没在听”，已经 5 分钟"


def test_old_words_stay_on_the_page(w):
    w.busy()
    w.co.ask("最早哪天能开始？"), w.co.report("填表", "填表一组：正在修 Dayforce"), w.co.report("注册", "注册一组：UKG 做完了")
    assert w.found() == []
    w.co.conn.execute("UPDATE asks SET at = ?", (at(70),)), w.co.conn.execute("UPDATE reports SET at = ?", (at(44),))
    got = {f["key"]: f for f in w.found()}
    assert set(got) == {"问题挂着", "汇报太旧"} and "最早哪天" in got["问题挂着"]["note"] and "填表一组" in got["汇报太旧"]["note"] and "注册一组" not in got["汇报太旧"]["note"] and got["汇报太旧"]["level"] == 1


def test_the_page_runs_an_old_program(w, monkeypatch, tmp_path):
    w.busy()
    monkeypatch.setattr(flow, "HERE", tmp_path)
    for name in flow.PAGE:
        (tmp_path / f"{name}.py").write_text(""), os.utime(tmp_path / f"{name}.py", (time.time() - 3600,) * 2)
    w.ps = [(3, 20.0, "/x/Python -B 找岗位/board.py serve")]
    assert w.found() == []
    os.utime(tmp_path / "company.py", (time.time() - 60,) * 2)
    assert w.found() == []  # 刚改的，给他时间重开
    os.utime(tmp_path / "company.py", (time.time() - 300,) * 2)
    assert w.found()[0]["text"] == "作战室还在用旧程序，5 分钟前改的，用户还看不到"


def page(**cols):
    return {"done": 0, "block": "", "next": [], "untried": [], "sent": [], "fell": [], "hand": [], "groups": [], "heads": {}, "chat": [], **cols}


def on(*names, note=""):
    return [{"text": f"{n} — Data Intern", "note": note, "link": f"https://boards.example/{n}"} for n in names]


def look_at(w, notes, later=0.0, **cols):
    """督办看到页面是这样的。later：几分钟以后再看。"""
    with flow.closing(flow.ReadBoard()) as r:
        x = flow.Look(r, datetime.now() + timedelta(minutes=later))
        return [f for rule in flow.ON_PAGE for f in rule(x, notes, page(**cols))]


def test_a_job_vanishes_from_the_list(w):
    notes = flow.Notes()
    a, _ = w.job("Acme", url="https://boards.example/Acme"), w.job("Beta", url="https://boards.example/Beta")
    assert look_at(w, notes, untried=on("Acme", "Beta", "Gone", "Told"), next=on("Sent")) == []
    w.tried(a, 0, "blocked", "页面上没有找到申请表")
    left = {"untried": on("Beta"), "sent": on("Sent"), "done": 1, "groups": [{"items": [{"who": "Told、别家"}]}], "heads": {"督办": "Acme"}}
    assert look_at(w, notes, **left) == []  # 刚不见，可能马上出现在别处
    (f,) = look_at(w, notes, 2, **left)
    assert f["text"] == "2 个岗位从名单上不见了，页面没写去哪了" and "Acme（试填没过：" in f["note"] and "Gone（总表里也没有了）" in f["note"] and "Told" not in f["note"]
    assert look_at(w, notes, 3, **{**left, "fell": on("Acme"), "untried": on("Beta", "Gone")}) == []
    notes.close()


def test_two_places_on_the_page_disagree(w):
    notes = flow.Notes()
    w.job("Semi", board.MANUAL, url="https://boards.example/Semi"), w.job("Work", ats="workday", url="https://boards.example/Work")
    odd = {"done": 1, "sent": on("Lyft", "Semi"), "fell": on("Semi"), "next": on("Goaly"), "hand": on("Goaly", "Semi"), "untried": on("Work")}
    assert look_at(w, notes, **odd) == []  # 正好赶上一份在换地方
    (f,) = look_at(w, notes, 1, **odd)
    assert f["size"] == 3 and f["level"] == 2 and "今天投成功 1 个，下面名单列了 2 个，多出来的是 Semi，其实没投成" in f["note"] and "Goaly 同时写着会自动投和只能自己投" in f["note"]
    notes.conn.execute("INSERT INTO pause VALUES ('workday', '', 'x')")
    look_at(w, notes, 1, **odd)
    assert "Work写着马上要做，其实说好先停着" in look_at(w, notes, 2, **odd)[0]["note"]
    again = {"done": 1, "sent": on("Lyft"), "next": on("Lyft")}
    look_at(w, notes, 3, **again)
    assert [f["level"] for f in look_at(w, notes, 4, **again) if f["key"] == "页面对不上"] == [3]  # 会重投的
    fine = {"done": 1, "sent": on("Lyft") + on("Odd", note="20:01 · 没看到确认页面，在查邮箱，不会重投"), "fell": on("Semi"), "hand": on("Semi"), "next": on("Goaly")}
    assert not [f for m in (5, 6) for f in look_at(w, notes, m, **fine) if f["key"] == "页面对不上"]
    notes.close()


def test_the_page_keeps_saying_it_is_stopped(w):
    notes = flow.Notes()
    assert look_at(w, notes, block="最近 3 份没投成") == [] and look_at(w, notes, 2, block="最近 3 份没投成") == []
    assert look_at(w, notes, 4, block="最近 3 份没投成")[0]["text"] == "页面一直写着自动投停着，4 分钟了"
    assert look_at(w, notes, 5) == [] and look_at(w, notes, 6, block="最近 3 份没投成") == []
    notes.close()


def test_queued_but_nobody_applies(w):
    w.job("Lyft", board.QUEUED, 12)
    w.tried("别的岗位", 0, "dry_run")  # 试填一直在跑，不等于有人投
    w.tried("刚投完的", 6, "submitted", mode="submit")
    (f,) = w.found()
    assert f["key"] == "没人投" and "1 份已经排上，6 分钟没有人投" == f["text"] and "没有投递在跑" in f["note"]
    w.ps = [(7, 14.0, "/x/python /tmp/retry.py a b")]
    w.hold = [7]
    assert "被一批试填占着，已经 14 分钟" in w.found()[0]["note"]
    w.job("Beli", board.APPLYING, 1)
    w.ps, w.hold = [SUBMITTER], [1]
    assert w.found() == []  # 前面那份正在投，轮到它只是时间问题


def test_passed_but_nobody_queues_it(w):
    w.passed("Lyft", 14), w.passed("Fresh", 0.2)
    w.busy()
    (f,) = w.found()
    assert f["key"] == "没排上" and f["size"] == 1 and "Lyft；最久的等了 14 分钟" in f["note"]
    w.b.conn.execute("UPDATE jobs SET reason = '后台提交弹验证，没有提交；改用正常 Chrome 窗口投' WHERE company = 'Lyft'")
    assert w.found() == []  # 攒着等用户说开始，不是没人排
    notes = flow.Notes()
    notes.conn.execute("INSERT INTO did VALUES ('window on', ?)", (at(2),))
    assert "1 份等他点" in w.found()[0]["text"] and "Lyft" in w.found()[0]["note"]
    notes.conn.execute("DELETE FROM did"), notes.close(), w.b.conn.execute("UPDATE jobs SET reason = ''")
    w.job("Odd", board.UNSURE, 1)
    assert "自动投停着" not in w.found()[0]["note"]  # 一份没确认的放一边，别的接着投
    w.job("Odd2", board.UNSURE, 1), w.job("Odd3", board.UNSURE, 1)
    assert "自动投停着：有 3 个没确认的" in w.found()[0]["note"]


def test_an_application_without_a_result(w):
    w.ps = [SUBMITTER]
    w.job("Beli", board.APPLYING, 1.5)
    assert w.found() == []
    jid = w.job("Lyft", board.APPLYING, 9)
    (f,) = w.found()
    assert f["key"] == f"投递中:{jid}" and "Lyft 投了 9 分钟还没有结果" == f["text"]


def test_a_step_that_does_not_move(w):
    """用户自己填一份两分钟，30 秒没动静就要说停在哪。"""
    w.busy()
    w.run("Acme", "读表单", 20, 40)
    assert w.found() == [] and "停在" not in flow.now()["doing"]
    w.run("Acme", "读表单", 28, 41), w.run("Beta", "登录", 34, 50, 读表单=9, 打开网页=5)
    for k in range(3):
        w.run(f"Done{k}", "", 0, 200 + k, done=True, 读表单=8, 登录=30)
    flow._memo = (0.0, {})
    assert w.found() == []  # 大模型平常就要 30 秒，34 秒还不算；作战室那格先写出来
    assert flow.now()["doing"] == "Beta 停在「登录」34 秒（平常 30 秒）"
    w.run("Gamma", "读表单", 35, 45, 打开网页=6)
    assert w.found() == []  # 作战室上写着，还不叫醒 CEO
    w.run("Gamma", "读表单", 95, 105, 打开网页=6)
    (f,) = w.found()
    assert f["key"] == "停在:读表单" and f["text"] == "Gamma 试填停在「读表单」1 分 35 秒（平常 8 秒）" and "打开网页 6 秒" in f["note"] and f["level"] == 2
    w.run("Slow", "填", 5, 250, 登录=60)
    assert "Slow 试填了 4 分 10 秒还没填完，现在停在「填」5 秒" in w.found("一份太久")[0]["text"]
    w.run("Him", "等本人点", 90, 100), w.run("Code", "等验证码", 50, 90)  # 验证码最多等 1 分钟
    assert len(w.found()) == 2  # 在等用户点的，窗口那条管


def test_an_application_tells_which_step_it_is_on(w):
    jid = w.job("Interstates", board.APPLYING, 4)
    w.run("Interstates", "提交前核对", 128, 240, clerk.SUBMIT, jid, 读表单=52)
    (f,) = w.found()  # 同一份只报一次
    assert f["text"] == "Interstates 投了 4 分钟还没有结果，停在「提交前核对」2 分 8 秒（平常 5 秒）" and "读表单 52 秒" in f["note"] and f["level"] == 3


def test_work_waits_for_the_checker(w, monkeypatch, capsys):
    """注册二组送检，等了 13 分钟才有结论，是用户先看到的。"""
    def co(*args):
        monkeypatch.setattr("sys.argv", ["company.py", *args])
        company.main()
        return capsys.readouterr().out
    w.busy()
    assert "1 号" in co("submit", "注册", "UKG", "--team", "注册二组") and "1 号" in co("submit", "注册", "ukg") and "2 号" in co("submit", "填表", "Lever", "--team", "填表一组")
    assert w.found() == [] and "还没有人接手" in co("sends")
    w.co.conn.execute("UPDATE sends SET at = ? WHERE n = 1", (at(2),)), w.co.report("质检", "质检部：在验 Lever")
    w.team("质检部", 1, call("验 Lever"))
    (f,) = w.found()
    assert f["text"] == "注册二组送检 UKG，2 分钟没有质检接手" and f["level"] == 3 and "质检部正在干活" in f["note"] and "在验 Lever" in f["note"]
    assert "记下了" in co("take", "1", "质检二组") and w.found() == [] and "质检二组" in co("sends")
    w.co.conn.execute("UPDATE sends SET taken = ? WHERE n = 1", (at(21),))
    assert w.found()[0]["text"] == "质检二组接手 UKG 21 分钟了，还没有结论"
    assert "还等着验收的：2 号 填表 · Lever" in co("check", "注册", "UKG（Casey's）", "退回", "登不进去") and w.found() == []  # 有了结论就自动销掉
    assert "没有这个" in co("take", "1") and "3 号" in co("submit", "注册", "UKG")  # 退回以后改好再送，是新的一次


def call(what, command="python x.py", n="t1"):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": "x"}, {"type": "tool_use", "id": n, "name": "Bash", "input": {"command": command, "description": what}}]}}


def test_a_team_that_went_quiet(w):
    result, words = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}}, {"type": "assistant", "message": {"content": [{"type": "text", "text": "好了"}]}}
    w.busy()
    w.team("注册一组", 2, call("a")), w.team("作战室组", 30, words, finished=True), w.team("上午的组", 400, call("a")), w.team("填表三组", 35, call("a"), result)  # 老板叫关掉的组，不报
    assert w.found() == []
    w.team("注册一组", 9, call("重跑全部测试", "cat > a.py <<'E'\nwhile 1:\n  do(); sleep 99\nE\npython a.py")), w.team("质检二组", 5, call("Ask the checker", "until [ -f ok ]; do sleep 5; done"))
    w.team("填表组", 6, call("a"), result), w.team("提速组", 7, call("a"), result, words), w.team("叫回来的组", 8, words, call("再验一次"), finished=True)
    w.team("合并组", 9, call("Then wait for the merge to finish", "python merge.py"))
    assert not any("长命令" in f["text"] for f in w.found())  # 跑全部测试要几分钟
    w.team("注册一组", 12, call("重跑全部测试", "cat > a.py <<'E'\nwhile 1:\n  do(); sleep 99\nE\npython a.py")), w.team("叫回来的组", 11, words, call("再验一次"), finished=True)
    got = {f["text"]: f["note"] for f in w.found()}
    assert set(got) == {"合并组 9 分钟没有动静，在干等", "注册一组 12 分钟没有动静，在跑一条长命令", "质检二组 5 分钟没有动静，在干等", "填表组 6 分钟没有动静，大模型还没有回话", "提速组 7 分钟没有动静，说完话停着，在等别人", "叫回来的组 11 分钟没有动静，在跑一条长命令"}
    assert "最后在做：“重跑全部测试”" in got["注册一组 12 分钟没有动静，在跑一条长命令"] and "派给它的是：修好 UKG" in got["提速组 7 分钟没有动静，说完话停着，在等别人"]


def test_slow_but_moving_is_one_thing(w):
    """每一步都在往前走、只是整份慢：每投一份都这样，不能每份都叫一次 CEO。"""
    w.ps = [SUBMITTER]
    notes = flow.Notes()
    for k, name in enumerate(("Celonis", "Lyft")):
        jid = w.job(name, board.APPLYING, 2.5)
        w.run(name, "等验证码", 8, 250, clerk.SUBMIT, jid, 填=58, 读表单=55)
        (f,) = w.found()
        assert f["key"] == "一份太久" and f["level"] == 2 and "填 58 秒，读表单 55 秒" in f["note"] and notes.keep([f]) == ([1] if k == 0 else [])
        w.b.conn.execute("DELETE FROM jobs"), clerk.connect().execute("DELETE FROM runs")
    notes.close()


def test_nobody_is_hurried_while_the_teams_are_paused(w):
    """额度只剩 4%，各组停着等重置，督办还在催质检，每催一次又花额度。"""
    w.busy(), w.co.send("注册", "UKG", "注册二组")
    w.co.conn.execute("UPDATE sends SET at = ?", (at(30),))
    assert len(w.found()) == 1
    w.co.pause("额度快用完了", (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds"))
    assert w.found() == []
    w.co.pause("额度快用完了", at(1))
    assert len(w.found()) == 1


def test_nobody_checks_whether_it_went_through(w):
    w.job("Crusoe", board.UNSURE, 2), w.busy()
    assert w.found() == []
    w.b.conn.execute("UPDATE jobs SET status_at = ?", (at(8),)), w.passed("Lyft", 0.2)
    (f,) = w.found()
    assert f["key"] == "没确认" and f["level"] == 3 and "8 分钟没有人查" in f["text"] and "后面还有 1 份等着" in f["note"]


def test_between_rounds_nobody_has_to_be_filling(w, monkeypatch):
    w.job("New"), w.tried("别的岗位", 8, "dry_run")
    assert w.found("空转")
    monkeypatch.setattr(flow.rounds, "load", lambda: {"next": time.time() + 3600})
    assert not w.found("空转")


def test_the_whole_company_is_idle(w):
    w.job("New"), w.tried("别的岗位", 8, "dry_run")
    (f,) = w.found()
    assert f["key"] == "空转" and "1 家可以试填，8 分钟没有一份在填" in f["text"]
    w.ps = [(7, 1.0, "/x/python 找岗位/manager.py rehearse")]
    w.hold = [7]
    assert w.found() == []


def test_enough_for_today_is_not_stuck(w, monkeypatch):
    w.job("New"), w.tried("别的岗位", 8, "dry_run")
    monkeypatch.setattr(type(w.b), "submitted_today", lambda self: PLAN["每天投几个"] - 1)
    assert [f["key"] for f in w.found()] == ["空转"]
    monkeypatch.setattr(type(w.b), "submitted_today", lambda self: PLAN["每天投几个"])
    assert w.found() == []


def test_a_failure_nobody_picks_up(w):
    jid = w.job("Lyft", board.FAILED, 16)
    w.busy()
    assert w.found()[0]["key"] == "没投成" and "放了 16 分钟" in w.found()[0]["note"]
    w.tried(jid, 2, "dry_run")
    assert w.found() == []  # 已经重新试填过了


def test_one_cause_blocks_several_companies(w):
    """签名日期填成明天，每家的题目写法都不一样。"""
    head = "提交前总核对没通过，没有提交："
    for name, label in (("OpusClip", "Date"), ("BioMarin", "Today's Date"), ("Lyft", "I certify that the facts")):
        w.tried(w.job(name, trial="12-23 19:41 试填没完成"), 3, "failed", f"{head}{label}：页面上是「12/24/2026」，应为「2026-12-23」；{label}：页面上是「12/24/2026」，应为「2026-12-23」")
    w.tried(w.job("Solo", trial="12-23 19:41 试填没完成"), 3, "failed", f"{head}Degree：页面上是「BA」，应为「MS」")
    (f,) = w.found()
    assert f["size"] == 3 and "日期填成了别的日子" in f["text"] and f["note"].endswith("先修它")
    ids = [w.job(n, trial="12-23 19:41 试填没完成") for n in ("Pennon", "Dynasty")]
    for jid in ids:
        w.tried(jid, 2, "blocked", "有必填题答不了：Zip Code；Reason for Leaving")
    w.cases.conn.execute("INSERT INTO cases (key, title, status, jobs, opened, changed, plain_title) VALUES ('题：reasonforleaving＋题：zipcode', 'x', ?, ?, ?, ?, '离职原因没答上')", (mentor.WORKING, json.dumps(ids), at(60), at(50)))
    f = w.found("同一个原因:导师")
    assert len(f) == 1 and "2 家：离职原因没答上" in f[0]["text"] and f[0]["key"] == "同一个原因:导师1"  # 两道题是同一个问题，只报一次
    w.cases.update(1, status=mentor.PARKED)
    assert w.found("同一个原因:导师") == []


def test_his_answer_is_not_used(w):
    jid = w.job("Viking Forest Products", trial="12-23 19:41 试填没完成")
    w.tried(jid, 40, "blocked", "有必填题答不了：Status"), w.busy()
    n = w.co.ask("Viking 问你的工作身份，选哪个？")
    assert w.co.said(w.cases, f"ceo:{n}", "F-1")
    assert w.found() == []  # 刚答
    w.co.conn.execute("UPDATE mail SET at = ?, seen = 1", (at(12),)), w.co.note("CEO", "收到")
    (f,) = w.found()
    assert f["key"] == "答了没用上" and "Viking Forest Products；最久的过了 12 分钟" in f["note"]
    w.tried(jid, 3, "dry_run")
    assert w.found() == []


def case(w, key, status, minutes, jobs=(), **cols):
    cols = {"key": key, "title": key, "status": status, "jobs": json.dumps(list(jobs)), "opened": at(minutes), "changed": at(minutes), **cols}
    return w.cases.conn.execute(f"INSERT INTO cases ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values())).lastrowid


def test_the_mentor_is_asked_and_answered(w):
    w.busy()
    case(w, "题：a", mentor.NEW, 2), case(w, "题：b", mentor.NEW, 14)
    (f,) = w.found()
    assert f["key"] == "导师没看" and f["size"] == 1 and "2 号" in f["note"]
    w.ps = [(9, 1.0, "/x/python -B 找岗位/mentor.py review")]
    assert w.found() == []  # 正在看
    n = case(w, "题：c", mentor.TALKING, 30, plain_title="离职原因没答上")
    w.cases.say(n, mentor.MENTOR, "照这样改")
    assert w.found() == []
    w.cases.conn.execute("UPDATE talk SET at = ?", (at(13),))
    (f,) = w.found()
    assert f["key"] == "没回导师" and f"{n} 号离职原因没答上" in f["note"]
    w.cases.say(n, mentor.CLAUDE, "同意")
    assert w.found() == []


def test_a_company_that_runs_normally_is_left_alone(w, monkeypatch):
    """平常运转的一天：一份在投，几份在排，各组在干活，用户刚说过话。一条都不报，页面上那几条也不报。"""
    w.ps, w.hold = [SUBMITTER, (3, 0.1, "/x/python 找岗位/board.py serve")], [1]
    now = w.job("Now", board.APPLYING, 1)
    w.job("Next", board.QUEUED, 1.5), w.job("Done", board.DONE, 60), w.job("Untried"), w.passed("Fresh", 0.2), w.job("Just failed", board.FAILED, 2)
    w.run("Now", "读表单", 12, 60, clerk.SUBMIT, now, 打开网页=5), w.run("Trial", "大模型想答案", 9, 80)
    w.co.report("填表", "正在修 Dayforce"), w.co.ask("最早哪天能开始？"), w.co.send("注册", "UKG", "注册二组"), w.co.beat()
    w.co.note("你", "今天投了几个"), w.co.note("CEO", "3 个")
    w.team("注册一组", 1, call("跑测试")), w.team("作战室组", 50, call("a"), {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}}, {"type": "assistant", "message": {"content": [{"type": "text", "text": "做完了"}]}}, finished=True)
    assert w.found() == []
    notes = flow.Notes()
    monkeypatch.setattr(flow, "room_page", lambda: ("", page(done=1, sent=on("Done"), next=on("Next", "Fresh"), untried=on("Untried"), hand=on("Essay"))))
    assert [flow.look(notes) for _ in range(3)] == [[], [], []]
    notes.close()


# ------------------------------------------------------------------ 每一步花多久；改完真的快了没有

def test_a_slow_step_is_followed_until_the_new_numbers_say_so(w):
    """某个系统每份都慢在同一步：报一次；CEO 说改好了，拿之后新做的来量，没快就再报，快了才算好。"""
    w.busy()
    for k in range(2):
        w.run(f"A{k}", "", 0, 900 + k, done=True, 读表单=50, 填=30)
    w.run("Est", "", 0, 950, done=True, 读表单=9, 填=300), w.run("Fast", "", 0, 960, clerk.SUBMIT, done=True, 上传简历=12, 填=39, 大模型想答案=19)
    assert w.found() == []  # 真的量出来的才两份，不下结论
    w.run("A3", "", 0, 903, done=True, 读表单=54, 填=30)
    notes, now = flow.Notes(), datetime.now()
    (f,) = w.found()
    assert f["key"] == "慢:greenhouse:读表单" and f["level"] == 1 and f["text"] == "Greenhouse 每份光「读表单」就要 50 秒" and "正常 20 秒以内" in f["note"]
    assert notes.keep([f], now) == [1] and notes.ceo(1, flow.FIXED, "不再一屏一屏拉")
    notes.conn.execute("UPDATE stuck SET changed = ?", (at(10),))
    later = now + timedelta(minutes=60)
    assert "wait" in w.found()[0] and notes.keep(w.found(), later) == [] and notes.rows()[0]["status"] == flow.FIXED and flow.now()["stuck"] == []  # 等新的来验证
    for k in range(3):
        w.run(f"B{k}", "", 0, 500 + k, done=True, 读表单=45, 填=30)
    assert notes.keep(w.found(), later) == [1] and "改完还是要 45 秒，改之前是 50 秒" in notes.rows()[0]["text"]
    notes.ceo(1, flow.FIXED, "这回真改了"), notes.conn.execute("UPDATE stuck SET changed = ?", (at(5),))
    for k in range(3):
        w.run(f"C{k}", "", 0, 200 + k, done=True, 读表单=8, 填=30)
    assert notes.keep(w.found(), later) == [] and notes.rows()[0]["status"] == flow.GONE and "每份从 45 秒降到 8 秒" in notes.line(notes.rows()[0])
    notes.close()


def test_every_step_has_its_time(w, monkeypatch, capsys):
    """算得出来的给中位数、最慢的、正等着的；没有记录的老实说没有。"""
    log = lambda jid, m, old, new, reason="": w.b.conn.execute("INSERT INTO log (job_id, at, who, old, new, reason) VALUES (?, ?, 'x', ?, ?, ?)", (jid, at(m), old, new, reason))  # noqa: E731
    for name, start in (("Fast", 40), ("Slow", 50)):
        jid = w.job(name, board.DONE, 200)
        w.tried(jid, 60, "dry_run"), log(jid, start, board.NEW, board.QUEUED), log(jid, 38, board.QUEUED, board.APPLYING), log(jid, 36, board.APPLYING, board.DONE)
    w.job("Waits", board.QUEUED, 7), w.job("New"), w.run("Trial", "", 0, 300, done=True, 读表单=50, 填=40)
    row = {s["name"]: s for s in flow.now()["steps"]}
    assert row["排上 → 开始投"] == {"name": "排上 → 开始投", "typical": "7 分钟", "waiting": 1, "note": "最慢：Slow 12 分钟；等得最久的：Waits 7 分钟"}
    assert row["试填通过 → 排上"]["typical"] == "15 分钟" and row["找到 → 开始填"]["typical"] == "2 小时 20 分钟" and row["找到 → 开始填"]["waiting"] == 1
    assert row["试填一份"]["typical"] == "1 分 30 秒" and "读表单、填" in row["试填一份"]["note"] and row["找到 → 配好简历"]["typical"] == "没有记录" and row["投一份"]["typical"] == "还没有过"
    assert flow.now()["number"] == "从排上到投出去，中位 9 分钟"
    new = w.job("Tagged", minutes=30)
    log(new, 20, board.NEW, board.NEW, flow.TAGGED)
    out = run(monkeypatch, capsys, "steps")
    assert "找到 → 配好简历：10 分钟（1 份）" in out and "排上 → 开始投：7 分钟（2 份）；正等着 1 个，最久 7 分钟" in out and "最慢：Slow 12 分钟，Fast 2 分钟" in out  # 只记时间的那条，不影响别的步骤


def test_not_enough_jobs_and_nobody_is_looking(w, monkeypatch, tmp_path):
    w.job("Only"), w.busy()
    monkeypatch.setattr(board, "low_water", lambda: 100), monkeypatch.setattr(board, "LOG", tmp_path / "找.log")
    (f,) = w.found()
    assert f["text"] == "能自动投的只剩 1 家，低于 100 家，没有人在找"
    w.ps = [(4, 1.0, "/x/python -B 找岗位/manager.py refill")]
    assert w.found() == []
    w.ps = []
    monkeypatch.setattr(flow, "teams", lambda now: [{"name": "情报组", "task": "上网找新岗位", "mins": 0.1, "path": tmp_path, "finished": False}])
    assert w.found() == []  # 情报组在上网找
    monkeypatch.setattr(flow, "teams", lambda now: [])
    assert len(w.found()) == 1
    board.LOG.write_text("刚找过，找不到更多")
    assert w.found() == []


def test_the_result_is_being_written_down(w):
    """已经提交成功，总表还差几秒没写上，就把 CEO 叫醒了。"""
    w.ps = [SUBMITTER]
    jid = w.job("Faraday", board.APPLYING, 5)
    w.run("Faraday", "等确认页", 290, 300, done=True, mode="submit", jid=jid)
    assert not [f for f in w.found() if f["key"].startswith("投递中")]


def test_the_model_only_puts_the_facts_into_words(w, monkeypatch, capsys):
    class Model:
        said, asked = {}, []

        def __init__(self, **k):
            pass

        def json_chat(self, system, facts, **k):
            self.asked.append(facts)
            time.sleep(self.said.get("slow", 0))
            return self.said
    found, each = [flow.one("没人投", 3, 7, "7 份已经排上，8 分钟没有人投", "没有投递在跑")], [{"name": "投一份", "typical": "1 分 30 秒", "waiting": 7, "note": ""}]
    Model.said = {"biggest": "7 份排着没人投", "why": "没有投递在跑", "do": "马上开始投"}
    assert flow.conclude(found, each, Model()) == "最大的卡点：7 份排着没人投\n为什么：没有投递在跑\n马上做：马上开始投" and "1 分 30 秒" in Model.asked[0]
    Model.said = {"biggest": "7 份排着，已经耽误 45 分钟", "why": "x", "do": "y"}
    assert flow.conclude(found, each, Model()) == ""  # 45 是编的
    Model.said = {"biggest": "7 份排着没人投", "slow": 0.5}
    assert flow.conclude(found, each, Model(), seconds=0.05) == "" and flow.conclude(found, each, lambda: 0) == ""  # 太慢、出错
    monkeypatch.setattr(flow, "EVERY", 0), monkeypatch.setattr(flow, "LLM", Model)
    w.job("Lyft", board.QUEUED, 12), Model.asked.clear()
    Model.said = {"biggest": "没人投", "do": "马上投"}
    assert "没有人投" in run(monkeypatch, capsys, "watch", "--minutes", 1) and not Model.asked  # 急的先叫醒 CEO，不等大模型
    assert "最大的卡点：没人投\n为什么：还不知道，先查" in run(monkeypatch, capsys, "now")
    monkeypatch.setattr(flow, "LLM", lambda **k: 1 / 0)
    assert "没有人投" in run(monkeypatch, capsys, "now")


# ------------------------------------------------------------------ 报给 CEO，追着改

def test_the_same_trouble_is_told_once_until_it_gets_worse_or_old(w):
    notes, now = flow.Notes(), datetime.now()
    f = flow.one("没人投", 2, 2, "2 份没人投", "x")
    keep = lambda m, *found: notes.keep(list(found), now + timedelta(minutes=m))  # noqa: E731
    assert keep(0, f) == [1] and keep(1, f) == [] and keep(2, {**f, "size": 3}) == []
    assert keep(3, {**f, "size": 4}) == [1] and keep(4, {**f, "size": 4, "level": 3}) == [1] and keep(5, {**f, "size": 4, "level": 3}) == []
    assert keep(40, {**f, "size": 4, "level": 3}) == [1]  # 又过了很久还没解决
    assert keep(41) == [] and notes.rows()[0]["status"] == flow.GONE and keep(50, f) == []  # 刚好就又冒出来，不重新报一遍
    assert keep(51) == [] and keep(120, f) == [2]
    notes.close()


def test_he_says_it_is_fixed_and_it_is_checked(w):
    notes, now = flow.Notes(), datetime.now()
    f = flow.one("没人投", 2, 2, "2 份没人投", "x")
    notes.keep([f], now)
    assert notes.ceo(1, flow.FIXED, "开了投递") and not notes.ceo(9, flow.FIXED, "没有这个")
    assert notes.keep([f], now + timedelta(minutes=3)) == [] and notes.keep([f], now + timedelta(minutes=12)) == [1]
    assert "说改好了，过了 12 分钟还在" in notes.line(notes.rows()[0])
    notes.ceo(1, flow.FIXED, "这回真开了")
    assert notes.keep([], now + timedelta(minutes=14)) == [] and "CEO 的办法管用" in notes.line(notes.rows()[0])
    notes.close()


def test_a_new_failure_goes_to_the_mentor_first(w, monkeypatch):
    """CEO 被叫醒的时候，导师的结论已经在里面；导师太慢就先报。"""
    monkeypatch.setattr(flow, "EVERY", 0)
    jid = w.job("Lyft", board.FAILED, 16)
    w.tried(jid, 15, "failed", "必填项填写失败：Zip：Timeout"), w.busy()
    notes = flow.Notes()
    assert flow.watch(notes, 0, nap=0) == [] and flow.watch(notes, 0, nap=0) == []
    assert [c[-1] for c in STARTED] == ["review"] and STARTED[0][-2].endswith("mentor.py")  # 只叫一次
    assert "找岗位" in str(STARTED[0]) and notes.rows()[0]["told"] == ""
    n = case(w, "填：zip", mentor.TALKING, 1, [jid], cause="x", plain_mentor="邮编框要先点一下再填")
    assert flow.watch(notes, 0, nap=0) == [1]
    line = notes.line(notes.rows()[0])
    assert f"导师 {n} 号：邮编框要先点一下再填" in line and line.count("邮编框") == 1
    assert [(s["who"], s["text"]) for s in notes.conn.execute("SELECT * FROM said")] == [("导师", f"导师 {n} 号：邮编框要先点一下再填")] and flow.watch(notes, 0, nap=0) == []
    slow = w.job("Beli", board.FAILED, 16)
    w.tried(slow, 15, "failed", "没见过的错"), w.b.conn.execute("DELETE FROM jobs WHERE id = ?", (jid,)), notes.conn.execute("DELETE FROM stuck")
    assert flow.watch(notes, 0, nap=0) == []
    notes.conn.execute("UPDATE stuck SET opened = ?", (at(flow.HOLD + 1),))
    assert flow.watch(notes, 0, nap=0) == [notes.rows()[0]["n"]] and "导师还没有结论" in notes.rows()[0]["note"]
    notes.close()


def test_the_room_is_pulled_up_once(w, monkeypatch):
    w.busy()
    answers, ran = ["返回 500", "返回 500", ""], []
    monkeypatch.setattr(flow, "room_page", lambda: (why := answers.pop(0), None if why else {"done": 1}))
    monkeypatch.setattr(flow.subprocess, "run", lambda cmd, **k: ran.append(cmd[2:]))
    notes = flow.Notes()
    (f,), page = flow.room(notes, nap=0)
    assert f["level"] == 3 and "返回 500" in f["text"] and "现在能打开了" in f["note"] and ran == [[str(flow.HERE / "company.py"), "open", "--restart"]] and page == {"done": 1}
    answers[:] = ["返回 500", "返回 500"]
    assert "还是不行" in flow.room(notes, nap=0)[0][0]["note"] and len(ran) == 1  # 不反复重开
    answers[:] = ["没有开着", ""]
    assert flow.room(notes, nap=0) == ([], {"done": 1})  # CEO 自己正在重开
    answers[:] = []
    flow.now()  # 作战室自己来问的，不能再去查作战室
    notes.close()


def test_watch_wakes_him_up_once(w, monkeypatch, capsys):
    monkeypatch.setattr(flow, "EVERY", 0), monkeypatch.setattr(flow, "BEAT", 0.01)
    assert flow.now()["doing"] == ""
    w.busy()
    assert "没有新的卡点" in run(monkeypatch, capsys, "watch", "--minutes", 0)
    w.job("Lyft", board.APPLYING, 9)
    w.ps = [SUBMITTER]
    out = run(monkeypatch, capsys, "watch", "--minutes", 1)
    assert "1 号 [急] Lyft 投了 9 分钟还没有结果" in out and "flow.py done" in out
    assert "没有新的卡点" in run(monkeypatch, capsys, "watch", "--minutes", 0)  # 报过了
    assert "1 号" in run(monkeypatch, capsys, "now") and "记下了" in run(monkeypatch, capsys, "reply", 1, "在查") and "CEO：在查" in run(monkeypatch, capsys, "list")
    monkeypatch.setattr(flow, "EVERY", 60), monkeypatch.setattr(flow, "_memo", (0.0, {}))
    n = flow.now()
    assert "现在有 1 处卡着" in n["doing"] and n["stuck"][0]["text"] == "Lyft 投了 9 分钟还没有结果"
    monkeypatch.setattr(flow, "Look", lambda b: 1 / 0), monkeypatch.setattr(flow, "_memo", (0.0, {}))
    assert flow.now() == {"doing": "", "number": "", "stuck": [], "steps": []}


def test_a_broken_rule_is_reported_not_hidden(w, monkeypatch):
    def bad(x):
        raise KeyError("x")
    monkeypatch.setattr(flow, "RULES", (bad, flow.stuck_applying))
    w.ps = [SUBMITTER]
    w.job("Lyft", board.APPLYING, 9)
    assert [f["key"][:4] for f in w.found()] == ["投递中:", "督办自己"] and flow.now()["stuck"][0]["text"].startswith("Lyft")


def test_other_records_are_only_read(w):
    with flow.closing(flow.ReadBoard()) as r, pytest.raises(flow.sqlite3.OperationalError, match="readonly"):
        r.move(w.job("Lyft"), board.QUEUED, "督办")


def test_a_stopped_team_is_not_chased(w):
    """对话被停下，后台组一起停了：不会自己动，也不许自己重开，别一直催 CEO。"""
    w.busy()
    w.team("质检部", 30, call("a"), stopped=True)
    assert w.found() == []
    w.team("提速组", 30, call("a"))
    assert [f["text"][:3] for f in w.found()] == ["提速组"]
