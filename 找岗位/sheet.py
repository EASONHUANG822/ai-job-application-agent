"""把本人 Google 投递表并进总表：投过的记成 已手动投，还没投的加进 新找到。可以反复运行，不会重复加。

    ~/.local/bin/uv run --no-project --with openpyxl python 找岗位/sheet.py read <表格链接或 .xlsx> > 岗位.json   # 只读
    EasonPilot/.venv/bin/python 找岗位/sheet.py add 岗位.json                                                     # 投过的
    EasonPilot/.venv/bin/python 找岗位/sheet.py add-open 岗位.json                                                # 没投的：会读 JD、筛选

表格要能凭链接查看，校友那张表不读。没投的一律进 新找到，要不要投仍由本人点；写着“既往待核对”的不加，可能以前投过。
"""
from __future__ import annotations

import fcntl
import hashlib
import io
import json
import re
import sys
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import board

HERE = Path(__file__).resolve().parent
TABS = {"2027暑期实习": "夏季实习", "圣路易斯日常实习": "日常实习"}
COLUMNS = {"company": "公司", "title": "职位／时间", "need": "主要要求", "place": "地点／待遇", "note": "状态／工权", "url": "申请链接",
           "site": "公司官网", "state": "申请状态", "rejected": "是否被拒"}
APPLIED = re.compile(r"^已(?:投递|提交)")
OPEN = re.compile(r"^(?:未投递)?$")
WHO_OPEN = "本人投递表里还没投的"
WHO = board.BY_HAND_SOURCE


def read(src: str) -> list[dict]:
    import openpyxl
    if src.startswith("https://docs.google.com/spreadsheets/d/"):
        with urllib.request.urlopen(f"{src.split('/edit')[0].rstrip('/')}/export?format=xlsx", timeout=60) as r:
            src = io.BytesIO(r.read())
    wb, out = openpyxl.load_workbook(src), []
    for tab, term in TABS.items():
        rows = wb[tab].iter_rows()
        head = [str(c.value or "").strip() for c in next(rows)]
        if missing := [v for k, v in COLUMNS.items() if v not in head and k != "rejected"]:
            sys.exit(f"“{tab}”少了这几列：{'、'.join(missing)}")
        for row in rows:
            cell = {k: row[head.index(v)] for k, v in COLUMNS.items() if v in head}
            j = {k: str(c.value or "").strip() for k, c in cell.items()}
            for k in ("url", "site"):  # 有的格子显示的是岗位名，链接藏在后面
                if not j[k].startswith("http"):
                    j[k] = cell[k].hyperlink.target if cell[k].hyperlink else ""
            if j["company"] and (APPLIED.match(j["state"]) or OPEN.match(j["state"])):
                out.append({"rejected": "", **j, "tab": tab, "term": term, "row": row[0].row})
    return out


def tidy(j: dict) -> dict:
    """“公司（备注）”“岗位（编号）；时间”拆开；备注和时间留在依据里。"""
    title, when = re.match(r"((?:（[^）]*）|[^；;])*)[；;]?\s*(.*)", j["title"], re.S).groups()  # 括号里的“；”不算分隔
    code = re.search(r"（([^（）]*)）\s*$", title) or re.search(r"\s\(([A-Z]\d{5,})\)\s*$", title)
    if code:
        title, inside = title[:code.start()], code[1]
        when = "；".join(x for x in (re.sub(r"^(?:Job ID |职位)?[\w-]*\d{3,}[A-Z]?[；，]?\s*", "", inside), when) if x)
    if m := re.search(r"[：:](\d{4}-\d\d-\d\d.*)$", title):  # “…(Hybrid)：2027-06-15至08-19”
        title, when = title[:m.start()], m[1]
    when = "" if when == "实习" else when
    title = re.sub(r"^2027暑期 (.*?) 实习$", r"\1 Intern", title.strip())
    req = re.search(r"\bReq\s*#?\s*(\d+)", j["title"])
    return {**j, "req": req[1] if req else "", "company": re.sub(r"（[^（）]*）\s*$", "", j["company"]).strip().replace("’", "'"), "title": title.strip(), "when": when,
            "location": re.split(r"[；]", j["place"])[0].strip()}


def _tools():
    sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
    import find_jobs
    from jobagent import rules
    label = find_jobs.labeller(find_jobs.yaml.safe_load(find_jobs.CONFIG.read_text(encoding="utf-8")))
    return find_jobs, rules, label, lambda u: rules.canonical_key(u).lower()  # 同一个链接两边大小写可能不同


def _ids(b, rules, low) -> tuple[dict, dict]:
    """总表里已有的：链接 → ID，公司加岗位名 → ID。招聘列表页的链接几个岗位共用，不能拿来认岗位。"""
    rows = b.rows()
    return ({low(r["url"]): r["id"] for r in rows if r["ats"] != "list"}, {rules.same_job_key(r["company"], r["title"]): r["id"] for r in rows})


def add(b, jobs: list[dict]) -> dict[str, int]:
    """投过的写进总表，也记进 EasonPilot 的投递记录，以后拉到同一个岗位时不会再当成新的。"""
    find_jobs, rules, label, low = _tools()
    import season
    from jobagent import config, history
    jobs = [j for j in jobs if APPLIED.match(j["state"])]
    by_url, by_name = _ids(b, rules, low)
    hist, record, n = history.load(config.APPLICATIONS_CSV), [], {"新加": 0, "原来就有，改了状态": 0, "已经记过": 0}
    for j in map(tidy, jobs):
        day = (re.search(r"20\d\d-\d\d-\d\d", j["state"]) or [""])[0]
        reason = f"{season.BY_SHEET}：{day + ' 提交' if day else '已投递，没写日期'}" + (f"，{j['rejected']}" if j["rejected"] else "")
        jid = by_name.get(rules.same_job_key(j["company"], j["title"])) or by_url.get(low(j["url"]))
        old = b.get(jid) if jid else None
        if old is None:
            jid = rules.job_id(j["url"])
            table = [f"{k}：{j[f]}" for k, f in (("时间", "when"), ("主要要求", "need"), ("地点／待遇", "place"), ("状态／工权", "note")) if j[f]]
            b.add({"id": jid, "category": label(j["title"]), "company": j["company"], "title": j["title"], "location": j["location"], "url": j["url"],
                   "ats": rules.detect_ats(j["url"]), "site": j["site"], "source": WHO, "stage": "web", "applied": True,
                   "jd": "（这是你投递表里记的内容，不是 JD 原文）\n" + "\n".join(table)})
            by_url[low(j["url"])] = by_name[rules.same_job_key(j["company"], j["title"])] = jid
        if old is not None and old["status"] in (board.APPLYING, board.DONE, board.BY_HAND):  # 投过的不再改状态，只补上后来写的“被拒”
            n["已经记过"] += 1
            if old["status"] == board.BY_HAND and (not old["reason"] or old["reason"].startswith(season.BY_SHEET)):
                b.conn.execute("UPDATE jobs SET reason = ? WHERE id = ?", (reason, jid))
        else:
            b.move(jid, board.BY_HAND, WHO, reason)
            b.conn.execute("UPDATE jobs SET status_at = ? WHERE id = ?", (day, jid))  # 投的那天；没写就空着，不当成今天投的
            n["新加" if old is None else "原来就有，改了状态"] += 1
        b.conn.execute("UPDATE jobs SET term = ?, term_why = ? WHERE id = ?",
                       (j["term"], f"{season.BY_SHEET}放在“{j['tab']}”" + (f"：{j['when']}" if j["when"] else ""), jid))
        r = b.get(jid)
        if hist.blocking_status(r["url"], r["company"], r["title"]) != history.SUBMITTED:
            record.append({"申请时间": day, "公司名称": r["company"], "岗位名称": r["title"], "申请链接": r["url"], "来源": "手动投递",
                           "状态": history.SUBMITTED})
    history.append(config.APPLICATIONS_CSV, record)
    applied_there = _applied_to([tidy(j)["company"] for j in jobs], find_jobs.name_key)
    for r in b.rows():  # 同一家公司的别的岗位，提示“你以前投过这家公司”
        if not r["applied_before"] and applied_there(r["company"]):
            b.conn.execute("UPDATE jobs SET applied_before = 1 WHERE id = ?", (r["id"],))
            n["标上以前投过这家公司"] = n.get("标上以前投过这家公司", 0) + 1
            print(f"  {r['company']} — {r['title']}：标上“你以前投过这家公司”")
    return n


def _applied_to(companies: list[str], name_key):
    """公司名写法不同也算同一家：“Acme”和“Acme”。"""
    names = {name_key(part) for c in companies for part in (c, c.split(" / ")[0])}
    return lambda c: any((key := name_key(c)) == k or k.startswith(key + " ") or key.startswith(k + " ") for k in names)


def deadline(j: dict) -> str:
    """表里记的截止日期，放在说明最前面。"""
    if m := re.search(r"截止\s*(20\d\d-\d\d-\d\d)", f"{j['when']} {j['note']}"):
        return f"{m[1]} 截止。"
    m = re.search(r"第三方称(\d+)/(\d+)截止", j["note"])
    return f"第三方网站说 {m[1]} 月 {m[2]} 日截止，要核实。" if m else ""


def add_open(b, jobs: list[dict], llm=None) -> dict[str, list[str]]:
    """没投的加进 新找到：读 JD，按 EasonPilot 的规则对照学历等要求。返回每种结果各是哪些岗位。"""
    find_jobs, rules, label, low = _tools()
    import season
    from jobagent import config
    from jobagent.jd import JobDetail
    from jobagent.llm import LLM
    from jobagent.screen import fit_score, screen
    every = [tidy(j) for j in jobs]
    by_url, by_name = _ids(b, rules, low)
    applied_there = _applied_to([r["company"] for r in b.rows(board.DONE, board.BY_HAND, board.UNSURE)], find_jobs.name_key)
    links, seen = Counter(low(j["url"]) for j in every), {find_jobs.same_posting(dict(r)) for r in b.rows()}
    out: dict[str, list[str]] = {k: [] for k in ("新加", "总表里已经有", "已关闭", "没有链接")}
    def same_req(j: dict) -> bool:  # 公司名写法和链接都不同，但 JD 里的招聘编号一样
        squash = lambda c: re.sub(r"[^a-z0-9]", "", c.lower())  # noqa: E731
        return bool(j["req"]) and any(squash(r["company"]) == squash(j["company"]) and re.search(rf"\bReq #?{j['req']}\b", r["jd"]) for r in b.rows())

    todo = []
    for j in every:
        if not OPEN.match(j["state"]):
            continue
        name, shared = f"{j['company']} — {j['title']}", links[low(j["url"])] > 1
        if by_name.get(rules.same_job_key(j["company"], j["title"])) or (not shared and by_url.get(low(j["url"]))) or same_req(j):
            out["总表里已经有"].append(name)
        elif not j["url"]:
            out["没有链接"].append(name)
        else:
            todo.append({**j, "id": hashlib.sha1(f"{low(j['url'])}|{name}".encode()).hexdigest()[:12] if shared else rules.job_id(j["url"]),
                         "ats": "list" if shared else rules.detect_ats(j["url"]), "category": label(j["title"]), "source": WHO_OPEN,
                         "applied": applied_there(j["company"]), "stage": "web", "fit": None, "posted": 0, "sheet_note": j["note"],
                         "note": f"{deadline(j)}{season.BY_SHEET}：{j['need']}" if j["need"] else deadline(j)})
    own_page = [j for j in todo if j["ats"] != "list"]
    with ThreadPoolExecutor(8) as pool:
        read = list(pool.map(find_jobs.read_job, own_page))
    find_jobs.read_in_browser([g for g in read if g["problem"] == find_jobs.NEED_BROWSER])
    read += [{**j, "jd": "", "open": None, "problem": "链接只到公司的招聘列表页，打开后要自己找这个岗位"} for j in todo if j["ats"] == "list"]

    cfg, profile = config.settings(), config.profile()
    llm = llm or LLM(rps=cfg["screening"].get("llm_rps", 1.0))

    def judge(g: dict) -> dict:
        if not g["jd"] or g["open"] is False:
            return g
        row = {**g, "locations": json.dumps([g["location"]]), "terms": "[]", "date_posted": 0}
        try:
            res = screen(row, llm, profile, cfg["term"], cfg["screening"]["jd_max_chars"], detail=JobDetail(g["jd"], "given"))
        except Exception as e:  # 没筛成也先放进去，标成“先确认”
            return {**g, "problem": f"还没对照学历等要求（{type(e).__name__}）"}
        pick = res.data.get("resume_pick") or {}
        return {**g, "stage": res.stage, "note": deadline(g | {"note": g["sheet_note"]}) + res.reason, "fit": fit_score(res.data.get("llm") or {}),
                "resume_key": pick.get("key", ""), "resume_why": pick.get("why", "")}

    with ThreadPoolExecutor(4) as pool:
        read = list(pool.map(judge, read))
    find_jobs.add_sites(read)
    for g in read:
        name = f"{g['company']} — {g['title']}"
        if g["open"] is not False and (same := find_jobs.same_posting(g)) in seen:  # 链接不同，城市和 JD 全文一样
            out["总表里已经有"].append(name)
            continue
        b.add(g)
        b.conn.execute("UPDATE jobs SET term = ?, term_why = ?, resume_key = ?, resume_why = ? WHERE id = ?",
                       (g["term"], f"{season.BY_SHEET}放在“{g['tab']}”" + (f"：{g['when']}" if g["when"] else ""),
                        g.get("resume_key", ""), g.get("resume_why", ""), g["id"]))
        if g["open"] is False:
            b.move(g["id"], board.CLOSED, WHO, "网站上已经没有这个岗位了", only_from=(board.NEW,))
            out["已关闭"].append(name)
        else:
            seen.add(same)
            out["新加"].append(name)
    return out


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("read", "add", "add-open"):
        sys.exit(__doc__)
    if sys.argv[1] == "read":
        print(json.dumps(read(sys.argv[2]), ensure_ascii=False, indent=1))
        return
    if sys.argv[1] == "add-open":
        _tools()
        import tag
        with (HERE / "找岗位.lock").open("w") as lock, closing(board.Board()) as b:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit("找岗位 agent 正在运行，等它结束再来")
            for k, names in add_open(b, json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))).items():
                print(f"{k} {len(names)} 个" + "".join(f"\n  {n}" for n in names))
            print(tag.tag_all(b))
            b.export()
        return
    with closing(board.Board()) as b:
        got = add(b, json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
        b.export()
        print("，".join(f"{k} {v} 个" for k, v in got.items()))


if __name__ == "__main__":
    main()
