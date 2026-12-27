"""书记员 agent（督办手下）：把每一份试填和投递花了多久、每一步各花多久记下来，交给督办（flow.py）。只记录，不判断，不改任何东西。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/clerk.py list                  # 最近每份花了多久，时间花在哪
    EasonPilot/.venv/bin/python 找岗位/clerk.py show <岗位编号>        # 这个岗位每一次、每一步花了多久
    EasonPilot/.venv/bin/python 找岗位/clerk.py backfill [日志 …]     # 补上以前的（投递看总表的记录，试填要有当时的运行日志），注明“估的”

数字从哪来：填表程序每走到一步喊一声（EasonPilot 的 apply/timing.py），投递程序（apply_jobs.py）把它接到这里的 note()。
note() 是在投递的过程里被叫到的：要快，记不下来就算了，绝不能耽误投递。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import statistics
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "督办记录.db"  # 和督办用同一个文件，各用各的表
SUBMIT, TRIAL = "submit", "dry_run"
KIND = {SUBMIT: "投递", TRIAL: "试填"}
RESULT = {"submitted": "投成功", "dry_run": "填到底", "blocked": "停下了", "failed": "没填成", "skip": "跳过", "unconfirmed": "没看到确认", "retry": "稍后再试", "": "没做完就断了"}
# 以前的只知道这几个时间点，分不出每一步，所以用别的名字，不和真的量出来的混在一起
EST_FILL, EST_SEND = "打开到填完、核对完", "点提交到有结果"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (          -- 一次试填或投递
    job_id TEXT NOT NULL, start TEXT NOT NULL, mode TEXT NOT NULL, company TEXT NOT NULL, title TEXT NOT NULL, ats TEXT NOT NULL DEFAULT '',
    end TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
    step TEXT NOT NULL DEFAULT '', step_at TEXT NOT NULL DEFAULT '',  -- 现在在哪一步，从什么时候开始
    steps TEXT NOT NULL DEFAULT '{}',      -- 每一步一共几秒（JSON）
    seconds REAL NOT NULL DEFAULT 0, pid INTEGER NOT NULL DEFAULT 0,
    est INTEGER NOT NULL DEFAULT 0,        -- 1 = 以前的，照别处的时间估的
    PRIMARY KEY (job_id, start, mode)
);
"""


def connect(timeout: float = 5) -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=timeout, isolation_level=None)
    conn.row_factory = sqlite3.Row
    if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
        conn.execute("PRAGMA journal_mode = WAL")  # 督办在读的时候，投递也能写，不用等
    conn.execute("PRAGMA synchronous = OFF")  # 丢一条计时没关系，不为它等硬盘
    conn.executescript(SCHEMA)
    return conn


def note(rec: dict, est: bool = False) -> None:
    """记一次。同一次会来很多遍：开始、每换一步、结束，后来的盖掉先来的。最多等 0.2 秒，出错由 timing.py 接住。"""
    with closing(connect(0.2)) as conn:
        conn.execute("INSERT OR REPLACE INTO runs (job_id, start, mode, company, title, ats, end, status, reason, step, step_at, steps, seconds, pid, est) "
                     "VALUES (:job_id, :start, :mode, :company, :title, :ats, :end, :status, :reason, :step, :step_at, :steps, :seconds, :pid, :est)",
                     {**rec, "steps": json.dumps(rec["steps"], ensure_ascii=False), "seconds": sum(rec["steps"].values()), "est": int(est)})


def runs(since: str = "", job: str = "") -> list[dict]:
    """记过的，早的在前。还没有记录就是空的。"""
    if not DB_PATH.exists():
        return []
    with closing(sqlite3.connect(DB_PATH.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT * FROM runs WHERE start >= ? AND (? = '' OR job_id = ?) ORDER BY start", (since, job, job)).fetchall()
        except sqlite3.OperationalError:  # 文件是督办建的，还没有记过
            return []
    return [{**dict(r), "steps": json.loads(r["steps"])} for r in rows]


def alive(r: dict) -> bool:
    """还在做：没结束，而且那个程序还开着。被关掉的只留下一条没结束的，不算。"""
    if r["end"] or not r["pid"]:
        return False
    try:
        os.kill(r["pid"], 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


# ------------------------------------------------------------------ 写成话

def span(seconds: float) -> str:
    """5 分 20 秒 / 3 小时 5 分钟。"""
    s = round(seconds)
    if s < 60:
        return f"{s} 秒"
    if s < 600:
        return f"{s // 60} 分 {s % 60} 秒" if s % 60 else f"{s // 60} 分钟"
    m = round(s / 60)
    if m < 60:
        return f"{m} 分钟"
    h, m = divmod(m, 60)
    return (f"{h} 小时 {m} 分钟" if m else f"{h} 小时") if h < 48 else f"{round(h / 24)} 天"


def where(steps: dict, most: int = 4) -> str:
    """时间花在哪，多的在前。"""
    return "，".join(f"{name} {span(s)}" for name, s in sorted(steps.items(), key=lambda x: -x[1])[:most] if s >= 1)


def line(r: dict) -> str:
    """还在做的，把现在这一步也算进去。"""
    return (f"总共 {span(ago(r['start']) if alive(r) else r['seconds'])}" + ("（估的）" if r["est"] else "") + (f"：{where(r['steps'])}" if where(r["steps"]) else ""))


def ago(at: str, now: datetime | None = None) -> float:
    return ((now or datetime.now()) - datetime.fromisoformat(at)).total_seconds()


def now(most: int = 6) -> dict:
    """作战室组织图上的书记员：正在记哪一份，今天记了多少，最近几份各花了多久。读不到就是空的，不报错。"""
    try:
        today = runs(since=(datetime.now() - timedelta(days=1)).isoformat(timespec="seconds"))
        doing = [r for r in today if alive(r)]
        done = [r for r in today if r["end"]]
        mine = [r["seconds"] for r in done if r["start"][:10] == date.today().isoformat()]
        return {"doing": "正在记：" + "、".join(f"{r['company']}，已经 {span(s if (s := ago(r['start'])) < 60 else s // 60 * 60)}，在「{r['step']}」" for r in doing[:3]) + (f"，还有 {len(doing) - 3} 份" if len(doing) > 3 else "") if doing else "",
                "number": f"今天记了 {len(mine)} 份，中位 {span(statistics.median(mine))}" if mine else "",
                "found": [{"text": f"{r['company']} — {r['title']}", "note": f"{KIND.get(r['mode'], r['mode'])}{line(r)}", "at": r["end"][11:16]} for r in reversed(sorted(done, key=lambda r: r["end"])[-most:])]}
    except Exception:  # noqa: BLE001  组织图上少一块，不能让整页打不开
        return {"doing": "", "number": "", "found": []}


# ------------------------------------------------------------------ 补以前的

_START = re.compile(r"^(\d\d:\d\d:\d\d) (?:\S+ )?→ \[w\d+\] (.+?) — (.+)（[^（）]*简历）$")


def log_starts(path: Path) -> list[tuple[datetime, str, str]]:
    """运行日志里每一份是几点开始的：（时间，公司，岗位）。日志只写了几点，日期按文件最后改的那天往回推。"""
    last, out = datetime.fromtimestamp(path.stat().st_mtime), []
    for text in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if m := _START.match(text):
            at = datetime.combine(last.date(), datetime.strptime(m[1], "%H:%M:%S").time())
            out.append((at if at <= last + timedelta(seconds=1) else at - timedelta(days=1), m[2], m[3]))
    return out


def backfill(board_db: Path, auto_db: Path, logs: list[Path]) -> int:
    """补上以前的，返回补了几份。已经有的不动；不知道几点开始的补不了。"""
    def read(path: Path, sql: str) -> list[dict]:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(sql)]
    jobs = {r["id"]: r for r in read(auto_db, "SELECT id, company, title, ats FROM jobs")} | {r["id"]: r for r in read(board_db, "SELECT id, company, title, ats FROM jobs")}
    tries = read(auto_db, "SELECT id, job_id, at, mode, status, reason FROM attempts ORDER BY id")
    moves = read(board_db, "SELECT job_id, at, old, new FROM log ORDER BY n")
    have = {(r["job_id"], r["mode"]): [] for r in runs()}
    for r in runs():
        have[(r["job_id"], r["mode"])].append((r["start"], r["end"] or r["step_at"]))
    n = 0

    def add(a: dict, start: str, steps: dict) -> int:
        """a：结束时的那条投递记录。和已经记过的时间重叠，就是同一次。"""
        old = have.setdefault((a["job_id"], a["mode"]), [])
        if a["job_id"] not in jobs or any(s <= a["at"] and start <= e for s, e in old):
            return 0
        j = jobs[a["job_id"]]
        note({"job_id": j["id"], "company": j["company"], "title": j["title"], "ats": j["ats"], "mode": a["mode"], "start": start, "end": a["at"], "status": a["status"],
              "reason": (a["reason"] or "")[:300], "step": "", "step_at": a["at"], "steps": steps, "pid": 0}, est=True)
        old.append((start, a["at"]))
        return 1

    def secs(a: str, b: str) -> float:
        return ago(a, datetime.fromisoformat(b))
    for k, m in enumerate(moves):  # 投递：总表记了几点领走，EasonPilot 记了几点点的提交、几点有的结果
        if m["new"] != "投递中":
            continue
        until = next((x["at"] for x in moves[k + 1:] if x["job_id"] == m["job_id"]), "9999")
        mine = [a for a in tries if a["job_id"] == m["job_id"] and a["mode"] == SUBMIT and m["at"] <= a["at"] <= until]
        if ends := [a for a in mine if a["status"] != "submitting"]:
            click = next((a["at"] for a in mine if a["status"] == "submitting"), "")
            n += add(ends[-1], m["at"], {EST_FILL: secs(m["at"], click), EST_SEND: secs(click, ends[-1]["at"])} if click else {EST_FILL: secs(m["at"], ends[-1]["at"])})
    names = {(j["company"], j["title"]): i for i, j in jobs.items()}
    for path in logs:  # 试填：只有运行日志里写了几点开始
        for at, company, title in log_starts(path):
            start, late = at.isoformat(timespec="seconds"), (at + timedelta(minutes=30)).isoformat(timespec="seconds")
            a = next((a for a in tries if a["job_id"] == names.get((company, title)) and a["status"] != "submitting" and start <= a["at"] <= late), None)
            if a and a["mode"] == TRIAL:
                n += add(a, start, {EST_FILL: secs(start, a["at"])})
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").add_argument("--n", type=int, default=20)
    sub.add_parser("show").add_argument("job")
    sub.add_parser("backfill").add_argument("logs", nargs="*", type=Path)
    a = ap.parse_args()
    if a.cmd == "backfill":
        import board
        from jobagent import config
        print(f"补了 {backfill(board.DB_PATH, config.DB_PATH, a.logs)} 份以前的，都注明是估的")
        return
    rows = runs(job=a.job if a.cmd == "show" else "")
    for r in rows if a.cmd == "show" else rows[-a.n:]:
        state = RESULT.get(r["status"], r["status"]) if r["end"] else f"还在做，停在「{r['step']}」{span(ago(r['step_at']))}" if alive(r) else RESULT[""]
        print(f"{r['start'][5:16].replace('T', ' ')} {KIND.get(r['mode'], r['mode'])} {r['company']} — {r['title']}（{r['job_id']}）：{state}，{line(r)}")
        if a.cmd == "show":
            print("\n".join(f"    {name} {span(s)}" for name, s in r["steps"].items()))
    print(f"一共 {len(rows)} 份" if rows else "还没有记录")


if __name__ == "__main__":
    main()
