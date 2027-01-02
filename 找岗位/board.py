"""岗位总表：找岗位 agent、投递 agent 和本人读写的同一张表（岗位总表.db）。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/board.py                        # 打开网页版总表 http://127.0.0.1:8765
    EasonPilot/.venv/bin/python 找岗位/board.py list 待投               # 列出某个状态的岗位
    EasonPilot/.venv/bin/python 找岗位/board.py mark <ID> 待投          # 改状态（只在本人说了以后）

谁能改什么：
    找岗位 agent   加新岗位（新找到），把关闭的改成 已关闭
    配简历 agent   只写建议和简历，不改状态
    大总管         新找到 → 待投（本人同意的名单）/ 不投（本人说的）；网页和面板上没有这两个按钮
    本人           投递后的 没确认、没投成、需手动投 由本人了结
    投递 agent     待投 → 投递中 → 投递成功 / 没投成 / 没确认 / 需手动投
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "岗位总表.db"
LOG = HERE / "找岗位.log"
PORT = 8765

NEW, QUEUED, APPLYING, DONE, UNSURE, FAILED, MANUAL, BY_HAND, DROPPED, CLOSED = STATUSES = (
    "新找到", "待投", "投递中", "投递成功", "没确认", "没投成", "需手动投", "已手动投", "不投", "已关闭")
# 本人能做的改动：现在的状态 → {改成: 按钮上的字}
USER_MOVES = {
    NEW: {QUEUED: "要投", BY_HAND: "我自己投了", DROPPED: "不投"},  # 中间那个只在 /mine 上有：程序投不了的，投完点一下
    QUEUED: {NEW: "先不投"},
    UNSURE: {DONE: "确认投成功了", QUEUED: "没投成，再投一次"},
    FAILED: {QUEUED: "再投一次", BY_HAND: "我自己投了", DROPPED: "不投"},
    MANUAL: {BY_HAND: "我自己投了", QUEUED: "再自动投一次", DROPPED: "不投"},  # 比如补上了必填题的答案
    DROPPED: {NEW: "放回来"},
}
BY_HAND_SOURCE = "本人的 Google 投递表"  # sheet.py 从那里加进来的岗位：没有 JD，只有本人记的内容
SCREEN = {"eligible": "符合要求", "unsure": "要求需确认", "skip": "要求不符", "pending": "要求未核对", "web": "要求未核对"}

JD_WORDS = re.compile(r"(?i)responsib|qualific|requirement|experience|skills|degree|bachelor|master")


def shared(old: str, new: str) -> float:
    """原来的正文有多少还在新读到的里面，0 到 1（按连着的五个词数）。"""
    a, b = ({" ".join(w[i:i + 5]) for i in range(max(1, len(w) - 4))} for w in (re.findall(r"\w+", t.lower()) for t in (old, new)))
    return len(a & b) / len(a)


def lost(r, new: str) -> bool:
    """复查时读到的不是正文，是登录页、填表页、菜单页：原来核对过的正文几乎一句都不在了，写职责和要求的字也更少。
 盖掉了三十几份；没了正文，认不出 ERGO | 某公司 | MEAG 的两个就是投过的那两个，又去投了一次。"""
    kinds = lambda t: len({w.lower() for w in JD_WORDS.findall(t)})  # noqa: E731
    read = r["jd"] and r["hard"] and json.loads(r["hard"])["verdict"] != "没读到正文"  # gate.NOJD；这个文件也单独当网页跑，不读 gate
    return bool(read) and (kinds(new) < kinds(r["jd"]) and shared(r["jd"], new) < 0.3 or _shrunk(r["jd"], new))


def _shrunk(old: str, new: str) -> bool:
    """新读到的只是原来正文的一部分：几乎每一句原来都有，字少了一成五以上。官网一时没读到，改读公开转载，转载少了“要求”那一段；
    Windy City Fieldhouse 写着做到九月中、每天要有车，原来在等本人定，少了这几句就判成“符合”，自己投出去了。"""
    return len(new) < len(old) * 0.85 and shared(new, old) >= 0.9


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, category TEXT NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL, location TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL, ats TEXT NOT NULL, site TEXT NOT NULL DEFAULT '', posted INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', fit INTEGER, applied_before INTEGER NOT NULL DEFAULT 0,
    jd TEXT NOT NULL DEFAULT '', problem TEXT NOT NULL DEFAULT '', found_at TEXT NOT NULL, checked_at TEXT NOT NULL,
    status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', status_at TEXT NOT NULL,
    trial TEXT NOT NULL DEFAULT '',       -- 最近一次试填（没有提交）的结果
    advice TEXT NOT NULL DEFAULT '',      -- 下面四列由 tag.py 写：建议投 / 先确认 / 不建议投 / 没读到 JD，理由在 note
    final_check TEXT NOT NULL DEFAULT '', -- 总核对 agent 最近一次的结论（final_check.py 写）
    resume TEXT NOT NULL DEFAULT '', resume_key TEXT NOT NULL DEFAULT '', resume_why TEXT NOT NULL DEFAULT '',  -- 用哪份简历，为什么
    term TEXT NOT NULL DEFAULT '', term_why TEXT NOT NULL DEFAULT '',  -- 夏季实习 / 日常实习 / 时间没写明，和依据（season.py 写）
    deadline TEXT NOT NULL DEFAULT '', deadline_why TEXT NOT NULL DEFAULT '',  -- 申请截止日期 2027-01-31 和原文，没写就是空的（deadline.py 写）
    hard TEXT NOT NULL DEFAULT '',        -- 硬性条件核对的结论（JSON，gate.py 写）；空的 = 还没核对，不会拿去投
    sponsor TEXT NOT NULL DEFAULT '', sponsor_info TEXT NOT NULL DEFAULT ''  -- 担保等级 A–E，和依据（JSON：JD 原句、公司申报记录、要问的；sponsor.py 写）
);
CREATE TABLE IF NOT EXISTS vetoes (       -- 提交前核对否决过的：fix 空着就不再投，写明改了什么才放行（release）
    n INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, at TEXT NOT NULL, why TEXT NOT NULL, fix TEXT NOT NULL DEFAULT '', fixed_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS log (          -- 每次状态变化：什么时候、谁、从什么改成什么
    n INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, at TEXT NOT NULL, who TEXT NOT NULL,
    old TEXT NOT NULL, new TEXT NOT NULL, reason TEXT NOT NULL DEFAULT ''
);
"""


# 提交前的两道核对说的“不”。某公司否决两次，第三次碰巧放行就交了：不改就不能再投
VETO = re.compile("总核对 agent 发现问题|提交前总核对没通过")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Board:
    def __init__(self, path: Path | None = None):
        self.conn = sqlite3.connect(path or DB_PATH, timeout=30, isolation_level=None)  # 每条语句立即生效；多步的自己开事务
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL")  # 网页在读的时候，两个 agent 也能写
        self.conn.executescript(SCHEMA)
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(jobs)")}
        for col in {"final_check", "advice", "resume", "resume_key", "resume_why", "term", "term_why", "deadline", "deadline_why", "sponsor", "sponsor_info", "hard"} - have:  # 以前建的表没有标签这几列
            try:
                self.conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            except sqlite3.OperationalError:  # 另一个程序刚刚加上了
                if col not in {r["name"] for r in self.conn.execute("PRAGMA table_info(jobs)")}:
                    raise

    def close(self) -> None:
        self.conn.close()

    def get(self, jid: str):
        return self.conn.execute("SELECT * FROM jobs WHERE id = ?", (jid,)).fetchone()

    def rows(self, *statuses: str) -> list[sqlite3.Row]:
        where = f"WHERE status IN ({','.join('?' * len(statuses))})" if statuses else ""
        return self.conn.execute(f"SELECT * FROM jobs {where} ORDER BY status_at, rowid", statuses).fetchall()

    def counts(self) -> Counter:
        return Counter(dict(self.conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()))

    # ---------------------------------------------------------------- 找岗位 agent

    def add(self, j: dict) -> bool:
        """加入新岗位，或刷新已有岗位的资料。不动已有岗位的状态。返回是不是新的。"""
        from jobagent.rules import real_site  # 用的时候才读：这个文件也单独当网页跑
        t = now()
        info = {k: j.get(k) or "" for k in ("category", "company", "title", "location", "url", "ats", "site", "source", "stage", "note", "problem")}
        info["url"] = real_site(info["url"])  # 甲骨文的测试网站换成正式的：投到那里公司收不到
        info |= {"posted": j.get("posted") or 0, "fit": j.get("fit"), "applied_before": int(bool(j.get("applied"))), "checked_at": t}
        old = self.get(j["id"])
        if j.get("jd") and not (old and lost(old, j["jd"])):
            info["jd"] = j["jd"]  # 这次没读到，就留着以前读到的
            if old and old["status"] == NEW and old["hard"] and old["jd"] != j["jd"] and shared(old["jd"], j["jd"]) < 0.8:
                info["hard"] = ""  # 正文换了，旧结论不算数：tag.py 重新核对完才会被挑去投
        if old:
            self.conn.execute(f"UPDATE jobs SET {', '.join(f'{k} = :{k}' for k in info)} WHERE id = :id", {**info, "id": j["id"]})
            return False
        info |= {"id": j["id"], "found_at": t, "status": NEW, "status_at": t}
        self.conn.execute(f"INSERT INTO jobs ({', '.join(info)}) VALUES (:{', :'.join(info)})", info)
        return True

    # ---------------------------------------------------------------- 状态

    def move(self, jid: str, new: str, who: str, reason: str = "", only_from: tuple = (), limit: int | None = None) -> bool:
        """改状态并记一笔。only_from：现在必须是其中之一，否则不改（别人刚改过）。limit：今天已提交的加正在投的到了这么多，也不改。"""
        if new not in STATUSES:
            raise ValueError(f"没有这个状态：{new}")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            r = self.get(jid)
            if r is None or (only_from and r["status"] not in only_from) or (limit is not None and self.submitted_today() + self.counts()[APPLYING] >= limit):
                self.conn.execute("ROLLBACK")
                return False
            t = now()
            self.conn.execute("UPDATE jobs SET status = ?, reason = ?, status_at = ? WHERE id = ?", (new, reason, t, jid))
            self.conn.execute("INSERT INTO log (job_id, at, who, old, new, reason) VALUES (?, ?, ?, ?, ?, ?)",
                              (jid, t, who, r["status"], new, reason))
            self.conn.execute("COMMIT")
            return True
        except BaseException:
            if self.conn.in_transaction:
                self.conn.execute("ROLLBACK")
            raise

    def veto(self, jid: str, why: str) -> None:
        if VETO.search(why or "") and self.vetoed(jid) != why:
            self.conn.execute("INSERT INTO vetoes (job_id, at, why) VALUES (?, ?, ?)", (jid, now(), why))

    def vetoed(self, jid: str) -> str:
        """核对否决的理由，还没写明改了什么的；没有就是空的。"""
        r = self.conn.execute("SELECT why FROM vetoes WHERE job_id = ? AND fix = '' ORDER BY n DESC LIMIT 1", (jid,)).fetchone()
        return r["why"] if r else ""

    def all_vetoed(self) -> set[str]:
        return {r["job_id"] for r in self.conn.execute("SELECT DISTINCT job_id FROM vetoes WHERE fix = ''")}

    def release(self, jid: str, fix: str) -> bool:
        """改好了，可以再投：写明改了什么，清掉试填记录。只管还没投的。"""
        if not fix.strip():
            raise ValueError("要写明改了什么")
        self.conn.execute("UPDATE vetoes SET fix = ?, fixed_at = ? WHERE job_id = ? AND fix = ''", (fix, now(), jid))
        return self.conn.execute("UPDATE jobs SET trial = '' WHERE id = ? AND status = ?", (jid, NEW)).rowcount == 1

    def user_move(self, jid: str, new: str, who: str = "本人") -> bool:
        olds, r = tuple(old for old, moves in USER_MOVES.items() if new in moves), self.get(jid)
        if not olds or r is None:
            return False
        if new == QUEUED and how_to_apply(r["ats"], r["url"]) == "manual":  # 不用等投递 agent 来退回
            return self.move(jid, MANUAL, who, "这个网站要登录或人机验证，只能自己投", only_from=olds)
        if not self.move(jid, new, who, only_from=olds):
            return False
        if new == QUEUED and who.startswith("本人"):  # 他看着理由还要投，听他的；程序自己排的不算
            self.conn.execute("UPDATE vetoes SET fix = ?, fixed_at = ? WHERE job_id = ? AND fix = ''", (f"{who}要投", now(), jid))
        return True

    def claim(self, jid: str | None = None, limit: int | None = None) -> sqlite3.Row | None:
        """投递 agent 领一个待投的岗位（先点的先投）。几个程序同时领，同一个岗位也只会被领走一次，合起来也不会超过每日上限。"""
        for r in self.rows(QUEUED):
            if (jid is None or r["id"] == jid) and self.move(r["id"], APPLYING, "投递 agent", only_from=(QUEUED,), limit=limit):
                return self.get(r["id"])
        return None

    def ammo(self) -> int:
        """弹药：投递 agent 真能自动投的还有几家（manager.stock 里写了哪些不算）。"""
        import manager  # 它要用到这个文件，所以用的时候才读
        return manager.stock(self)

    def submitted_today(self) -> int:
        """今天投递 agent 点过提交的个数：没确认的也算，它可能已经投出去了。"""
        return self.conn.execute("SELECT COUNT(DISTINCT job_id) FROM log WHERE who = '投递 agent' AND new IN (?, ?) AND at >= ?",
                                 (DONE, UNSURE, f"{datetime.now():%Y-%m-%d}")).fetchone()[0]

    def done_today(self) -> list[str]:
        """今天点过提交、现在是投递成功的，各自第一次点提交的时间。给人看“今天投成几份”用；名额照旧看 submitted_today。"""
        return [r[0] for r in self.conn.execute("SELECT MIN(l.at) FROM log l JOIN jobs j ON j.id = l.job_id WHERE l.who = '投递 agent' AND l.new IN (?, ?) AND l.at >= ? AND j.status = ? GROUP BY l.job_id",
                                                (DONE, UNSURE, f"{datetime.now():%Y-%m-%d}", DONE))]

    def export(self) -> Path:
        """岗位总表.csv：给 Excel 看的副本。改它不会改总表。"""
        path = DB_PATH.with_suffix(".csv")
        import sponsor
        part = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}")  # 写好再整份换上：试填和投递可能同时在写
        with part.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["状态", "状态时间", "结果说明", "总核对", "建议", "建议理由", "用哪份简历", "为什么用这份", "实习时间", "时间依据", "截止日期", "担保等级", "担保依据", "分组", "分类", "公司", "岗位", "地点", "要求", "匹配分（参考）",
                        "公司官网", "投递链接", "JD", "ID"])
            for r in self.rows():
                row = [r["status"], r["status_at"].replace("T", " "), r["reason"], r["final_check"], r["advice"], r["note"], r["resume"], r["resume_why"],
                       r["term"], r["term_why"], r["deadline"], r["sponsor"], json.loads(r["sponsor_info"])["why"] if r["sponsor"] else "",
                       sponsor.group(r) if r["sponsor"] else "", r["category"], r["company"], r["title"], r["location"],
                       SCREEN[r["stage"]], "" if r["fit"] is None else r["fit"], r["site"], r["url"], r["jd"][:30000], r["id"]]
                w.writerow([f"'{v}" if str(v).startswith(("=", "+", "-", "@")) else v for v in row])  # Excel 不当成公式
        os.replace(part, path)
        return path


# ------------------------------------------------------------------ 弹药不够就去找

def low_water() -> int:
    import yaml
    return yaml.safe_load((HERE / "岗位分类.yaml").read_text(encoding="utf-8"))["低于多少个就去找"]


def resting() -> bool:
    """连着 10 小时没找到新的，这一天先不找（rounds.look 记的）。"""
    try:
        return time.time() < json.loads((HERE / "自动开始.json").read_text(encoding="utf-8")).get("look_rest", 0)
    except (OSError, ValueError):
        return False


def refill_if_low(b: Board) -> bool:
    """弹药低于下限时，在后台找岗位、配简历（manager.py refill）。一小时最多一次：找不到更多的时候不反复去试。"""
    if b.ammo() >= low_water() or (LOG.exists() and time.time() - LOG.stat().st_mtime < 3600) or resting():
        return False
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"\n===== {now()} 弹药不够，去找新岗位\n")
        log.flush()
        subprocess.Popen([sys.executable, "-B", str(HERE / "manager.py"), "refill"], stdout=log, stderr=log,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    return True


# ------------------------------------------------------------------ 网页版

def how_to_apply(ats: str, url: str = "") -> str:
    """auto 能自动投 / account 自动投但要注册账号 / manual 只能自己投。名单在 EasonPilot 的 settings.yaml。
    同一个系统里有的公司让程序进、有的不让（Oracle）：试填通过的公司网址写在 allowed_sites，单独放行。"""
    global _UNSUPPORTED, _LET_IN
    if _UNSUPPORTED is None:
        import yaml
        cfg = yaml.safe_load((HERE.parent / "EasonPilot/config/settings.yaml").read_text(encoding="utf-8"))
        _UNSUPPORTED = set(cfg["applying"].get("unsupported") or []) | {"lever", "list"}  # Lever 点提交会弹找图片的人机验证，本人也点不过去；list：链接只到公司的招聘列表页（sheet.py）
        _LET_IN = set(cfg["applying"].get("allowed_sites") or [])
    return "manual" if ats in _UNSUPPORTED and (urlsplit(url).hostname or "") not in _LET_IN else "account" if ats == "workday" else "auto"


_UNSUPPORTED: set | None = None
_LET_IN: set = set()
_SHOWN = ("id", "category", "company", "title", "location", "url", "site", "note", "fit", "applied_before", "problem", "status", "reason",
          "status_at", "trial", "final_check", "found_at", "advice", "resume", "resume_why", "term", "term_why", "deadline", "deadline_why", "sponsor")


def page_rows(b: Board) -> list[dict]:
    import sponsor
    return [{**{k: r[k] for k in _SHOWN}, "group": sponsor.group(r) if r["sponsor"] else "", "sponsor_info": json.loads(r["sponsor_info"] or "null"), "screen": "" if r["source"] == BY_HAND_SOURCE else SCREEN[r["stage"]], "noted": r["source"] == BY_HAND_SOURCE, "how": how_to_apply(r["ats"], r["url"]), "has_jd": bool(r["jd"]),
             "moves": {} if r["status"] == NEW else {k: v for k, v in USER_MOVES.get(r["status"], {}).items()
                       if not (r["status"] == MANUAL and k == QUEUED and how_to_apply(r["ats"], r["url"]) == "manual")}} for r in b.rows()]


class Handler(BaseHTTPRequestHandler):
    token = os.environ.pop("ROOM_TOKEN", "") or secrets.token_urlsafe(24)  # 自己重开时沿用原来的，开着的页面不用刷新。 只有这个网页自己能改状态，别的网站发来的请求没有它

    def _send(self, body: str | bytes, kind: str = "application/json", code: int = 200) -> None:
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        for k, v in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"),
                     ("X-Frame-Options", "SAMEORIGIN"), ("Referrer-Policy", "no-referrer")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _local(self) -> bool:
        port = self.server.server_address[1]
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self._send("{}", code=403)
        return False

    def do_GET(self) -> None:
        if not self._local():
            return
        if self.path == "/room":  # 作战室（company.py）
            return self._send((HERE / "room.html").read_text(encoding="utf-8").replace("__TOKEN__", self.token), "text/html")
        if self.path == "/room/data":
            import company
            return self._send(json.dumps(company.page_data(), ensure_ascii=False))
        if self.path == "/room/live":
            import company
            return self._live(company.latest, "room.html")
        if self.path == "/team":  # 谁在干活（team.py），只读
            return self._send((HERE / "team.html").read_text(encoding="utf-8"), "text/html")
        if self.path == "/line":  # 投递线（line.py），只读
            return self._send((HERE / "line.html").read_text(encoding="utf-8"), "text/html")
        if self.path == "/line/live":
            import line
            return self._live(line.data, "line.html")
        if self.path == "/team/live":
            import team
            return self._live(team.data, "team.html")
        if self.path == "/sent" or self.path.startswith(("/sent/", "/sent.")):  # 已投的岗位（sent.py），只读
            return self._sent()
        if self.path == "/mine":  # 程序投不了、要本人自己投的（mine.py）
            return self._send((HERE / "mine.html").read_text(encoding="utf-8").replace("__TOKEN__", self.token), "text/html")
        with closing(Board()) as b:
            if self.path == "/mine/data":
                import mine
                self._send(json.dumps(mine.rows(b), ensure_ascii=False))
            elif self.path == "/":
                self._send((HERE / "board.html").read_text(encoding="utf-8").replace("__TOKEN__", self.token), "text/html")
            elif self.path == "/rows":
                self._send(json.dumps({"statuses": STATUSES, "rows": page_rows(b), "ammo": b.ammo(), "low": low_water()}, ensure_ascii=False))
            elif self.path == "/mail" and (pages := sorted((HERE / "邮件汇报").glob("????-??-??.html"))):  # mail_report.py 写的，最近一天的
                self._send(pages[-1].read_text(encoding="utf-8"), "text/html")
            elif self.path.startswith("/jd/") and (r := b.get(self.path[4:])):
                self._send(r["jd"], "text/plain")
            else:
                self._send("{}", code=404)

    def _live(self, data, page: str) -> None:
        """作战室、谁在干活的实时更新：连着不断，有变化就把新数据推过去；没变化也每秒报一声，页面才知道没断。
        算不出来的时候不报，页面就会写“断开了”，不会拿旧的当新的。"""
        self.send_response(200)
        for k, v in (("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store"), ("X-Accel-Buffering", "no")):
            self.send_header(k, v)
        self.end_headers()
        old = ""
        try:
            while True:
                try:
                    new, look = data(), (HERE / page).stat().st_mtime_ns
                except Exception as e:  # noqa: BLE001  正好撞上别人在写，下一秒再来
                    print(f"{now()} 实时更新这一次没算出来：{type(e).__name__}", flush=True)
                    new = look = ""
                if new and new != old:
                    self.wfile.write(f"data: {new}\n\n".encode())
                    old = new
                self.wfile.write(f"event: tick\ndata: {look}\n\n".encode() if look else b": \n\n")  # 后面这种页面收不到，只用来发现对方走了
                self.wfile.flush()
                time.sleep(1)
        except OSError:
            return  # 页面关了

    def _sent(self) -> None:
        if self.path == "/sent":
            return self._send((HERE / "sent.html").read_text(encoding="utf-8"), "text/html")
        import sent
        with closing(Board()) as b, closing(sent.DB(sent.config.DB_PATH)) as adb:
            if self.path == "/sent/data":
                return self._send(json.dumps(sent.rows(b, adb), ensure_ascii=False))
            if self.path == "/sent.csv":
                return self._send(sent.table(b, adb), "text/csv")
            if m := re.fullmatch(r"/sent/one/(\w{1,40})", self.path):
                return self._send(json.dumps(sent.one(adb, m[1]), ensure_ascii=False))
            if (m := re.fullmatch(r"/sent/shot/(\d{1,9})/(\d{1,3})", self.path)) and (png := sent.shot(adb, int(m[1]), int(m[2]))):
                return self._send(png, "image/png")
        self._send("{}", code=404)

    def do_POST(self) -> None:
        if not self._local():
            return
        if self.path not in ("/move", "/room/say", "/room/voice", "/room/voice/warm") or not secrets.compare_digest(self.headers.get("X-Token", ""), self.token):
            return self._send("{}", code=403)
        if self.path == "/room/say":
            return self._say()
        if self.path == "/room/voice":
            return self._voice()
        if self.path == "/room/voice/warm":  # 刚点了麦克风：趁说话的工夫把识别程序开起来
            import hearing
            hearing.EAR.warm()
            return self._send("{}")
        try:
            want = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 200_000)))
            ids, new = [str(i) for i in want["ids"]], str(want["to"])
        except (ValueError, KeyError, TypeError):
            return self._send("{}", code=400)
        with closing(Board()) as b:
            moved = sum([b.user_move(jid, new) for jid in ids])
            if moved:
                b.export()
                refill_if_low(b)
        self._send(json.dumps({"moved": moved}), code=200 if moved else 409)

    def _say(self) -> None:
        """作战室里本人说的一句话：只记下来，不改岗位状态。"""
        import company
        try:
            want = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 20_000)))
            ref, text = str(want["ref"]), str(want["text"]).strip()
        except (ValueError, KeyError, TypeError):
            return self._send("{}", code=400)
        if not text or len(text) > company.MOST:
            return self._send("{}", code=400)
        ok = company.page_said(ref, text)
        self._send(json.dumps({"ok": ok}), code=200 if ok else 409)

    def _voice(self) -> None:
        """作战室的语音输入：录音转成文字还给网页，填进输入框，由本人看过再发。录音不存盘，也不写日志。"""
        import company
        kind, size = self.headers.get("Content-Type", "").split(";")[0].strip().lower(), self.headers.get("Content-Length", "")
        if not kind.startswith("audio/"):
            return self._send("{}", code=415)
        if not (size.isascii() and size.isdigit() and int(size)):
            return self._send("{}", code=400)
        if int(size) > company.SOUND:
            return self._send("{}", code=413)
        try:
            text = company.hear(self.rfile.read(int(size)))
        except Exception as e:  # noqa: BLE001  识别出错：说一句人话，不把细节和录音写出去
            print(f"{now()} 语音转文字没成功：{type(e).__name__}", flush=True)
            return self._send(json.dumps({"error": "语音没转成文字，再说一次；还不行就先打字"}, ensure_ascii=False), code=502)
        self._send(json.dumps({"text": text} if text else {"error": company.UNHEARD}, ensure_ascii=False), code=200 if text else 422)

    def log_message(self, *a) -> None:
        pass


def _versions() -> tuple:
    return tuple(sorted((p.name, p.stat().st_mtime_ns) for p in HERE.glob("*.py") if not p.name.startswith("test_")))


def keep_fresh(nap: float = 3) -> None:
    """程序改过就自己重开。不重开的话，新的规则配旧的程序会报错，作战室就打不开了。
    新程序读得进来才重开；读不进来（正改到一半）就继续用旧的。"""
    old = _versions()
    while True:
        time.sleep(nap)
        new = _versions()
        if new == old or new != (time.sleep(nap), _versions())[1]:  # 还在改，等停下来
            continue
        old = new
        if subprocess.run([sys.executable, "-B", "-c", "import board, company"], cwd=HERE, capture_output=True).returncode == 0:
            os.environ["ROOM_TOKEN"] = Handler.token
            os.execv(sys.executable, [sys.executable, "-B", str(HERE / "board.py"), *sys.argv[1:]])


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    sv = sub.add_parser("serve", help="打开网页版总表（默认）")
    sv.add_argument("--port", type=int, default=PORT)
    ls = sub.add_parser("list", help="列出岗位")
    ls.add_argument("status", nargs="?", choices=STATUSES)
    mk = sub.add_parser("mark", help="替本人改状态：只在本人说了以后用")
    mk.add_argument("id")
    mk.add_argument("status", choices=STATUSES)
    rl = sub.add_parser("release", help="没填完的、被核对否决的改好了，放回去再投：要写明改了什么")
    rl.add_argument("id", nargs="+")
    rl.add_argument("--fix", required=True)
    a = ap.parse_args()
    if a.cmd in (None, "serve"):
        port = getattr(a, "port", PORT)
        print(f"岗位总表：http://127.0.0.1:{port}（按 Ctrl+C 关闭）", flush=True)
        threading.Thread(target=keep_fresh, daemon=True).start()
        try:
            ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
        except KeyboardInterrupt:
            return
    with closing(Board()) as b:
        if a.cmd == "list":
            for r in b.rows(*([a.status] if a.status else [])):
                print(f"{r['id']} [{r['status']}] {r['company']} — {r['title']}" + (f"：{r['reason']}" if r["reason"] else ""))
            print("，".join(f"{s} {n}" for s in STATUSES if (n := b.counts()[s])))
        elif a.cmd == "release":
            print("，".join(f"{i} {'放回去了' if b.release(i, a.fix) else '没有放回：不是“新找到”'}" for i in a.id))
        elif a.cmd == "mark":
            if not b.user_move(a.id, a.status, who="本人（在聊天里说的）"):
                r = b.get(a.id)
                sys.exit(f"不能改成 {a.status}：" + (f"现在是 {r['status']}，可以改成 {'、'.join(USER_MOVES.get(r['status'], {})) or '（无）'}" if r else "没有这个岗位"))
            b.export()
            print(f"{a.id} → {a.status}")


if __name__ == "__main__":
    main()
