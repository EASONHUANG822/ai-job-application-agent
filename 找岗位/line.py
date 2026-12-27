"""投递线（/line）：岗位从找到、配简历、排队、几路同时填、核对到投成，这一刻各在哪。

全部直接读书记员的记录、投递记录和总表，不看谁的汇报。只读。
"""
from __future__ import annotations

import json
import re
import sqlite3
import statistics
import time
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta

import board
import boards
import company
import find_jobs
import manager

# 书记员记的每一步 → 页面上的五段
PHASE = {"打开网页": 0, "进申请入口": 0, "登录": 0, "读表单": 1, "填": 1, "大模型想答案": 1, "上传简历": 1, "提交前核对": 2, "总核对": 2, "等本人点": 2, "排队交": 3, "点提交": 3, "等验证码": 3, "等确认页": 4}
PHASES = ("打开网站", "填表", "两道核对", "提交", "等确认")
SAY = {"填": "正在填", "读表单": "看有哪些题", "大模型想答案": "问 Claude 答案", "提交前核对": "程序在核对", "总核对": "另一个 Claude 在核对整份", "等本人点": "等着交（真要你点会弹窗口叫你）", "排队交": "填好核对完了，排队交（验证码一份一份收）", "点提交": "点提交", "等验证码": "等邮箱验证码", "等确认页": "等网站说收到了"}
DID = {"submitted": "投成了", "blocked": "停下了，没有提交", "failed": "没投成", "unconfirmed": "没看到确认页面", "skip": "跳过了"}


def _runs(since: str) -> list[dict]:
    with closing(sqlite3.connect(f"{company.RUNS.resolve().as_uri()}?mode=ro", uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM runs WHERE mode = 'submit' AND est = 0 AND end >= ? ORDER BY end DESC", (since,))]


def lanes(b: board.Board, plan: dict) -> list[dict]:
    """几路同时在填，每一路是哪家、到哪一步。空着的也列出来，看得出并行开满没有。"""
    busy = [{"company": x["company"], "text": x["text"], "link": x["link"], "site": x["site"], "phase": PHASE.get(x["step"], 0), "step": SAY.get(x["step"], x["step"]),
             "since": datetime.fromisoformat(x["since"]).timestamp(), "step_at": datetime.fromisoformat(x["step_at"]).timestamp()} for x in company.filling(b) if x["real"]]
    return busy + [{} for _ in range(manager.lanes(plan) - len(busy))]


def why(reason: str) -> str:
    return re.sub(r"\s+", " ", company.plain_reason(reason))[:110]


def data() -> str:
    today = date.today().isoformat()
    with closing(board.Board()) as b:
        plan = manager.load_plan()
        runs = _runs(today)
        ok = [r for r in runs if r["status"] == "submitted"]
        jobs = {r["id"]: dict(r) for r in b.rows()}
        new = [r for r in jobs.values() if r["status"] == board.NEW]
        systems = set(company.rounds.MAIN[0].split(","))
        go = [r for r in manager.pick(b, plan, 999, trial="go")]
        queued = [dict(r) for r in b.rows(board.QUEUED)]
        ready = [*(r for r in queued if r["ats"] in systems), *(r for r in go if r["ats"] in systems)]
        sent, good = b.submitted_today(), b.done_today()
        now = [text for desk, text in company.running() if desk == "情报"]
        block = manager.auto_block(b, plan) or ("今天的上限用完了，过了 0 点自动接着投" if sent >= plan["每天投几个"] else "")
        with closing(sqlite3.connect(f"file:{find_jobs.AUTOAPPLY / 'data/jobagent.db'}?mode=ro", uri=True, timeout=2)) as adb:
            pulled = adb.execute("SELECT MAX(last_seen) FROM jobs").fetchone()[0]
        out = {
            "cap": plan["每天投几个"], "sent": sent, "good": len(good), "hour": sum(at >= (datetime.now() - timedelta(hours=1)).isoformat() for at in good),
            "each": round(statistics.median(r["seconds"] for r in ok)) if ok else 0, "block": block, "next": company.rounds.load().get("next", 0),
            "lanes": lanes(b, plan),
            "find": {"now": now, "today": sum(r["found_at"][:10] == today for r in jobs.values()), "pulled": datetime.fromisoformat(pulled).timestamp() if pulled else 0,
                     "scanned": boards.last().get("at", 0), "boards": boards.last().get("boards", 0)},
            # 等着配的分开数：程序投得进去的网站一来就配；别的网站还没打通，配了也投不出去，慢慢配（gate.later），本人以为是堆住了
            "match": {"waiting": sum(not r["advice"] and r["ats"] in systems for r in new), "shut": sum(not r["advice"] and r["ats"] not in systems for r in new), "fit": len(go)},
            "ready": [{"text": f"{r['company']} — {r['title']}", "link": r["url"]} for r in ready[:8]], "ready_n": len(ready),
            "walled": sum(r["ats"] == "workday" for r in go),
            "hours": _hours(good),
            "done": [{"at": datetime.fromisoformat(r["end"]).timestamp(), "ok": r["status"] == "submitted", "seconds": round(r["seconds"]), "text": f"{r['company']} — {r['title']}",
                      "say": DID.get(r["status"], r["status"]), "why": "" if r["status"] == "submitted" else why(r["reason"])} for r in runs[:14]]}
    return json.dumps(out, ensure_ascii=False)


def _hours(good: list[str]) -> list[dict]:
    """今天每个小时投成几份，到现在这个小时为止。空着的小时也写 0。"""
    n = Counter(int(at[11:13]) for at in good)
    return [{"h": h, "n": n[h]} for h in range(time.localtime().tm_hour + 1)]
