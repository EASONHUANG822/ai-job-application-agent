"""谁在干活（/team）：每个后台 agent 一行，写它这一刻在做什么、最近几步、今天一共做了多少步。

全部直接读它们自己的工作记录，不看谁的汇报，所以不会是旧话；被停下的写明几点停的。只读。
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

import board
import company
import flow

LAST = 7  # 每个列最近几步
MOVING = 180  # 多少秒内动过的，算正在干活
DAY = 24 * 3600  # 只列这么久以内动过的
SHOWN = {"工程部": "填表一组（修填错的题）", "Oracle 组": "填表二组（打通新网站）", "质检部": "检查一组（查改过的填表程序）", "质检二组": "检查二组（查新打通的网站）", "注册一组": "注册一组（新网站的注册登录）",
         "注册二组": "注册二组", "填表三组": "填表三组", "提速组": "提速组（打通新网站）", "情报组": "情报组（找岗位）", "做督办 agent": "督办组（做督办程序）", "做作战室页面": "作战室组（做作战室网页）"}
FILES = {"Read": "看文件", "Edit": "改文件", "Write": "写文件", "NotebookEdit": "改文件"}
TOOLS = {"WebSearch": "上网搜索", "WebFetch": "看网页", "Agent": "派出一个后台 agent", "SendMessage": "给别的 agent 发消息", "ToolSearch": "找能用的工具", "Skill": "看操作说明", "TaskStop": "停下一个后台任务", "Monitor": "等一件事做完"}
_counted: dict[str, tuple[int, int]] = {}  # 记录文件 → （数到哪儿了，一共几步）


def step(tool: dict) -> str:
    """它这一步在做什么，一句话：它自己写的说明（有的是英文）。没写说明的，只说是哪类动作，不把命令内容摆出来。"""
    name, given = str(tool.get("name") or ""), tool.get("input") or {}
    if name in FILES and given.get("file_path"):
        return f"{FILES[name]} {Path(str(given['file_path'])).name}"
    return str(given.get("description") or "")[:120] or TOOLS.get(name, "运行一条命令" if name == "Bash" else "用一个工具")


def _at(stamp: str) -> float:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def recent(path: Path) -> list[dict]:
    """最近几步，新的在前。只读记录的末尾。"""
    size, out = path.stat().st_size, []
    for back in (200_000, 4_000_000):  # 一条记录可以很长，先少读一点
        with path.open("rb") as f:
            f.seek(max(0, size - back))
            lines = f.read().split(b"\n")
        out = [{"at": _at(str(r.get("timestamp") or "")), "text": step(b)} for r in map(flow._entry, lines) if r and r["type"] == "assistant"
               and isinstance(c := (r.get("message") or {}).get("content"), list) for b in c if isinstance(b, dict) and b.get("type") == "tool_use"]
        if len(out) >= LAST or back >= size:
            break
    return out[-LAST:][::-1]


def steps(path: Path) -> int:
    """一共做了多少步。记录有一百多 MB，数过的不再数。"""
    seen, n = _counted.get(str(path), (0, 0))
    size = path.stat().st_size
    if size < seen:
        seen = n = 0
    if size > seen:
        with path.open("rb") as f:
            f.seek(seen)
            for line in f:
                if not line.endswith(b"\n"):
                    break  # 正写到一半，下次再数
                seen += len(line)
                n += line.count(b'"type":"tool_use"') if b'"type":"assistant"' in line else 0
        _counted[str(path)] = seen, n
    return n


def agents(now: float) -> list[dict]:
    out = []
    for meta in flow.SESSIONS.glob("*/subagents/*.meta.json"):
        path = meta.with_name(meta.name.replace(".meta.json", ".jsonl"))
        try:
            moved = path.stat().st_mtime
            if now - moved > DAY:
                continue
            m = json.loads(meta.read_text(encoding="utf-8"))
            did = recent(path)
            name, _, task = str(m.get("description") or "没写名字").partition("：")
            state = "关掉了" if name in flow.CLOSED else "停了" if m.get("stoppedByUser") else "做完了" if m.get("finished") else "在干活" if now - moved < MOVING else "没动静"
            out.append({"name": SHOWN.get(name, name), "task": task, "state": state, "at": did[0]["at"] if did else moved, "steps": steps(path), "did": did})
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda a: (a["state"] != "在干活", -a["at"]))


def me() -> dict:
    """CEO，也就是和本人说话的这个对话。"""
    with closing(company.Company()) as co:
        r = co.conn.execute("SELECT session FROM ceo").fetchone()
        told = company.ceo_now(co)
    path = flow.SESSIONS / f"{r['session']}.jsonl" if r else None
    did = recent(path) if path and path.exists() else []
    return {"state": "在干活" if told.get("busy") else "等你说话", "at": did[0]["at"] if did else 0, "steps": steps(path) if did else 0, "did": did}


def program(b: board.Board) -> dict:
    """投递程序：不是 agent，是这台电脑上定时跑的程序。今天的结果直接看投递记录。"""
    with closing(sqlite3.connect(f"{company.config.DB_PATH.as_uri()}?mode=ro", uri=True, timeout=2)) as conn:
        rows = conn.execute("SELECT a.at, a.status, j.company, j.title FROM attempts a LEFT JOIN jobs j ON j.id = a.job_id WHERE a.mode = 'submit' AND a.status != 'submitting' ORDER BY a.id DESC LIMIT ?", (LAST,)).fetchall()
    said = {"submitted": "投成了", "blocked": "停下了，没有提交", "failed": "没投成", "unconfirmed": "没看到确认页面", "skip": "跳过了"}
    did = [{"at": datetime.fromisoformat(at).timestamp(), "text": f"{said.get(status, status)}：{name} — {title}"} for at, status, name, title in rows]
    busy = company.filling(b)
    return {"state": "在投" if busy else "停着", "now": [f"{x['text']}（{x['step']}）" for x in busy], "did": did, "today": len(b.done_today()), "next": company.rounds.load().get("next", 0)}


def data() -> str:
    with closing(board.Board()) as b:
        return json.dumps({"me": me(), "program": program(b), "agents": agents(time.time())}, ensure_ascii=False)
