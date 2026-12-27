"""“已投”这一页的数据：投出去了哪些、每份填了什么、确认页截图、公司后来有没有回邮件。只读，什么都不改。

页面是 board.py 的 /sent。程序投的看 EasonPilot 的投递记录（attempts），本人自己投的只有总表里那一行。
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import board
from jobagent import config
from jobagent.db import DB
from mail_report import _squash, same_company

# 邮件的种类 → 页面上的说法；排在前面的盖过后面的
REPLY = {"interview": "约面试了", "assessment": "要做测评", "rejection": "没通过", "applied": "已收到确认信"}
_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _replies(adb: DB) -> list[dict]:
    """公司来过的邮件，新的在前。"""
    return [{"kind": r["kind"], "at": r["received"], "text": r["summary"] or "", "company": r["company"] or "", "subject": _squash(r["subject"])}
            for r in adb.conn.execute("SELECT company, subject, kind, received, summary FROM inbox_items WHERE kind IN (?, ?, ?, ?) ORDER BY received DESC", tuple(REPLY))]


def _from(mails: list[dict], company: str) -> list[dict]:
    """这家公司来的。邮件多半只写公司名，所以按公司算，不分是哪个岗位；写法常不一样，也有只在标题里写的。"""
    name = _squash(company)
    return [m for m in mails if same_company(m["company"], company) or (len(name) > 4 and name in m["subject"])]


def _reply(mails: list[dict], at: str) -> dict:
    """这次投递以后来的邮件里，最要紧的一封。以前投别的岗位时来的不算；确认信一两分钟就到，按几点几分算，同一家投两个的才分得清。"""
    start = (datetime.fromisoformat(at[:16]) - timedelta(minutes=5)).isoformat()[:16] if len(at) > 10 else at[:10]
    later = [m for m in mails if m["at"][:10] >= at[:10] and (m["kind"] != "applied" or m["at"][:len(start)] >= start)]
    best = min(later, key=lambda m: list(REPLY).index(m["kind"]), default=None)
    return {"kind": best["kind"], "label": REPLY[best["kind"]], "text": best["text"], "at": best["at"][:16].replace("T", " ")} if best else {}


def rows(b: board.Board, adb: DB) -> list[dict]:
    """投出去的，新的在前；没写日期的排最后。"""
    last = {r["job_id"]: r for r in adb.conn.execute("SELECT job_id, MAX(id) n, at, final_url FROM attempts WHERE status IN ('submitted', 'unconfirmed') GROUP BY job_id")}
    mails, out = _replies(adb), []
    for r in b.rows(board.DONE, board.UNSURE, board.BY_HAND):
        mine = r["status"] == board.BY_HAND
        found = _DATE.search(r["reason"] or "") if mine else None
        at = (found.group(1) if found else "" if (r["reason"] or "").startswith("你的投递表") else r["status_at"]) if mine else last[r["id"]]["at"] if r["id"] in last else r["status_at"]
        out.append({"id": r["id"], "company": r["company"], "title": r["title"], "location": r["location"], "url": r["url"], "resume": r["resume"], "term": r["term"],
                    "at": at[:16].replace("T", " "), "mine": mine, "unsure": r["status"] == board.UNSURE, "filled": r["id"] in last, "reply": _reply(_from(mails, r["company"]), at) if at else {}})
    return sorted(out, key=lambda r: r["at"], reverse=True)


def _show(value) -> str:
    if isinstance(value, list):
        return "、".join(map(str, value))
    return {True: "勾选", False: ""}.get(value, "") if isinstance(value, bool) else str("" if value is None else value).strip()


def one(adb: DB, jid: str) -> dict:
    """一份申请填了什么。一道题填过几遍的，只留最后一遍；空着的不列。"""
    r = adb.conn.execute("SELECT * FROM attempts WHERE job_id = ? AND status IN ('submitted', 'unconfirmed') ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    if r is None:
        return {"answers": [], "shots": []}
    final: dict[tuple, dict] = {}
    for a in json.loads(r["answers"] or "[]"):
        final[(a.get("label") or "", a.get("nth") or 0)] = a
    said = [{"q": q, "a": "上传了简历" if a.get("kind") == "file" and a.get("value") == "resume" else _show(a.get("value")), "bad": bool(a.get("error"))} for (q, _), a in final.items()]
    shots = json.loads(r["screenshots"] or "[]")
    names = {"before-submit": "提交前", "submitted": "确认页"}
    return {"answers": [x for x in said if x["a"]], "n": r["id"],
            "shots": [{"i": i, "name": names.get(k, k.replace("step", "第 ") + (" 页" if k.startswith("step") else ""))} for i, s in enumerate(shots) if (k := Path(s).stem.split("-", 1)[-1])]}


def shot(adb: DB, n: int, i: int) -> bytes | None:
    """第 n 次投递的第 i 张截图。只给投递记录里写着、又确实放在截图文件夹里的。"""
    r = adb.conn.execute("SELECT screenshots FROM attempts WHERE id = ?", (n,)).fetchone()
    shots = json.loads(r["screenshots"] or "[]") if r else []
    if not 0 <= i < len(shots):
        return None
    path = Path(shots[i]).resolve()
    return path.read_bytes() if path.suffix == ".png" and path.is_relative_to((config.DATA_DIR / "screenshots").resolve()) and path.is_file() else None


def table(b: board.Board, adb: DB) -> bytes:
    """给 Excel、Numbers 打开的表格。"""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["投递时间", "公司", "岗位", "地点", "用的简历", "谁投的", "公司回信", "岗位链接"])
    for r in rows(b, adb):
        cells = [r["at"] or "没写日期", r["company"], r["title"], r["location"], r["resume"], "你自己" if r["mine"] else "程序", r["reply"].get("label", ""), r["url"]]
        w.writerow([f"'{c}" if str(c)[:1] in "=+-@" else c for c in cells])  # 不让 Excel 把公司名、岗位名当公式算
    return out.getvalue().encode("utf-8-sig")
