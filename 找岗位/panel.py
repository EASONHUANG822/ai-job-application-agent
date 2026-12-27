"""给 Claude 侧边面板用的接口：读总表的一页，或替本人点一次按钮。输出都是一行 JSON。

    EasonPilot/.venv/bin/python 找岗位/panel.py show --view new --advice 建议投 --resume 数据科学 --page 0
    EasonPilot/.venv/bin/python 找岗位/panel.py move <ID> 待投

能改哪些状态和网页版一样。面板上不选投哪个，那是跟大总管说（manager.py）。这里没有、也不要加“提交”：真的提交只走 apply_jobs.py --submit，由本人在对话里说。
"""
from __future__ import annotations

import argparse
import json
import subprocess
from contextlib import closing
from datetime import date

import board
import season

PER_PAGE = 8
# 面板上的几类 → 总表的状态
VIEWS = {"new": (board.NEW,), "queued": (board.QUEUED, board.APPLYING), "todo": (board.UNSURE, board.MANUAL, board.FAILED),
         "done": (board.DONE, board.BY_HAND), "dropped": (board.DROPPED,)}
SORTS = ("advice", "found", "deadline", "fit")  # 建议优先 / 最新找到 / 快截止的 / 合适度；只改顺序，不隐藏岗位
ORDER = {"建议投": 0, "先确认": 1, "没读到 JD": 2, "": 3, "不建议投": 4}
PROGRAMS = {"find_jobs.py": "正在找岗位", "tag.py": "正在读 JD、配简历", "apply_jobs.py --submit": "正在投递", "apply_jobs.py --trial": "正在试填", "manager.py rehearse": "正在批量试填"}


def running() -> list[str]:
    out = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True).stdout.decode("utf-8", "replace")
    mine = [line for line in out.splitlines() if line.split(" ")[0].lower().rsplit("/", 1)[-1].startswith("python")]
    return [text for name, text in PROGRAMS.items() if any(name in line for line in mine)]


def in_order(rows: list[dict], how: str) -> list[dict]:
    """没写截止日期的排在写了的后面，已经过期的排最后；没有匹配分的排在有分的后面。"""
    today = date.today().isoformat()
    rows = sorted(rows, key=lambda r: r["found_at"], reverse=True)
    if how == "deadline":
        rows.sort(key=lambda r: (1 if not r["deadline"] else 2 if r["deadline"] < today else 0, r["deadline"]))
    elif how == "fit":
        rows.sort(key=lambda r: -1 if r["fit"] is None else r["fit"], reverse=True)
    elif how == "advice":
        rows.sort(key=lambda r: (ORDER.get(r["advice"], 3), bool(r["applied_before"])))
    return rows


def show(b: board.Board, view: str, advice: str, resume: str, page: int, term: str = "", sort: str = "advice") -> dict:
    counts = b.counts()
    rows = [r for r in board.page_rows(b) if r["status"] in VIEWS[view]]
    if view == "new" or sort != "advice":  # 别的几类没选排序时，保持总表的顺序（按状态时间）
        rows = in_order(rows, sort)
    terms = {t: sum(r["term"] == t for r in rows) for t in season.TERMS}
    rows = [r for r in rows if not term or r["term"] == term]
    options = {k: sorted({r[k] for r in rows if r[k]}, key=lambda v: (ORDER.get(v, 3), v)) for k in ("advice", "resume")}
    rows = [r for r in rows if (not advice or r["advice"] == advice) and (not resume or r["resume"] == resume)]
    pages = max(1, -(-len(rows) // PER_PAGE))
    page = min(max(page, 0), pages - 1)
    keep = ("id", "company", "title", "location", "url", "advice", "note", "resume", "resume_why", "status", "reason", "trial", "final_check", "how", "moves", "term", "term_why",
            "fit", "found_at", "deadline", "deadline_why")
    shown = [{**{k: r[k] for k in keep}, "applied_before": bool(r["applied_before"])} for r in rows[page * PER_PAGE:(page + 1) * PER_PAGE]]
    current = b.rows(board.APPLYING)
    return {"ok": True, "running": running(), "current": f"{current[0]['company']} — {current[0]['title']}" if current else "",
            "counts": {v: sum(counts[s] for s in ss) for v, ss in VIEWS.items()}, "ammo": b.ammo(), "submitted_today": b.submitted_today(),
            "options": options, "terms": terms, "total": len(rows), "page": page, "pages": pages, "rows": shown,
            "queued": [f"{r['company']} — {r['title']}（{r['id']}）" for r in b.rows(board.QUEUED)], "today": date.today().isoformat()}


def move(b: board.Board, jid: str, new: str) -> dict:
    r = b.get(jid)
    ok = bool(r) and r["status"] != board.NEW and b.user_move(jid, new, who="本人（侧边面板）")
    if ok:
        b.export()
        board.refill_if_low(b)
    r = b.get(jid)
    return {"ok": ok, "status": r["status"] if r else ""}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("show")
    s.add_argument("--view", choices=VIEWS, default="new")
    s.add_argument("--advice", default="")
    s.add_argument("--resume", default="")
    s.add_argument("--term", choices=("", *season.TERMS), default="")
    s.add_argument("--sort", choices=SORTS, default="advice")
    s.add_argument("--page", type=int, default=0)
    m = sub.add_parser("move")
    m.add_argument("id")
    m.add_argument("status", choices=board.STATUSES)
    a = ap.parse_args()
    with closing(board.Board()) as b:
        out = (show(b, a.view, a.advice, a.resume, a.page, a.term, a.sort) if a.cmd == "show" else move(b, a.id, a.status))
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
