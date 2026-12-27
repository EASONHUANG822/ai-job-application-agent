"""配简历 agent：给总表里还没投的岗位写标签：建议投不投、用哪份简历，各写一句理由。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/tag.py            # 更新所有还没投的岗位的标签
    EasonPilot/.venv/bin/python 找岗位/tag.py --show     # 只看现在的标签，不更新

标签从 EasonPilot 读过 JD 的筛选结果和配简历结果来，写的简历就是真正会上传的那份。EasonPilot 自己读不到 JD、总表里却有全文的，
用总表的全文补做一次筛选。匹配分不参与。

写标签之前先过硬性条件关卡（gate.py）：明确不符合的改成 不投，不进名单；拿不准的只标“先确认”；还没核对过的不会标“建议投”。

标签只是建议，不改状态：投哪些由大总管按本人的安排挑，本人同意后才放进 待投。投出去以后标签不再变，留作当时用了哪份简历的记录。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
from jobagent import config, pipeline, resume_match  # noqa: E402
from jobagent.apply.answers import sponsorship_offer  # noqa: E402
from jobagent.db import DB  # noqa: E402
from jobagent.llm import LLM  # noqa: E402
from jobagent.screen import JD_UNREAD  # noqa: E402

import board  # noqa: E402
import deadline  # noqa: E402
import gate  # noqa: E402
import season  # noqa: E402
import sponsor  # noqa: E402

GO, CHECK, NO, UNREAD = "建议投", "先确认", "不建议投", "没读到 JD"
ADVICE = {"eligible": GO, "unsure": CHECK, "skip": NO, "pending": CHECK, "web": CHECK}  # 后两种：有 JD，还没对照学历等要求
OPEN = (board.NEW, board.QUEUED, board.FAILED, board.MANUAL)  # 还可能投的才写标签；不投的（含重复的）不写
SCREENED = ("eligible", "unsure", "skip")
# 不是公民或绿卡的人要先问清楚的岗位。“不提供担保”不算，那由 EasonPilot 按 profile 判断；这里只找连 CPT 本身都不接受的，和按国籍审查的
STATUS_LIMITS = [
    (re.compile(r"(?i)(does not provide|will not provide|without requiring|require sponsorship)(?:(?!however|eligible F-?1|welcome).){0,330}?"
                r"(\bCPT\b|curricular practical|non-?immigrant (status|visa))"), "JD 写明不接受 CPT 等非移民身份，或不为它出具文件，先问公司收不收 F-1 学生"),
    (re.compile(r"(?i)export control"), "JD 说有出口管制审查，可能按国籍限制，先问公司"),
]


def status_limit(text: str, profile: dict) -> str:
    """JD 对非公民的限制，没有就是空的。"""
    if profile["work_authorization"]["us_citizen_or_permanent_resident"]:
        return ""
    text = " ".join(text.split())
    return next((why for pat, why in STATUS_LIMITS if pat.search(text)), "")


def tag(b: board.Board, adb: DB, jid: str | None = None, llm=None, only: set[str] | None = None) -> int:
    """更新标签，返回更新了几个。jid：只更新这一个，也不再读 JD（投递前用，保证写的就是要上传的那份）。only：只写这几个，照常读 JD 选简历。"""
    skip = set() if jid else gate.later(b)
    rows = [r for r in ([b.get(jid)] if jid else b.rows(*OPEN)) if r and r["id"] not in skip and (only is None or r["id"] in only)]
    if not jid:
        unread = {r["id"]: r["jd"] for r in rows if r["jd"] and (a := adb.get(r["id"])) and (a["reason"] == JD_UNREAD or pipeline.half_read(a, r["jd"]))}
        if unread:
            pipeline.screen_pending(adb, llm=llm, texts=unread)
        pipeline.match_resumes(adb, llm=llm, texts={r["id"]: r["jd"] for r in rows if r["jd"]})
    profile, own, n = config.profile(), pipeline.own_resumes(adb), 0
    for r in rows:
        a, new = adb.get(r["id"]), {"stage": r["stage"], "note": r["note"], "fit": r["fit"]}
        if a and a["stage"] in SCREENED and a["reason"] != JD_UNREAD:
            new = {"stage": a["stage"], "note": a["reason"] or "", "fit": a["fit"]}
        if a:
            key, why = resume_match.explain(a, profile, own)
            if key != a["resume"]:
                adb.update(a["id"], resume=key)
                adb.commit()
        else:
            key, why = from_web(r, profile, llm)
        # 总表里没有 JD，EasonPilot 又说拿不准：它读到的多半是登录页或错误页
        unread_jd = not r["jd"] and new["stage"] not in ("eligible", "skip")
        advice = UNREAD if unread_jd else ADVICE[new["stage"]]
        if advice in (GO, CHECK) and (limit := status_limit(r["jd"], profile)):
            advice = CHECK
            new["note"] = f"{limit}。{new['note'].removeprefix(limit + '。')}"
        if (v := gate.verdict(r)) == gate.FAIL:
            advice, new["note"] = NO, f"条件不满足：{gate.why(r)}"
        elif v == gate.NOJD:
            advice, new["note"] = UNREAD, "只读到网页的菜单和页脚，没有正文"
        elif v == gate.ASK and advice in (GO, CHECK):
            advice, new["note"] = CHECK, f"拿不准：{gate.why(r)}"
        elif not v and advice == GO:
            advice, new["note"] = CHECK, "硬性条件还没核对"
        new |= {"advice": advice, "resume": resume_match.label(key, profile), "resume_key": key, "resume_why": why}
        if any(r[k] != v for k, v in new.items()):
            b.conn.execute(f"UPDATE jobs SET {', '.join(f'{k} = :{k}' for k in new)} WHERE id = :id", {**new, "id": r["id"]})
            n += 1
    return n


def tag_all(b: board.Board) -> str:
    """给所有还没投的岗位写标签。写不成不影响找到的岗位。"""
    try:
        with closing(DB(config.DB_PATH)) as adb:
            season.update(b)  # 夏季还是日常：不联网，先写上
            deadline.update(b)
            checked, failed, out = gate.update(b)  # 硬性条件：每个岗位都要过，不管从哪里来
            done = f"核对了 {checked} 个岗位的硬性条件，不满足的 {len(out)} 个改成不投{f'，{failed} 个没核对成' if failed else ''}；更新了 {tag(b, adb)} 个岗位的标签"
            return f"{done}，{sponsor.update(b)} 个岗位的担保等级"
    except Exception as e:
        return f"标签没更新成（{type(e).__name__}: {str(e)[:120]}），岗位已经存好，之后运行 tag.py 补上"


def from_web(r, profile: dict, llm) -> tuple[str, str]:
    """网上搜到、EasonPilot 还不认识的岗位：和别的岗位同样的规则。按 JD 选过一次就不再问。"""
    row = {"id": r["id"], "title": r["title"], "category": "", "resume": None, "screen_json": None}
    guess = resume_match.explain(row, profile)  # 不看 JD 时会选的
    if r["resume_key"] in profile["resumes"] and (r["resume_key"], r["resume_why"]) != guess:
        return r["resume_key"], r["resume_why"]
    if r["jd"] and resume_match.needs_jd(row, profile):
        row["screen_json"] = json.dumps({"resume_pick": resume_match.by_jd(r["company"], r["title"], r["jd"], llm or LLM(), profile)})
    return resume_match.explain(row, profile)


def hand_over(b: board.Board, adb: DB, jid: str) -> None:
    """投之前：网上搜到的岗位刚进 EasonPilot，把标签里选好的简历带过去，两边就是同一份。"""
    r, a = b.get(jid), adb.get(jid)
    data = json.loads(a["screen_json"] or "{}") if a else {}
    if a and r["resume_key"] and not data.get("resume_pick"):
        data["resume_pick"] = {"key": r["resume_key"], "why": r["resume_why"]}
        adb.update(jid, screen_json=json.dumps(data, ensure_ascii=False))
        adb.commit()
    if a and data.get("sponsorship_offer") != (offer := sponsorship_offer(r["jd"])):  # 担保题按这家公司的 JD 答
        adb.update(jid, screen_json=json.dumps({**data, "sponsorship_offer": offer}, ensure_ascii=False))
        adb.commit()
    tag(b, adb, jid)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true", help="只看，不更新")
    a = ap.parse_args()
    with closing(board.Board()) as b:
        if not a.show:
            print(tag_all(b))
            b.export()
        rows = b.rows(board.NEW, board.QUEUED)
        if a.show:
            for r in rows:
                print(f"[{r['advice'] or '还没标'}｜{r['resume']}] {r['company']} — {r['title']}：{r['resume_why']}")
        for name, col in (("建议", "advice"), ("简历", "resume")):
            print(f"{name}：" + "，".join(f"{k or '还没标'} {n}" for k, n in Counter(r[col] for r in rows).most_common()))


if __name__ == "__main__":
    main()
