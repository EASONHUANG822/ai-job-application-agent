"""作战室：让老板（本人）一眼看清要不要他出手、大家卡在哪、CEO 和导师各自怎么看；也能在页面上回一句。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/company.py open                          # 打开作战室（服务没开就先开），放在 Orca 右边
    EasonPilot/.venv/bin/python 找岗位/company.py report 填表 "一句大白话"        # 各部门说一声在做什么、卡在哪：情报 / 注册 / 填表 / 质检 / 投递 / 秘书
                                                                              （一个部门有几组人同时做，就用组名开头：“注册一组：……”，各组的都会留着）
    EasonPilot/.venv/bin/python 找岗位/company.py report CEO "一句大白话"         # CEO 自己在做什么，显示在组织图上
    EasonPilot/.venv/bin/python 找岗位/company.py pause "额度用了 88%，留给投递" --until 11:50   # 后台各组先停着，页面上写明为什么、几点接着做；到点自动作废
    EasonPilot/.venv/bin/python 找岗位/company.py check 注册 UKG 通过 "用真网站登录进去了"   # 质检验收：注册或填表，哪个网站系统，通过 / 退回，为什么
    EasonPilot/.venv/bin/python 找岗位/company.py submit 注册 UKG --team 注册二组        # 做完送检：排进送检表。不用找质检的地址，也不用干等，接着做别的
    EasonPilot/.venv/bin/python 找岗位/company.py sends                         # 质检看还有哪些等着验收
    EasonPilot/.venv/bin/python 找岗位/company.py take 3 质检二组                 # 质检接手 3 号；check 的时候自动从送检表里销掉
    EasonPilot/.venv/bin/python 找岗位/company.py ask "问题" --why "为什么问，影响几个岗位" --options "可以|不可以"   # CEO 有事问老板
    EasonPilot/.venv/bin/python 找岗位/company.py asks                          # 问过什么，答了没有
    EasonPilot/.venv/bin/python 找岗位/company.py answered 3 "他的原话"           # 他在对话里已经答了，记下来，页面上不再问
    EasonPilot/.venv/bin/python 找岗位/company.py close 3                       # 不用问了
    EasonPilot/.venv/bin/python 找岗位/company.py wait                          # 等老板在页面上留言，来了就打印出来并退出（CEO 放在后台跑）
    EasonPilot/.venv/bin/python 找岗位/company.py inbox                         # 还没读的留言
    EasonPilot/.venv/bin/python 找岗位/company.py reply 5 "……"                  # CEO 回 5 号留言，显示在页面上

页面是 board.py 的 /room：最上面是组织图，鼠标移到谁身上，下面就显示谁在干什么。有变化一两秒就推过去（/room/live），不用刷新。
各组在做什么直接看它们自己的工作记录；手写的 report 只显示 20 分钟，过了就撤下来。
它只读各处的数据，能写的只有留言和回答：
页面上没有提交按钮：试填通过的由大总管自动投（manager.py auto），留言只记下来，由 CEO 去办。
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

import board
import hearing
import mail_report
import manager
import mentor
import rounds
import scout
from jobagent import config
from jobagent.db import DB

HERE = Path(__file__).resolve().parent
LOCK = HERE / "投递.lock"  # 投递和试填同一时间只能有一个在跑
DB_PATH = HERE / "公司记录.db"  # 部门汇报、CEO 的问题、和老板的留言
# 注册、填表、检验是三拨人，做的人不能自己验收
DESKS = {"情报": "找岗位、查硬性条件、配简历", "注册": "注册账号、登录，走到申请表第一页", "填表": "改程序，把还投不了的网站一类一类打通；真的填和投是投递部", "提速": "让试填和投递能同时跑，不排长队", "质检": "验收注册和填表，提交前总核对，能否决", "投递": "填表、核对两遍、提交，一遍做完；只有它能点提交", "秘书": "读求职邮件、每天汇报"}
# 每个部门是谁在做
STAFF = {"情报": "程序，读 JD 用大模型", "注册": "后台的 Claude", "填表": "另一组后台的 Claude", "提速": "后台的 Claude", "质检": "两种人：每份申请提交前的核对，一直都在，不过就不交；检查程序改得对不对的两个后台组，停了也不影响前一种", "投递": "这台电脑上的程序，不是哪个聊天；每次 Claude 额度重置自动开始一轮", "秘书": "“邮件汇报”对话"}
# 分了几组的部门，和每组管什么。
TEAMS = {"注册": {"一组": "新网站的注册和登录"},
         "填表": {"一组": "改程序，修填错的、答不了的题；不负责投", "二组": "改程序，打通 Avature 这类网站；不负责投"},
         "质检": {"一组": "查填表，边投边抽查", "二组": "查新打通的网站"}}
# 图上的小格子写什么：写他们管的网站，不写一二三组
SHOWN = {"注册一组": "新网站", "填表一组": "修错题", "填表二组": "Avature", "质检一组": "查填表", "质检二组": "查新网站"}
WATCHER_TEAM = "督办组"
ALIAS = {("填表", "Oracle 组"): "填表二组", ("质检", ""): "质检一组"}  # 报的时候没写第几组的
RUNS = HERE / "督办记录.db"  # 书记员记的，每一份一行
WORK = Path.home() / "job-agent-work"  # 各组的副本：在里面试填的也要让老板看到是哪家
COPIES = {"fill1": "填表一组", "oracle": "填表二组", "oracle-merge": "填表二组", "fill3": "填表三组", "sf": "注册一组", "ukg": "注册二组", "speed": "提速组", "inspect": "质检"}
CREW = {"工程部": "填表一组", "Oracle 组": "填表二组", "质检部": "质检一组", "做督办 agent": WATCHER_TEAM, "做作战室页面": "作战室组"}  # 派活时的叫法 → 图上的名字
MOVING = 3  # 几分钟内动过的，算正在干活
OLD_DESK = "工程"  # 以前的叫法，拆成了注册和填表；还在这么报的，按组名分
# 正在跑的程序 → 哪个部门、在做什么
PROGRAMS = {"find_jobs.py": ("情报", "正在上网找岗位"), "tag.py": ("情报", "正在读 JD、配简历"), "gate.py": ("情报", "正在核对硬性条件"), "sponsor.py": ("情报", "正在查担保记录"),
            "apply_jobs.py --submit": ("投递", "正在投递"), "apply_jobs.py --trial": ("填表", "正在试填（不提交）"), "manager.py rehearse": ("填表", "正在批量试填（不提交）"), "mail_report.py": ("秘书", "正在读邮件"),
            "mentor.py": ("导师", "正在看问题"), "scout.py": ("研究员", "正在 GitHub 上找")}
WATCHER, CLERK = "督办", "书记员"  # 督办看全程用时和卡点，盯着 CEO 改；书记员归督办，记每份投递花了多久
TEAM = re.compile(r"((?:[A-Za-z]+\s?)?[\u4e00-\u9fff]{0,6}?[组部])\s*[：:，,\s]\s*(.+)", re.S)  # “注册一组：在试……”
BUSY = 20  # 多少分钟内说过话的，算正在干活
FRESH = 24  # 几组人同时做的，只显示这么多小时内说过话的
GROUPS = (("讨论中", "导师和 CEO 还在商量", (mentor.NEW, mentor.TALKING)), ("正在修", "怎么修已经说定了", (mentor.WORKING,)),
          ("修好等验证", "下次试填或投递时看是不是真好了", (mentor.WAITING,)), ("先放着", "在等外面的答复，不用催", (mentor.PARKED,)))
BOSS, CEO = "你", "CEO"
MOST = 2000  # 一条留言最多多少字
SOUND = 5_000_000  # 一段录音最多多少字节，两分钟大约 1 MB
WORDS = "担保、试填、待投、导师、研究员、岗位、成绩单、JD、CPT、OPT、F-1、OISS、sponsorship、GPA、CEO、Workday、Greenhouse、SuccessFactors、GitHub、Databricks"  # 语音里常说的词，告诉识别程序才不会听错
UNHEARD = "没听清，再说一次"
BEAT = 5  # wait 每几秒报一次“我在听”
SOON, LATEST = 2, 10  # 实时更新：有变化时最快几秒算一次；没变化也最多隔几秒重算（“几分钟没动静”会跟着时间变）

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (name TEXT NOT NULL, team TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (name, team));
CREATE TABLE IF NOT EXISTS checks (desk TEXT NOT NULL, system TEXT NOT NULL, passed INTEGER NOT NULL, why TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (desk, system));  -- 质检的验收，每个网站系统只留最近一次
CREATE TABLE IF NOT EXISTS sends (n INTEGER PRIMARY KEY AUTOINCREMENT, desk TEXT NOT NULL, system TEXT NOT NULL, team TEXT NOT NULL, at TEXT NOT NULL,
    taken TEXT NOT NULL DEFAULT '', who TEXT NOT NULL DEFAULT '', done TEXT NOT NULL DEFAULT '');  -- 送检表：谁送的、几点；质检几点接手、几点有结论。督办照这张表催
CREATE TABLE IF NOT EXISTS asks (n INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, text TEXT NOT NULL, why TEXT NOT NULL DEFAULT '',
    options TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT '等回答', answer TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS mail (n INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, who TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT '', about TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, seen INTEGER NOT NULL DEFAULT 0);  -- ref：ceo:3 / mentor:19 / 回:5 / 空的
CREATE TABLE IF NOT EXISTS beat (one INTEGER PRIMARY KEY CHECK (one = 1), at REAL NOT NULL);  -- CEO 上次说“我在听”的时间
CREATE TABLE IF NOT EXISTS ceo (one INTEGER PRIMARY KEY CHECK (one = 1), session TEXT NOT NULL);  -- CEO 是哪个对话：看它的工作记录，就知道他这一刻在做什么
CREATE TABLE IF NOT EXISTS pause (one INTEGER PRIMARY KEY CHECK (one = 1), why TEXT NOT NULL, until TEXT NOT NULL);  -- 后台各组为什么先停着，到几点
"""


class Company:
    def __init__(self, path: Path | None = None):
        self.conn = sqlite3.connect(path or DB_PATH, timeout=30, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def rows(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    def report(self, desk: str, text: str) -> None:
        """每个部门的每一组各留最新一句。"""
        text = re.sub(r"\s+", " ", text).strip()
        m = TEAM.match(text)
        team, text = (re.sub(r"(?<=[A-Za-z])\s?(?=[\u4e00-\u9fff])", " ", m[1]), m[2]) if m else ("", text)
        if desk == OLD_DESK:
            desk = "注册" if team.startswith("注册") else "填表"
        if desk == "填表" and team.startswith("提速"):
            desk, team = "提速", ""
        team = "" if team in (desk, OLD_DESK + "部", desk + "部") else team
        self.conn.execute("INSERT OR REPLACE INTO reports VALUES (?, ?, ?, ?)", (desk, team, text, board.now()))

    def reports(self, desk: str) -> list[sqlite3.Row]:
        since = (datetime.now() - timedelta(hours=FRESH)).isoformat(timespec="seconds")
        rows = self.rows("SELECT * FROM reports WHERE name = ? ORDER BY at DESC", desk)
        return sorted([r for r in rows if r["at"] >= since] or rows[:1], key=lambda r: r["team"])

    def check(self, desk: str, system: str, passed: bool, why: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO checks VALUES (?, ?, ?, ?, ?)", (desk, system, int(passed), why, board.now()))
        for s in self.sends():
            a, b = s["system"].casefold(), system.casefold()
            if s["desk"] == desk and (a in b or b in a):  # 送检写“UKG”，验收写“UKG”，是同一件
                self.conn.execute("UPDATE sends SET done = ? WHERE n = ?", (board.now(), s["n"]))

    def sends(self) -> list[sqlite3.Row]:
        """送检了、还没有结论的。"""
        return self.rows("SELECT * FROM sends WHERE done = '' ORDER BY n")

    def send(self, desk: str, system: str, team: str = "") -> int:
        """送检。同一件还没有结论就再送一次，还是原来那一条，等了多久从第一次算。"""
        old = next((s["n"] for s in self.sends() if s["desk"] == desk and s["system"].casefold() == system.casefold()), 0)
        return old or self.conn.execute("INSERT INTO sends (desk, system, team, at) VALUES (?, ?, ?, ?)", (desk, system, team or desk, board.now())).lastrowid

    def take(self, n: int, who: str) -> bool:
        return self.conn.execute("UPDATE sends SET taken = ?, who = ? WHERE n = ? AND done = ''", (board.now(), who, n)).rowcount == 1

    def ask(self, text: str, why: str = "", options: str = "") -> int:
        return self.conn.execute("INSERT INTO asks (at, text, why, options) VALUES (?, ?, ?, ?)", (board.now(), text, why, options)).lastrowid

    def answered(self, n: int, text: str) -> bool:
        return self.conn.execute("UPDATE asks SET status = '答了', answer = ? WHERE n = ? AND status = '等回答'", (text, n)).rowcount == 1

    def shut(self, n: int) -> bool:
        return self.conn.execute("UPDATE asks SET status = '不用问了' WHERE n = ? AND status = '等回答'", (n,)).rowcount == 1

    def note(self, who: str, text: str, ref: str = "", about: str = "") -> int:
        return self.conn.execute("INSERT INTO mail (at, who, ref, about, text, seen) VALUES (?, ?, ?, ?, ?, ?)",
                                 (board.now(), who, ref, about, text, int(who == CEO))).lastrowid

    def unread(self) -> list[sqlite3.Row]:
        return self.rows("SELECT * FROM mail WHERE who = ? AND seen = 0 ORDER BY n", BOSS)

    def beat(self) -> None:
        self.conn.execute("INSERT OR REPLACE INTO beat VALUES (1, ?)", (time.time(),))

    def here(self, session: str) -> None:
        """记下 CEO 是哪个对话。换了对话，也跟着换。"""
        if session:
            self.conn.execute("INSERT OR REPLACE INTO ceo VALUES (1, ?)", (session,))

    def pause(self, why: str, until: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO pause VALUES (1, ?, ?)", (why, until))

    def paused(self) -> str:
        """后台各组先停着的原因。到点就是空的。"""
        r = self.conn.execute("SELECT * FROM pause").fetchone()
        return f"先停着：{r['why']}，{when(r['until'])} 接着做" if r and r["until"] > board.now() else ""

    def listening(self) -> bool:
        r = self.conn.execute("SELECT at FROM beat").fetchone()
        return bool(r) and time.time() - r["at"] < BEAT * 3

    def said(self, cases: mentor.Cases, ref: str, text: str) -> bool:
        """老板在页面上说了一句。ref：回答哪个问题，空的是随便说。只记下来，不改岗位、不提交。问题已经不在等回答，返回 False。"""
        about, (kind, _, n) = "", ref.partition(":")
        if ref:
            if kind not in ("ceo", "mentor") or not n.isascii() or not n.isdigit():
                return False
            if kind == "ceo":
                q = self.conn.execute("SELECT text FROM asks WHERE n = ?", (int(n),)).fetchone()
                if q is None or not self.answered(int(n), text):
                    return False
                about = q["text"]
            else:
                c = cases.get(int(n))
                if c is None or c["status"] != mentor.USER:
                    return False
                about = c["ask"]
                mentor.answer(cases, int(n), text)
        self.note(BOSS, text, ref, about)
        return True


# ------------------------------------------------------------------ 页面上的数据

def when(at: str) -> str:
    """今天的只写几点，以前的带日期。"""
    return at[11:16] if at[:10] == date.today().isoformat() else at[5:16].replace("T", " ")


def running() -> list[tuple[str, str]]:
    out = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True).stdout.decode("utf-8", "replace")
    mine = [line for line in out.splitlines() if line.split(" ")[0].lower().rsplit("/", 1)[-1].startswith("python") and "pytest" not in line]  # 跑测试时命令里也有这些文件名，不算在干活
    found = [where for name, where in PROGRAMS.items() if any(name in line for line in mine)]
    if not any(desk in ("投递", "填表") for desk, _ in found) and subprocess.run(["lsof", "-t", str(LOCK)], capture_output=True).stdout.strip():
        found.append(("填表", "正在用真实网站试填（不提交）"))  # 改程序的人自己跑的试填，也占着这把锁
    return found


def filling(b: board.Board) -> list[dict]:
    """这一刻正开着网页在填的，一路一条：哪家、哪个岗位、哪个网站、填到哪一步、多久了、交不交。书记员记的。"""
    out, since = [], (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    for folder, who in {"": "", **COPIES}.items():
        path = WORK / folder / "找岗位" / "督办记录.db" if folder else RUNS
        if not path.exists():
            continue
        try:
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1)) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute("SELECT * FROM runs WHERE end = '' AND pid > 0 AND start >= ? ORDER BY start", (since,)).fetchall()
        except sqlite3.Error:
            continue
        for r in rows:
            try:
                os.kill(r["pid"], 0)
            except OSError:
                continue
            j = b.get(r["job_id"])
            url, real = j["url"] if j else "", r["mode"] == "submit"
            out.append({"company": r["company"], "text": f"{r['company']} — {r['title']}", "link": url, "real": real, "step": r["step"] or "刚开始",
                        "site": re.sub(r"^www\.", "", urllib.parse.urlsplit(url).hostname or r["ats"]), "who": who or "投递", "since": r["start"], "step_at": r["step_at"] or r["start"]})  # 过了多久由页面自己一秒一秒地走
    return sorted(out, key=lambda x: not x["real"])


def _doing(rows: list[dict]) -> str:
    """部门那一行：几家同时在填，各是哪家、在哪个网站。"""
    return (f"同时在填 {len(rows)} 家：" if len(rows) > 1 else "正在填 ") + "、".join(f"{x['company']}（{x['site']}）" for x in rows) if rows else ""


def crew(paused: str = "") -> dict[str, dict]:
    """每个后台组这一刻在做什么。直接看它自己的工作记录，不等它汇报：以前靠汇报，质检的旧话“余额用完了”挂了 20 分钟，
    老板以为它停工了。说明是英文的就只写在干活。读不到就是空的，页面照样打开。"""
    try:
        flow, out = importlib.import_module("flow"), {}
        for t in sorted(flow.teams(datetime.now()), key=lambda t: -t["mins"]):  # 重名的留最近动过的
            if t.get("stopped"):  # 对话被停下时一起停的，不会自己接着干
                out[CREW.get(t["name"], t["name"])] = {"text": f"停了，{datetime.now() - timedelta(minutes=t['mins']):%H:%M} 停的，要你说一声才会再开", "busy": False}
                continue
            state, what = flow._last_step(t["path"], t["mins"] * 60)
            idle, ago = state == flow.DONE_TALKING, f"（{t['mins']:.0f} 分钟没动静）" if t["mins"] >= 1 else ""
            what = what if re.search(r"[\u4e00-\u9fff]", what) else ""
            if idle and t["finished"] and paused:
                ago = ""
            text = (paused or "手上的做完了，空着，等 CEO 派活") if idle and t["finished"] else f"在等：{what or '别的组'}" if state == flow.WAITING else f"正在做：{what}" if what else "正在干活" if t["mins"] < 1 else state
            out[CREW.get(t["name"], t["name"])] = {"text": text + ago, "busy": t["mins"] < MOVING and not (idle and t["finished"])}
        return out
    except Exception:
        return {}


def ceo_now(co: Company) -> dict:
    """CEO 这一刻在做什么：看他那个对话自己的工作记录，不用他写。认不出是哪个对话，就是空的。"""
    try:
        flow, r = importlib.import_module("flow"), co.conn.execute("SELECT session FROM ceo").fetchone()
        path = flow.SESSIONS / f"{r['session']}.jsonl"
        mins = (time.time() - path.stat().st_mtime) / 60
        state, what = flow._last_step(path, mins * 60)
        what = what if re.search(r"[\u4e00-\u9fff]", what) else ""
        if state == flow.DONE_TALKING:
            return {"text": "手上的说完了，等你说话，或者等后台组回话", "busy": False}
        text = f"正在做：{what}" if what and state in (flow.WAITING, flow.LONG) else f"在想下一步（刚做完：{what}）" if what else "正在干活"
        return {"text": text + (f"（{mins:.0f} 分钟没动静）" if mins >= 1 else ""), "busy": mins < BUSY}
    except Exception:
        return {}


def _lines(co: Company, name: str) -> list[dict]:
    """手写的汇报，只显示刚说的。老话挂着，看着就像没在更新。"""
    return [{"team": r["team"], "text": r["text"], "at": when(r["at"])} for r in co.reports(name) if r["at"] >= _since()]


def _busy(co: Company, name: str) -> bool:
    return any(r["at"] >= _since() for r in co.reports(name))


def _since() -> str:
    return (datetime.now() - timedelta(minutes=BUSY)).isoformat(timespec="seconds")


def _talk(cases: mentor.Cases, n: int) -> list[dict]:
    return [{"who": CEO if t["who"] == mentor.CLAUDE else BOSS if t["who"] == mentor.ME else t["who"], "at": when(t["at"]), "text": t["text"]} for t in cases.talk(n)]


def needs(b: board.Board, adb: DB, cases: mentor.Cases, co: Company) -> list[dict]:
    """要老板出手的。只有 CEO 会问他，然后是邮件里要做的；快截止的邮件排最前。"""
    r = mail_report.report(adb, b, mail_report.since_last(date.today()))
    mails = [{"ref": "", "from": "邮件", "text": x["text"], "why": x["note"], "link": x["link"] or "", "urgent": x["urgent"], "options": []} for x in r[mail_report.TODO]]
    asks = [{"ref": f"ceo:{q['n']}", "from": "CEO 问", "text": q["text"], "why": q["why"], "link": "", "urgent": False, "options": [o for o in q["options"].split("|") if o]}
            for q in co.rows("SELECT * FROM asks WHERE status = '等回答' ORDER BY n")]
    for c in cases.rows(mentor.USER):
        why = f"CEO 和导师谈不拢，请你拍板：{c['title']}" if c["key"].startswith(mentor.TOPIC) else f"影响 {mentor.names(b, c)}"
        asks.append({"ref": f"mentor:{c['n']}", "from": "CEO 问", "text": c["ask"], "why": why, "link": "", "urgent": False, "options": []})
    return [m for m in mails if m["urgent"]] + asks + [m for m in mails if not m["urgent"]]


def _now(name: str) -> dict:
    """督办、书记员那边的最新情况。它们出错，作战室照样要能打开。"""
    try:
        m = importlib.import_module(name)
        return m.now() if getattr(m, "on", lambda: True)() else {}
    except Exception:
        return {}


def watch_log(most: int = 12) -> list[dict]:
    """督办报过什么、CEO 怎么回的、解决没有，新的在前。只读他的记录；读不到就是空的。"""
    path = HERE / "督办记录.db"
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            said: dict[int, list[dict]] = {}
            for s in conn.execute("SELECT * FROM said ORDER BY n"):
                said.setdefault(s["stuck_n"], []).append({"who": s["who"], "at": when(s["at"]), "text": s["text"]})
            return [{"n": r["n"], "text": r["text"], "note": r["note"], "at": when(r["opened"]), "status": r["status"], "done": r["status"] == "好了", "talk": said.get(r["n"], [])}
                    for r in conn.execute("SELECT * FROM stuck ORDER BY status = '好了', n DESC LIMIT ?", (most,))]
    except (sqlite3.Error, OSError):
        return []


def heads(cases: mentor.Cases, co: Company, live: list[tuple[str, str]]) -> dict:
    """组织图上不是部门的：CEO、导师和研究员、督办和书记员。"""
    doing = {name: "，".join(text for where, text in live if where == name) for name in ("导师", "研究员")}
    found = scout.now()
    seen, noted = _now("flow"), _now("clerk")
    label = lambda m: re.sub(r"^claude-(\w+)-(\d+)-?(\d*)$", lambda x: f"Claude {x[1].title()} {x[2]}" + (f".{x[3]}" if x[3] else ""), re.sub(r"^gpt-([\d.]+).*", r"GPT-\1", m))  # noqa: E731
    open_, solved, me = len(cases.rows(*mentor.OPEN)), len(cases.rows(mentor.SOLVED)), ceo_now(co)
    return {CEO: {"who": "“Agent架构说明”对话里的 Claude", "what": "听你安排，派活、改程序、汇报", "live": me.get("text", ""), "said": _lines(co, CEO), "number": "", "busy": me["busy"] if me else co.listening() or _busy(co, CEO)},
            "导师": {"who": label(mentor.model()), "what": "只跟 CEO 说话：看问题、挑错、和 CEO 对质", "live": doing["导师"], "said": [], "number": f"还在管 {open_} 个问题，解决了 {solved} 个", "busy": bool(doing["导师"])},
            "研究员": {"who": label(scout.model()), "what": "导师手下，去 GitHub 找现成的做法和程序", "live": found["doing"] or doing["研究员"], "said": [], "number": "", "busy": bool(found["doing"] or doing["研究员"]), "found": found["found"]},
            WATCHER: {"who": "程序", "what": "只盯 CEO，不盯你：看全程哪里慢、哪里断、哪里没人管，报给 CEO，改完再查一遍", "live": seen.get("doing", ""), "said": [], "number": seen.get("number", ""),
                      "busy": bool(seen.get("doing")), "stuck": seen.get("stuck", []), "log": watch_log(), "steps": seen.get("steps", [])},
            CLERK: {"who": "程序", "what": "归督办管：记下每份投递的每一步花了多久", "live": noted.get("doing", ""), "said": [], "number": noted.get("number", ""),
                    "busy": bool(noted.get("doing")), "found": noted.get("found", [])}}


def resting(b: board.Board, block: str) -> str:
    """没有在投的时候写清楚：上一份是哪家、结果怎样、下一次几点。光空着，看着就像停工了。"""
    out, s = ["现在没有在投"], rounds.load()
    last = b.conn.execute("SELECT job_id, new, at FROM log WHERE who = '投递 agent' AND new IN (?, ?, ?, ?) ORDER BY n DESC LIMIT 1", (board.DONE, board.UNSURE, board.FAILED, board.MANUAL)).fetchone()
    if last and (j := b.get(last["job_id"])):
        out.append(f"上一份 {when(last['at'])} {j['company']}，{last['new']}")
    if block or s.get("off"):
        return "；".join(out)
    clock, now_ = lambda at: when(datetime.fromtimestamp(at).isoformat(timespec="seconds")), time.time()  # noqa: E731
    if s.get("workday_after", 0) > now_ and (held := [r["company"] for r in b.rows(board.QUEUED) if r["ats"] == "workday"]):
        out.append(f"{clock(s['workday_after'])} 再试 Workday 的 {'、'.join(held[:3])}")
    if s.get("next", 0) > now_:
        out.append(f"下一轮 {clock(s['next'])} 自动开始")
    return "；".join(out)


def desks(b: board.Board, cases: mentor.Cases, co: Company, todo: int, live: list[tuple[str, str]], open_: list[dict], block: str = "") -> list[dict]:
    counts, new = b.counts(), b.rows(board.NEW)
    stuck = {j for c in cases.rows(mentor.NEW, mentor.TALKING, mentor.WORKING) for j in mentor.job_ids(c)}
    vetoed = sum("有问题" in r["final_check"][:20] for r in b.rows())
    latest = HERE / "邮件汇报" / mail_report.LATEST
    checks = co.rows("SELECT * FROM checks")
    logins = [c for c in checks if c["desk"] == "注册"]
    number = {"情报": f"建议投 {sum(r['advice'] == '建议投' for r in new)} 个，能自动投 {b.ammo()} 个",
              "注册": f"能登录进去的网站系统 {sum(c['passed'] for c in logins)} 个" if logins else "",  # 只算质检验收过的；还没验收过就不写
              "填表": f"试填通过 {sum(manager.rehearsed(dict(r)) for r in new)} 个，还卡着 {len(stuck)} 个岗位",
              "提速": "",
              "质检": (f"验收通过 {sum(c['passed'] for c in checks)} 个系统，退回 {sum(not c['passed'] for c in checks)} 个；" if checks else "") + f"总核对拦下 {vetoed} 份申请",
              "投递": f"一共投成功 {counts[board.DONE]} 个，最近连续 {manager.clean_streak(b)} 份没出错",
              "秘书": (f"{when(datetime.fromtimestamp(latest.stat().st_mtime).isoformat())} 汇报的，" if latest.exists() else "") + f"邮件里要你做的 {todo} 件"}
    now, act = b.rows(board.APPLYING), crew(co.paused())
    out = []
    for name, what in DESKS.items():
        doing = [text for where, text in live if where == name] + ([f"{r['company']} — {r['title']}" for r in now[:1]] if name == "投递" else [])
        mine = [x for x in open_ if x["who"].startswith(name)]
        if mine:
            doing = [_doing(mine)]
        said = [s | {"team": ALIAS.get((name, s["team"]), s["team"])} for s in _lines(co, name)]
        said = list({s["team"]: s for s in sorted(said, key=lambda s: s["at"])}.values())  # 同一组换过叫法的，只留最近说的那句
        seen = act.get(f"{name}组")  # 没有分组的部门（提速）
        busy = bool(doing) or _busy(co, name)
        if seen and not doing:
            doing, busy = [seen["text"]], seen["busy"]
        if name == "投递" and not doing:
            doing = [resting(b, block)]
        teams = []
        for short, does in TEAMS.get(name, {}).items():
            full = name + short
            own, told = [x for x in open_ if x["who"] == full], [s | {"team": ""} for s in said if s["team"] == full]
            seen, fresh = act.get(full), any(r["at"] >= _since() for r in co.reports(name) if ALIAS.get((name, r["team"]), r["team"]) == full)
            if seen and not fresh:  # 看得到它在做什么，就不挂过时的汇报
                said, told = [s for s in said if s["team"] != full], []
            teams.append({"name": full, "short": SHOWN.get(full, short), "what": does, "who": STAFF[name], "number": "", "live": _doing(own) or (seen["text"] if seen else ""), "said": told, "busy": bool(own) or (seen["busy"] if seen else fresh)})
        if teams:
            said = [s for s in said if s["team"] in {t["name"] for t in teams}] or said
            doing = doing or [f"{t['short']}：{t['live']}" for t in teams if t["live"]]
        out.append({"name": name, "who": STAFF[name], "what": what, "number": number[name], "live": ("；" if teams else "：").join(doing), "busy": any(t["busy"] for t in teams) if act and teams else busy, "said": said, "teams": teams})
    return out


def problems(b: board.Board, cases: mentor.Cases) -> tuple[list[dict], list[dict]]:
    """（遇到的问题，分组；大事的对决）。每条先给大白话，完整讨论在 talk 里。"""
    def one(c) -> dict:
        return {"n": c["n"], "title": c["plain_title"] or c["title"][:60], "raw": c["title"], "who": mentor.names(b, c, 4), "jobs": len(mentor.job_ids(c)),
                "mentor": c["plain_mentor"] or ("还没看" if c["status"] == mentor.NEW else "看过了，还没写成大白话"), "ceo": c["plain_ceo"] or "还没表态", "talk": _talk(cases, c["n"])}
    groups = [{"name": name, "note": note, "items": sorted((one(c) for c in cases.rows(*statuses) if not c["key"].startswith(mentor.TOPIC)), key=lambda x: -x["jobs"])}
              for name, note, statuses in GROUPS]
    topics = [{**one(c), "title": c["title"], "open": c["status"] != mentor.SOLVED,
               "decision": next((t["text"].partition("：")[2] for t in reversed(cases.talk(c["n"])) if t["text"].startswith(mentor.SETTLE["settle"][1])), "") or c["plan"]}
              for c in reversed(cases.rows(*mentor.OPEN, mentor.SOLVED)) if c["key"].startswith(mentor.TOPIC)][:5]
    return groups, topics


def going(b: board.Board, plan: dict) -> list[dict]:
    """接下来会自动投的：已经排上的，和试填通过、两道核对都没问题的。"""
    rows = [(r, "已经排上了 · ") for r in b.rows(board.QUEUED)] + [(r, "") for r in manager.pick(b, plan, 999, trial="ok")]
    return [{"text": f"{r['company']} — {r['title']}", "note": note + (f"{r['deadline'][5:]} 截止 · " if r["deadline"] else "") + f"简历用 {r['resume'] or '还没配'}", "link": r["url"]} for r, note in rows]


def untried(b: board.Board, plan: dict) -> list[dict]:
    """接着要试填的：试填通过就会排进“接下来投”。不列出来，名单一空，看着就像停工了。"""
    return [{"text": f"{r['company']} — {r['title']}", "note": (f"{r['deadline'][5:]} 截止 · " if r["deadline"] else "") + f"简历用 {r['resume'] or '还没配'}", "link": r["url"]}
            for r in manager.pick(b, plan, 999, trial="none")]


def sent_today(b: board.Board) -> list[dict]:
    """今天点过提交的，新的在前。没看到确认页面的也列出来，写明没确认。"""
    rows = b.conn.execute("SELECT job_id, MAX(at) at FROM log WHERE who = '投递 agent' AND new IN (?, ?) AND at >= ? GROUP BY job_id ORDER BY at DESC",
                          (board.DONE, board.UNSURE, date.today().isoformat())).fetchall()
    return [{"text": f"{j['company']} — {j['title']}", "note": when(r["at"]) + (" · 没看到确认页面，在查邮箱，不会重投" if j["status"] == board.UNSURE else ""), "link": j["url"]}
            for r in rows if (j := b.get(r["job_id"])) and j["status"] in (board.DONE, board.UNSURE)]  # 后来查清没投成的，归下面那份名单


def fell_today(b: board.Board) -> list[dict]:
    """今天投了但没投出去的，和为什么：不能只是从名单里消失。后来又投成、或者又排上的不列。"""
    rows = b.conn.execute("SELECT job_id, MAX(at) at FROM log WHERE who = '投递 agent' AND new IN (?, ?) AND at >= ? GROUP BY job_id ORDER BY at DESC",
                          (board.FAILED, board.MANUAL, date.today().isoformat())).fetchall()
    return [{"text": f"{j['company']} — {j['title']}", "note": f"{when(r['at'])} · {plain_reason(j['reason'])}", "link": j["url"]}
            for r in rows if (j := b.get(r["job_id"])) and j["status"] in (board.FAILED, board.MANUAL)]


def plain_reason(reason: str) -> str:
    """投递 agent 写的原因 → 老板看得懂的一句。"""
    if "人机验证" in reason:
        return "网站要人机验证，程序不能过。先放着，不用你现在管"
    if "网站拒绝" in reason:  # Oracle 的 403：和“等你点一下”的不是一回事，点了也进不去
        code = m[0] if (m := re.search(r"（(401|403|429)", reason)) else ""
        return f"网站拒绝程序访问{code + '）' if code else ''}，点一下也没用，程序不绕过。想投的话用你自己平时的浏览器"
    if "总核对" in reason:
        return "交之前核对出错，没有提交：" + reason.split("没有提交：", 1)[-1][:120]
    return reason[:120] or "没写原因"


def room(b: board.Board, adb: DB, cases: mentor.Cases, co: Company) -> dict:
    need = needs(b, adb, cases, co)
    plan = manager.load_plan()
    sent = sent_today(b)
    done = sum("没看到确认" not in i["note"] for i in sent)  # 和下面的名单用同一份：先没确认、后来查到确认信的也算
    groups, topics = problems(b, cases)
    live, open_, next_, block = running(), filling(b), going(b, plan), manager.auto_block(b, plan)
    soon = {x["link"] for x in next_} | {r["url"] for r in b.rows(board.DONE, board.UNSURE, board.BY_HAND, board.DROPPED)}  # 会自动投的、已经有结果的，不再写成“只能你自己投”
    return {"need": need, "filling": open_, "cap": plan["每天投几个"], "done": done, "unsure": b.counts()[board.UNSURE], "ammo": b.ammo(), "low": board.low_water(),
            "now": [r["company"] for r in b.rows(board.APPLYING)], "next": next_, "untried": untried(b, plan), "block": block, "sent": sent, "fell": fell_today(b),
            "desks": desks(b, cases, co, sum(x["from"] == "邮件" for x in need), live, open_, block), "heads": heads(cases, co, live),
            "checks": [{"text": f"{c['desk']} · {c['system']}", "passed": bool(c["passed"]), "note": c["why"], "at": when(c["at"])} for c in co.rows("SELECT * FROM checks ORDER BY at DESC")], "groups": groups, "topics": topics, "hand": [x for x in mentor.for_user(b, cases)[1] if x["link"] not in soon],
            "chat": [{"n": m["n"], "who": m["who"], "at": when(m["at"]), "about": m["about"], "text": m["text"], "seen": bool(m["seen"])}
                     for m in reversed(co.rows("SELECT * FROM mail ORDER BY n DESC LIMIT 12"))], "listening": co.listening()}


class _Glance(board.Board):
    """只给页面看的总表：算一页的时候，同一份名单只读一次。岗位到八千个以后，一页要把整张表读四十多遍。"""

    def __init__(self) -> None:
        super().__init__()
        self._read: dict[tuple, list] = {}
        self._ammo: int | None = None

    def rows(self, *statuses: str) -> list[sqlite3.Row]:
        if statuses not in self._read:
            self._read[statuses] = super().rows(*statuses)
        return list(self._read[statuses])

    def ammo(self) -> int:
        if self._ammo is None:
            self._ammo = super().ammo()
        return self._ammo


def page_data() -> dict:
    with closing(_Glance()) as b, closing(DB(config.DB_PATH)) as adb, closing(mentor.Cases()) as cases, closing(Company()) as co:
        return room(b, adb, cases, co)


def pulse() -> tuple:
    """有没有东西动过：总表、留言、问题、每份填到哪一步、投递记录、各组和 CEO 的工作记录，看这些文件几点改的。"""
    files = [board.DB_PATH, DB_PATH, mentor.DB_PATH, RUNS, scout.DB_PATH, config.DB_PATH, rounds.STATE, manager.PLAN, *WORK.glob("*/找岗位/督办记录.db")]
    files += [p.with_name(p.name + "-wal") for p in files if p.suffix == ".db"]
    try:
        with closing(Company()) as co:
            r = co.conn.execute("SELECT session FROM ceo").fetchone()
        folder = importlib.import_module("flow").SESSIONS
        files += [*folder.glob("*/subagents/*.jsonl"), *([folder / f"{r['session']}.jsonl"] if r else [])]
    except Exception:
        pass  # 看不到各组的记录，别的照样实时
    out = []
    for p in files:
        try:
            out.append((str(p), p.stat().st_mtime_ns))
        except OSError:
            pass
    return tuple(out)


_one, _kept = threading.Lock(), {"body": "", "pulse": (), "at": 0.0}


def latest() -> str:
    """实时更新用的页面数据。开着几个页面也只算一遍；没有东西动过就给上次算好的。算一次要几秒的时候，隔四倍那么久再算，不然电脑一直在算它。"""
    with _one:
        age, seen, cost = time.time() - _kept["at"], pulse(), 4 * _kept.get("cost", 0)
        if not _kept["body"] or age >= max(LATEST, cost) or (age >= max(SOON, cost) and seen != _kept["pulse"]):
            began = time.time()
            _kept.update(body=json.dumps(page_data(), ensure_ascii=False), pulse=seen, at=time.time(), cost=time.time() - began)
        return _kept["body"]


def page_said(ref: str, text: str) -> bool:
    with closing(mentor.Cases()) as cases, closing(Company()) as co:
        return co.said(cases, ref, text)


# ------------------------------------------------------------------ 语音输入

def names_on_page() -> list[str]:
    """现在等回答的问题和最近几条留言里提到的公司：告诉识别程序，公司名才不会听错。"""
    with closing(board.Board()) as b, closing(mentor.Cases()) as cases, closing(Company()) as co:
        asks = " ".join(q["text"] for q in co.rows("SELECT text FROM asks WHERE status = '等回答' UNION ALL SELECT text FROM (SELECT text FROM mail ORDER BY n DESC LIMIT 12)"))
        known = [n for n in {r["company"] for r in b.rows()} if len(n) > 2 and n in asks]
        known += [r["company"] for c in cases.rows(mentor.USER) for j in mentor.job_ids(c) if (r := b.get(j))]
        return list(dict.fromkeys(known + [r["company"] for r in manager.pick(b, manager.load_plan(), 20, trial="ok")]))[:30]


def hear(sound: bytes, ear=None) -> str:
    """录音变成文字，没听到就是空的。在这台电脑上识别，录音不存盘、不发出去。"""
    words = "、".join([WORDS, *names_on_page()])
    text = (ear or hearing.EAR).hear(sound, words).strip().removeprefix(words).strip()  # 听不清的时候，模型会先把提示词念一遍
    echo = text[:12] == WORDS[:12] or not re.search(r"\w", text) or (len(text) > 25 and text.rstrip("。.") in words)
    return "" if echo else text[:MOST]


# ------------------------------------------------------------------ 打开页面

URL = f"http://127.0.0.1:{board.PORT}/room"


def _answers() -> int:
    """服务开着没有：200 开着，404 开着但是旧版，0 没开。"""
    try:
        with urllib.request.urlopen(URL, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except OSError:
        return 0


def serve(restart: bool = False) -> None:
    """服务没开就开；是旧版的，或者要求重开，就先关掉。只关我们自己的 board.py。"""
    code = _answers()
    if code and (restart or code != 200):
        for pid in subprocess.run(["lsof", "-ti", f"tcp:{board.PORT}", "-sTCP:LISTEN"], capture_output=True, text=True).stdout.split():
            if "board.py" not in subprocess.run(["ps", "-ww", "-o", "command=", "-p", pid], capture_output=True, text=True).stdout:
                sys.exit(f"{board.PORT} 端口被别的程序占着，作战室打不开")
            os.kill(int(pid), signal.SIGTERM)
        code = 0
        time.sleep(1)
    if not code:
        log = (HERE / "作战室.log").open("a", encoding="utf-8")
        subprocess.Popen([sys.executable, "-B", str(HERE / "board.py"), "serve"], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True, cwd=HERE.parent)
    for _ in range(40):
        if _answers() == 200:
            return
        time.sleep(0.25)
    sys.exit(f"作战室没有启动成功，看 {HERE / '作战室.log'}")


def show() -> str:
    """在 Orca 右边打开；已经开着就不再开一个。"""
    try:
        tabs = subprocess.run(["orca", "tab", "list", "--worktree", "all"], capture_output=True, text=True, timeout=20).stdout
        if URL in tabs:
            return "作战室已经开着"
        done = subprocess.run(["orca", "tab", "create", "--url", URL, "--split", "right", "--focus"], capture_output=True, text=True, timeout=30)
        return "作战室打开了，在右边" if done.returncode == 0 else f"没能在 Orca 里打开：{(done.stderr or done.stdout).strip()[:200]}"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"没能在 Orca 里打开：{e}"


# ------------------------------------------------------------------ 命令

def lines(rows: list[sqlite3.Row]) -> str:
    return "\n".join(f"{m['n']} 号留言 {when(m['at'])}" + (f"，回答 {m['ref'].replace('ceo:', 'CEO 问题 ').replace('mentor:', '导师 ')}「{m['about']}」" if m["ref"] else "") + f"\n  原话：{m['text']}" for m in rows)


def wait(co: Company, minutes: float, nap: float = 1.0) -> list[sqlite3.Row]:
    """等到有新留言为止，期间让页面显示“CEO 在听”。读到的标成已读。"""
    end, beat = time.time() + minutes * 60, 0.0
    co.here(os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    while True:
        if rows := co.unread():
            co.conn.execute(f"UPDATE mail SET seen = 1 WHERE n IN ({','.join('?' * len(rows))})", [m["n"] for m in rows])
            return rows
        if time.time() >= end:
            return []
        if time.time() - beat >= BEAT:
            co.beat()
            beat = time.time()
        time.sleep(nap)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("report")
    p.add_argument("desk", choices=[*DESKS, OLD_DESK, CEO]), p.add_argument("text")
    p = sub.add_parser("pause")
    p.add_argument("why"), p.add_argument("--until", required=True, help="几点接着做，比如 11:50")
    p = sub.add_parser("check")
    p.add_argument("desk", choices=("注册", "填表")), p.add_argument("system"), p.add_argument("result", choices=("通过", "退回")), p.add_argument("why")
    p = sub.add_parser("submit")
    p.add_argument("desk", choices=("注册", "填表")), p.add_argument("system"), p.add_argument("--team", default="", help="哪一组送的，比如 注册二组")
    sub.add_parser("sends")
    p = sub.add_parser("take")
    p.add_argument("n", type=int), p.add_argument("who", nargs="?", default="质检")
    p = sub.add_parser("ask")
    p.add_argument("text"), p.add_argument("--why", default=""), p.add_argument("--options", default="", help="可以|不可以")
    sub.add_parser("asks"), sub.add_parser("inbox")
    sub.add_parser("close").add_argument("n", type=int)
    p = sub.add_parser("answered")
    p.add_argument("n", type=int), p.add_argument("text")
    sub.add_parser("wait").add_argument("--minutes", type=float, default=110)
    p = sub.add_parser("reply")
    p.add_argument("n", type=int), p.add_argument("text")
    p = sub.add_parser("open")
    p.add_argument("--restart", action="store_true", help="改过程序以后，重开服务"), p.add_argument("--quiet", action="store_true", help="只保证服务开着，不动 Orca 里的窗口")
    a = ap.parse_args()
    if a.cmd == "open":
        serve(a.restart)
        if not a.quiet:
            print(f"{show()}：{URL}")
        return
    with closing(Company()) as co:
        if a.cmd == "report":
            co.report(a.desk, a.text)
            print(f"{a.desk}：记下了")
        elif a.cmd == "pause":
            at = datetime.combine(date.today(), datetime.strptime(a.until, "%H:%M").time())
            at += timedelta(days=at < datetime.now())  # 写的时间已经过了，就是明天的
            co.pause(a.why.strip().rstrip("。"), at.isoformat(timespec="seconds"))
            print(f"记下了：{co.paused()}")
        elif a.cmd == "check":
            co.check(a.desk, a.system.strip(), a.result == "通过", a.why)
            left = [f"{s['n']} 号 {s['desk']} · {s['system']}" for s in co.sends()]
            print(f"{a.desk} · {a.system}：{a.result}，记下了" + (f"。还等着验收的：{'；'.join(left)}" if left else ""))
        elif a.cmd == "submit":
            print(f"排进送检表了，{co.send(a.desk, a.system.strip(), a.team.strip())} 号。质检会从表里拿；你接着做别的，不要干等，结论在作战室的“质检”那里")
        elif a.cmd == "sends":
            print("\n".join(f"{s['n']} 号 {s['desk']} · {s['system']}：{s['team']} {when(s['at'])} 送的，" + (f"{s['who']} {when(s['taken'])} 接手了" if s["taken"] else "还没有人接手") for s in co.sends()) or "没有等着验收的")
        elif a.cmd == "take":
            print("记下了，验完用 check 写结论" if co.take(a.n, a.who) else "没有这个还等着验收的编号")
        elif a.cmd == "ask":
            print(f"CEO 问题 {co.ask(a.text, a.why, a.options)}：放到作战室了")
        elif a.cmd == "asks":
            print("\n".join(f"{q['n']}. [{q['status']}] {q['text']}" + (f"\n   原话：{q['answer']}" if q["answer"] else "") for q in co.rows("SELECT * FROM asks ORDER BY n")) or "没有问过")
        elif a.cmd == "answered":
            print("记下了，页面上不再问" if co.answered(a.n, a.text) else "没有这个还在等回答的问题")
        elif a.cmd == "close":
            print("好，不问了" if co.shut(a.n) else "没有这个还在等回答的问题")
        elif a.cmd == "reply":
            m = co.conn.execute("SELECT * FROM mail WHERE n = ?", (a.n,)).fetchone() or sys.exit("没有这条留言")
            co.conn.execute("UPDATE mail SET seen = 1 WHERE n = ?", (a.n,))
            co.note(CEO, a.text, f"回:{a.n}", m["text"][:80])
            print("回了，页面上能看到")
        else:
            rows = wait(co, a.minutes) if a.cmd == "wait" else co.unread()
            print(lines(rows) if rows else "没有新留言")


if __name__ == "__main__":
    main()
