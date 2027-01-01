"""认出每个岗位背后真正的招聘系统，把总表里的 ats（必要时连网址）改对，再说清楚哪些能自动投、哪些要本人点什么。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/real_site.py              # 只看要改什么，不改
    EasonPilot/.venv/bin/python 找岗位/real_site.py --write      # 改总表。改过的再跑不会重复改，可以每天跑
    EasonPilot/.venv/bin/python 找岗位/real_site.py --look 10    # 网址看不出来的，打开公司网页读一次（最多 10 家），记进 真正的网址.json
    EasonPilot/.venv/bin/python 找岗位/real_site.py --list       # 还没投的岗位按系统列出来：哪些能放行、哪些要本人点

条件符合、没投的里有 171 个标成 other，自动投从来不挑它们。44 个其实是 SuccessFactors，只是网址是公司自己的。

不改的东西：岗位编号（EasonPilot 按编号认岗位、防重复投）；投过的、正在投的一律不动。网址只换 Workday 的，而且 EasonPilot 要已经有
这个编号，不然 hand_over 会按新网址另建一个。真身已经投过、或表里已有一条的，多出来的那条改成 不投。
打开公司网页只读，不点、不填；一家一次，中间隔几秒；拒绝访问的记下来，一个月内不再去。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
import board  # noqa: E402
import gate  # noqa: E402
import manager  # noqa: E402
from jobagent import config, http, rules  # noqa: E402
from jobagent.db import DB  # noqa: E402

FOUND = HERE / "真正的网址.json"  # {公司网页: {"real": 真正的申请网址 或 "", "why": 没认出来的原因, "at": 日期}}
WHO = "认系统"
AGAIN = 30  # 天：没认出来、或不让进的，过这么久再看一次
PAUSE = 4  # 两次打开之间隔几秒

# 岗位自己的申请网址长什么样。首页、登录页、招聘列表不算，它们说不出是哪个岗位
_JOB = re.compile(r"https?://[\w.-]+\.(?:myworkday(?:jobs|site)\.com/[^\"'\s<>]*?/job/[^\"'\s<>?#]+|dayforcehcm\.com/[^\"'\s<>?#]+/jobs/\d+|"
                  r"icims\.com/jobs/\d+/[^\"'\s<>?#]+|avature\.net/[^\"'\s<>]*?(?:JobDetail/[^\"'\s<>?#]*\d+|(?:pipelineId|jobId)=\d+)|"
                  r"greenhouse\.io/[\w-]+/jobs/\d+|ashbyhq\.com/[\w.%-]+/[\da-f-]{36}|oraclecloud\.com/hcmUI/[^\"'\s<>]*?/job/\d+)", re.I)

# 每种系统现在怎么投：（能不能, 说明）。go：填到底、投成过；first：先投一家，成了再接着；check：等质检看过这家的表再放行；
# person：要本人点；no：程序进不去，或没有把握
HOW = {
    "paylocity": ("go", "不用注册，投成过 7 次"),
    "breezy": ("go", "不用注册，投成过 1 次"),
    "workable": ("first", "不用注册；点提交时网站自己做真人检查，多半不用点。先投一家看能不能过"),
    "successfactors": ("check", "程序会注册、会填，PACCAR、AMETEK、NYPA 投成过；每家的表不一样，质检看过才写进 allowed_sites"),
    "avature": ("go", "程序会注册、会填，2026-12-28 起投成过 10 份左右"),
    "cornerstone": ("go", "不用注册，程序会填，2026-12-28 投成过 8 份（Henkel、MACOM、Barge、Interfor）"),
    "pinpoint": ("go", "不用注册，一页，2026-12-28 投成过 3 份（Superior、Public Interest Network）"),
    "teamtailor": ("go", "不用注册，一页，2026-12-28 投成过 9 份（MacLean-Fogg、Single Grain）；第二次投同一家，程序会点它发来的确认链接"),
    "applicantpro": ("go", "程序会注册、会填，一个账号哪家都能用，2026-12-28 投成过 2 份（Echelon、Group One）"),
    "clearcompany": ("go", "没有密码，程序读网站发来的登录链接，2026-12-28 投成过 2 份（Ripken、DDC）"),
    "eightfold": ("first", "多数不用注册，一页；高通、SLB、微软要先注册，还不会。大多只收本科生"),
    "taleo": ("go", "程序会注册、会填，2026-12-29 HDR 投成过；有的公司必须填推荐人（D.R. Horton）或本人先设密保问题（麻省政府），那两种程序投不了"),
    "crelate": ("go", "不用注册，一页，2026-12-29 Clayco 投成过"),
    "ukg": ("person", "每家公司注册的最后一页点一次“我是真人”（register.py --headed 编号），以后程序自己登录、自己填"),
    "jazzhr": ("person", "程序填好后弹窗，点一下“我不是机器人”"),
    "bamboohr": ("person", "程序填好后弹窗，点一下“我不是机器人”"),
    "dover": ("person", "程序填好后弹窗，点一下“我是真人”"),
    "rippling": ("person", "一打开就要确认是真人：点一下，程序接着填"),
    "dayforce": ("go", "多数不用注册，程序会填会交，2026-12-29 投成过 10 份；偶尔弹找图片的验证（Midwest BankCentre 12-23），弹了就停，留给本人"),
    "workday": ("person", "wd1、wd3、wd5、wd503 一打开就要确认是真人：点一下，程序接着填（wd12 不用）"),
    "adp": ("person", "没有密码，每次都要收一次性验证码，整份自己投"),
    "yello": ("person", "要自己注册账号，整份自己投"),
    "icims": ("person", "要登录，还有人机验证，整份自己投"),
    "meta": ("person", "要本人登录，整份自己投（没打开看过）"),
    "goldman": ("person", "要本人登录，整份自己投（没打开看过）"),
    "tesla": ("person", "要本人登录或过验证，整份自己投（没打开看过）"),
}
SAY = {"go": "现在就能投", "first": "先投一家", "check": "等质检放行", "person": "要你点", "no": "还没打通"}


def found() -> dict[str, dict]:
    try:
        return json.loads(FOUND.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def real_address(page: str) -> str:
    """公司网页里，这个岗位在招聘系统上的网址。写着好几个不同岗位的，认不准是哪个，不猜。"""
    text = unquote(html.unescape(page).replace("\\/", "/").replace("\\u002F", "/"))
    links = {re.sub(r"/(apply|login)$", "", m.group(0).rstrip("/\\")) for m in _JOB.finditer(text)}
    return links.pop() if len({rules.canonical_key(u) for u in links}) == 1 else ""


def look(urls: list[str], most: int) -> dict[str, dict]:
    """打开公司网页读一次。同一个网站一次只读一页；拒绝、限流的不重试、不绕过。"""
    seen, old = found(), (date.today() - timedelta(days=AGAIN)).isoformat()
    todo = [u for u in dict.fromkeys(urls) if u not in seen or (not seen[u]["real"] and seen[u]["at"] < old)]
    shut = {urlsplit(u).hostname for u, v in seen.items() if "不让" in v["why"] and v["at"] >= old}
    for url in todo[:most]:
        if (host := urlsplit(url).hostname) in shut:
            continue
        real, why = "", ""
        try:
            text = http.get(url).text
            real = real_address(text)
            why = "" if real else "网站不让程序看" if len(text) < 500 else "网页里没写它用哪个招聘系统"
        except Exception as e:
            why = "网站不让程序看" if getattr(getattr(e, "response", None), "status_code", 0) in (401, 403, 429) or isinstance(e, http.RateLimited) else f"没打开：{type(e).__name__}"
        if "不让" in why:
            shut.add(host)
        seen[url] = {"real": real, "why": why, "at": date.today().isoformat()}
        FOUND.write_text(json.dumps(seen, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        print(f"看了 {host}：{real or why}")
        time.sleep(PAUSE)
    return seen


def who(url: str) -> str:
    """同一个岗位只有一个记号。SuccessFactors 的网址里城市和标题会变，后面的号码不变；同一个号码有的榜单还加了 ?ats=。"""
    if rules.detect_ats(url) in ("successfactors", "other") and (m := re.search(r"/job/[^/?#]+/(\d{8,11})/?(?:[?#]|$)", url)):
        return f"successfactors:{(urlsplit(url).hostname or '').removeprefix('www.')}:{m[1]}"
    return rules.canonical_key(url)


def changes(b: board.Board, known: set[str], seen: dict[str, dict]) -> tuple[list[dict], list[tuple]]:
    """（ats 或网址要改的，多出来的重复）。known：EasonPilot 里已经有的岗位编号。"""
    fix = []
    for r in map(dict, b.rows(board.NEW)):
        if r["ats"] == "list":  # 链接只到公司的招聘列表页
            continue
        ats, url = rules.detect_ats(r["url"]), r["url"]
        if ats == "other" and (real := (seen.get(url) or {}).get("real")):
            ats = rules.detect_ats(real)
            # 只有 Workday 要看网址里的机房才知道进不进得去；别的留着公司网页，那里才有职位描述，find_jobs 还要去看它关了没有
            url = real if ats == "workday" and (r["id"] in known or rules.job_id(real) == r["id"]) else url
        if ats != "other" and (ats, url) != (r["ats"], r["url"]):
            fix.append({**r, "ats": ats, "url": url, "was": (r["ats"], r["url"])})
    now = {f["id"]: f["url"] for f in fix}
    same = defaultdict(list)
    for r in map(dict, b.rows()):
        url = now.get(r["id"], r["url"])
        same[who((seen.get(url) or {}).get("real") or url)].append(r)
    extra = []
    for rows in same.values():
        new = [r for r in rows if r["status"] == board.NEW]
        gone = [r for r in rows if r["status"] in (board.DONE, board.UNSURE, board.BY_HAND, board.QUEUED, board.APPLYING)]
        if not new or len(new) + len(gone) < 2:
            continue
        # 留下投过的；都没投的，留条件核对过、没卡住过、EasonPilot 已经认识、先找到的那条
        keep = gone[0] if gone else min(new, key=lambda r: (gate.verdict(r) != gate.PASS, "试填没完成" in r["trial"], r["id"] not in known, r["found_at"]))
        extra += [(r, keep) for r in new if r["id"] != keep["id"]]
    return fix, extra


def apply(b: board.Board, fix: list[dict], extra: list[tuple]) -> tuple[int, int]:
    """改总表。只改还是“新找到”的：看和改之间被别人领走的不动。
    以前当成没见过的网站试填、没填完的，改成平时会自动投的系统以后不算数，清掉才会再挑。"""
    for f in fix:
        if f["ats"] in manager.CAN_REHEARSE and f["was"][0] == "other" and "试填没完成" in f["trial"]:
            b.conn.execute("UPDATE jobs SET trial = '' WHERE id = ? AND status = ? AND ats = 'other'", (f["id"], board.NEW))
    n = sum(b.conn.execute("UPDATE jobs SET ats = ?, url = ? WHERE id = ? AND status = ? AND url = ?", (f["ats"], f["url"], f["id"], board.NEW, f["was"][1])).rowcount for f in fix)
    return n, sum(b.move(r["id"], board.DROPPED, WHO, f"和 {k['id']} 是同一个岗位（{k['status']}）", only_from=(board.NEW,)) for r, k in extra)


def held() -> list[str]:
    from jobagent.apply import forms
    return [forms.norm(c) for c in config.settings()["applying"].get("hold_companies") or []]


def ways(b: board.Board) -> dict[str, list[tuple[dict, str]]]:
    """还没投、条件符合、平时自动投又不挑的岗位，按现在怎么投分开。照每家最多投几个、不投的公司、你自己投过的公司先筛一遍；截止日期过了的也列，页面多半还开着。"""
    from jobagent.apply import forms
    plan, today = manager.load_plan(), date.today().isoformat()
    sent, most, mine = manager.applied(b), manager.most_per_company(plan), held()
    same = manager.same_jobs(b)
    no, had, out, per = {manager.name_key(str(c)) for c in plan["不投的公司"]}, manager.taken(b, same), defaultdict(list), Counter()
    cfg = config.settings()["applying"]
    let_in, shut = set(cfg.get("allowed_sites") or []), set(cfg.get("unsupported") or []) | {"lever"}
    rows = [r for r in map(dict, b.rows(board.NEW)) if r["ats"] not in ("greenhouse", "ashby", "list") and manager.worth(r, plan)]
    for r in sorted(rows, key=lambda r: (bool(r["deadline"]) and r["deadline"] < today, -manager.value(r), r["found_at"])):  # 过期的排后面，不占同一家没过期的位置
        kind, why = HOW.get(r["ats"], ("no", "settings.yaml 里写着不自动投的系统" if r["ats"] in shut else "没见过的系统，或公司自己做的网站"))
        if (urlsplit(r["url"]).hostname or "") in let_in:
            kind, why = "go", "这家质检放行过"
        elif r["ats"] == "workday" and manager.let_in(r, plan):
            continue  # 平时的自动投就会挑
        if manager.name_key(r["company"]) in no or same(r) in had:
            continue
        if any(forms.norm(r["company"]).startswith(h) for h in mine):
            kind, why = "person", "你自己在别处投过这家，先确认还投不投"
        if manager.already(sent, r) + per[manager.name_key(r["company"])] >= most:
            continue
        per[manager.name_key(r["company"])] += 1
        out[kind].append((r, why))
    return out


def show(out: dict[str, list[tuple[dict, str]]]) -> None:
    for kind, name in SAY.items():
        groups = defaultdict(list)
        for r, why in out.get(kind, []):
            groups[r["ats"], why].append(r)
        print(f"\n== {name}：{len(out.get(kind, []))} 个岗位")
        for (ats, why), rows in sorted(groups.items(), key=lambda g: -len(g[1])):
            print(f"{ats}（{len(rows)}）：{why}")
            for r in rows:
                stuck = f"  以前{r['trial'][12:52]}" if "试填没完成" in r["trial"] else ""
                print(f"   {r['id']}  {r['company']} — {r['title'][:60]}{stuck}")
    ready = [r["id"] for kind in ("go", "first") for r, _ in out.get(kind, [])]
    print(f"\n可以写进 总管计划.yaml 的“放行的岗位”：[{', '.join(ready)}]")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true", help="真的改总表")
    p.add_argument("--look", type=int, default=0, metavar="N", help="网址看不出来的，打开公司网页读一次，最多 N 家")
    p.add_argument("--list", action="store_true", help="按系统列出还没投的，和各自怎么投")
    a = p.parse_args()
    with closing(board.Board()) as b, closing(DB(config.DB_PATH)) as adb:
        rows = [r for r in b.rows(board.NEW) if r["ats"] != "list" and rules.detect_ats(r["url"]) == "other" and gate.verdict(r) == gate.PASS]
        seen = look([r["url"] for r in rows], a.look) if a.look else found()
        fix, extra = changes(b, {r["id"] for r in adb.conn.execute("SELECT id FROM jobs")}, seen)
        for (old, new), n in Counter((f["was"][0], f["ats"]) for f in fix).most_common():
            print(f"{old} → {new}：{n} 个")
        for f in fix:
            if f["url"] != f["was"][1]:
                print(f"网址换成真正的：{f['company']} — {f['title']}\n   {f['url']}")
        for r, k in extra:
            print(f"重复：{r['company']} — {r['title']}（{r['id']}）和 {k['id']}（{k['status']}）是同一个岗位")
        if a.write:
            n, m = apply(b, fix, extra)
            print(f"改好 {n} 个，去掉重复 {m} 个")
            b.export()
        else:
            print(f"要改 {len(fix)} 个，重复 {len(extra)} 个。没有改，加 --write 才改" if fix or extra else "没有要改的")
        if a.list:
            show(ways(b))


if __name__ == "__main__":
    main()
