"""“自己投”这一页的数据：硬性条件符合、程序投不了、只能本人在官网投的岗位。只读，什么都不改。

页面是 board.py 的 /mine，“我投了”“不投”走总表原来的 /move。要本人点一下真人检查的系统（together.CLICK）不在这里：那些程序会先填好，本人说“弹”就行。
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

import board
import gate
import manager
import together
from jobagent import rules

NAMES = {"icims": "iCIMS", "ukg": "UKG", "adp": "ADP", "smartrecruiters": "SmartRecruiters", "jobvite": "Jobvite", "workable": "Workable", "lever": "Lever", "paycom": "Paycom",
         "rippling": "Rippling", "gem": "Gem", "tiktok": "TikTok 官网", "amazon": "Amazon 官网", "tesla": "Tesla 官网", "meta": "Meta 官网", "recruitee": "Recruitee", "dover": "Dover"}
REFUSED = re.compile(r"403|不让程序|拒绝程序|网站拒绝|自己投")  # 程序会投这个系统，但这一家拒绝程序
NOT_ENOUGH = re.compile(r"推荐人|社保|社会安全|成绩单|推荐信|仲裁|集体|陪审|条款|保密|竞业|真人|学分|测评|已经关|重复|投过")  # 缺材料的、等他定的，自己投也一样卡住
GRADE = {"A": 0, "B": 1, "C": 2, "": 3, "D": 4, "E": 5}
CLOSE = {"数据分析与数据科学": 0, "商业分析": 0, "量化": 0, "AI 与机器学习": 0, "风险与信贷": 0, "金融与财务": 0, "产品": 1}


def only_he_can(r) -> bool:
    if r["status"] == board.MANUAL and NOT_ENOUGH.search(r["reason"] or ""):
        return False
    if r["ats"] in manager.CAN_REHEARSE:
        return r["status"] == board.MANUAL and bool(REFUSED.search(r["reason"] or ""))
    return r["ats"] not in together.CLICK


def rows(b: board.Board) -> list[dict]:
    """能投的，最值得先投的在前：公司担保记录好的、方向近的、快截止的。一家公司最多列到“同一家公司一共最多”。"""
    plan, today, sent, out = manager.load_plan(), date.today().isoformat(), Counter(), []
    no, most = {manager.name_key(str(c)) for c in plan["不投的公司"]}, plan.get("同一家公司一共最多") or 999
    had = set()  # 投过的同一个岗位，和这一页上已经列了的（Susquehanna 同一个岗位挂两次）
    for r in b.rows(board.DONE, board.UNSURE, board.BY_HAND, board.APPLYING, board.QUEUED):
        sent.update(manager.employer(r))
        had.add(rules.same_job_key(r["company"], r["title"]))
    good = [r for r in map(dict, b.rows(board.NEW, board.MANUAL))
            if only_he_can(r) and gate.verdict(r) == gate.PASS and r["advice"] != "不建议投" and not (r["deadline"] and r["deadline"] < today)
            and manager.name_key(r["company"]) not in no]
    good.sort(key=lambda r: (GRADE.get(r["sponsor"], 3), CLOSE.get(r["category"], 2), "2027" not in r["title"], r["deadline"] or "9999", r["company"]))
    for r in good:
        who, key = manager.employer(r), rules.same_job_key(r["company"], r["title"])
        if key in had or max((sent[k] for k in who), default=0) >= most:
            continue
        sent.update(who)
        had.add(key)
        out.append({k: r[k] for k in ("id", "company", "title", "location", "url", "category", "resume", "deadline", "sponsor", "status")}
                   | {"system": NAMES.get(r["ats"], "公司官网" if r["ats"] in ("other", "") else r["ats"]), "found": r["found_at"][:10]})
    return out
