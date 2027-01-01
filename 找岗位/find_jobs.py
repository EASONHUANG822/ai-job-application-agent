"""找岗位 agent：把 EasonPilot 已拉取的岗位和 Claude 上网搜到的岗位合并，读 JD，写进岗位总表（board.py）。

分类只是给人看的标签，不决定收不收、投不投：EasonPilot 清单里（可投、需确认）的岗位全部进总表，对不上分类的归到“其他”。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/find_jobs.py            # 加新岗位，并复查表里的岗位关了没有
    EasonPilot/.venv/bin/python 找岗位/find_jobs.py --sync     # 只把 EasonPilot 清单里的岗位全部同步进来
    EasonPilot/.venv/bin/python 找岗位/find_jobs.py --refill   # 弹药不够才找：低于下限就补，够就什么也不做
    EasonPilot/.venv/bin/python 找岗位/find_jobs.py --jd       # 没有 JD 的全部补一遍，再把硬性条件全部核对完、写好建议
    EasonPilot/.venv/bin/python 找岗位/find_jobs.py --per 5    # 每类最多加 5 个
    EasonPilot/.venv/bin/python 找岗位/find_jobs.py --list     # 只列会加哪些岗位，不联网

总表里已有的岗位不会重复加，所以每次运行都是往下找新的。对 EasonPilot 只读它的数据库，
另外在补货时运行它的 `jobagent run`（拉取和筛选）。从不投递，也不配简历、不写建议：那是 tag.py（配简历 agent）的事。
平时由 manager.py refill 先后叫它们两个；单独运行这个以后，再运行一次 tag.py。
遇到限流、403、登录或验证码就停下，只给链接。
"""
from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

import requests
import yaml

HERE = Path(__file__).resolve().parent
AUTOAPPLY = HERE.parent / "EasonPilot"
sys.path.insert(0, str(AUTOAPPLY / "src"))
from jobagent import config, history, http, jd, rules, site_pace  # noqa: E402

import board  # noqa: E402

CONFIG = HERE / "岗位分类.yaml"
WEB_JOBS = HERE / "网上找到的.json"     # Claude 上网搜到的：[{company, title, url, stage?, note?}]
# stage 是 Claude 读过 JD 后的判断：eligible 可投 / unsure 需确认 / skip 不合适（不再列出）；没写就是还没读
SITES = HERE / "公司官网.json"          # {公司名: 官网}
CACHE = HERE / "缓存"
NEED_BROWSER = "页面需要浏览器才能显示，请自己点开看"
MOVED = "链接跳到了别的页面，没能确认岗位还在不在，请自己点开看"
BOT_CHECK = re.compile(r"(?i)just a moment|access denied|verify (that )?you are (a )?human|captcha|unusual traffic|are you a robot")
CLOSED = re.compile(r"(?i)no longer (accepting|available|open|posted|active)|position has been (filled|closed)|(job|posting|position) (is |has been |was )?(closed|expired|not found)"
                    r"|couldn['’]t find the page you['’]re looking for|^\s*current openings\s+thanks for checking out our job openings")  # BambooHR 把撤下的岗位转到列表页
# 整页的话，写在哪里都算：SuccessFactors 的页面前面全是菜单，这句在第 1,700 到 2,200 个字
GONE = re.compile(r"(?i)sorry, this (position|job) has been (filled|closed)|this (job )?(posting|position|job) is no longer (available|accepting)"
                  r"|you can['’]t view this job because it['’]s not available|\bthis job is (not available|currently unposted)\b|we couldn['’]t find this job\b")  # An employer、Henkel、an employer、Paycom


def closed(text: str) -> bool:
    """页面写着这个岗位已经关了。"""
    return bool(CLOSED.search(text[:1500]) or GONE.search(text))


JD_WORDS = board.JD_WORDS
OTHER = "其他"
SCREENED = ("eligible", "unsure", "pending")     # EasonPilot 里还能考虑的岗位

# AGENTS.md 的规则：不伪装浏览器。被拒绝就只给链接。
# 连不上的网站 6 秒就放下，下次再看：原来一家要等几分钟，后面的新岗位全堵着
http.TIMEOUT = (6, 25)
for _s in (http.session(), http.session(retry_429=False)):  # http.py 用到的两个会话
    _s.headers["User-Agent"] = "job-finder/1.0"


def words(terms: list) -> re.Pattern:
    """整词匹配，允许复数："analyst" 匹配 "Analysts"，"bi" 不匹配 "Mobile"。"""
    return re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(str(t).lower()) for t in terms) + r")s?(?![a-z0-9])")


def excluded(title: str, pattern: re.Pattern) -> bool:
    """名称里有要排除的词。写着“MS/PhD”“Masters or PhD”的收硕士，不因为 phd 去掉。"""
    hits = {m[1] for m in pattern.finditer(title.lower())}
    return bool(hits - {"phd"} if rules._MASTERS.search(title) else hits)


def name_key(company: str) -> str:
    """一家公司只有一个写法：结尾的 LP、Inc 不算，“A / B”取前半。"""
    return history.company_key(company)


def read_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


# ------------------------------------------------------------------ 选岗位

def load_jobs() -> list[dict]:
    import season  # 它要用到这个文件，所以用的时候才读
    db = sqlite3.connect(f"file:{AUTOAPPLY / 'data/jobagent.db'}?mode=ro", uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    every = db.execute("SELECT * FROM jobs").fetchall()
    db.close()
    # 不在 EasonPilot 方向关键词里的也看：这里以 岗位分类.yaml 为准
    off_focus = lambda r: (r["reason"] or "").startswith("岗位名称不在你的方向")  # noqa: E731
    unread = lambda r: (r["reason"] or "").startswith("JD 读不到")  # EasonPilot 没读到 JD 也标“可投”，其实没筛选  # noqa: E731
    # 榜单把名称写含糊了（“Intern - Multiple Teams”），公司自己的页面上写的是“…, Machine Learning”：以页面上的为准。页面上的名称也不在方向里的，照旧不要
    focus = yaml.safe_load((AUTOAPPLY / "config/settings.yaml").read_text(encoding="utf-8")).get("focus")
    web = {rules.job_id(w["url"]): w for w in read_json(WEB_JOBS, []) if w.get("stage") != "skip"}
    vague = {r["id"] for r in every if off_focus(r) and r["id"] in web and rules.in_focus(web[r["id"]]["title"], focus)}
    rows = [r for r in every if r["active"] and r["id"] not in vague and (r["stage"] in SCREENED or off_focus(r))]
    jobs = [{"id": r["id"], "company": r["company"], "title": r["title"].replace("\\", ""), "url": r["url"], "ats": r["ats"],
             "location": "; ".join(json.loads(r["locations"] or "[]")[:3]), "posted": r["date_posted"],
             "listed": r["stage"] in ("eligible", "unsure") and not off_focus(r), "off_focus": off_focus(r),  # listed：在它给本人的清单里
             "stage": "pending" if off_focus(r) or unread(r) else r["stage"], "fit": r["fit"],
             "note": "" if r["stage"] == "pending" or off_focus(r) or unread(r) else r["reason"] or "", "source": r["source"]} for r in rows]
    # EasonPilot 判定过不合适、已关闭的，网上再搜到也不要；只因为发布太久被过滤的可以再看
    known = [r for r in every if r["id"] not in vague and not (r["stage"] == "filtered" and "发布超过" in (r["reason"] or ""))]
    seen = {r["id"] for r in known}
    names = {rules.same_job_key(r["company"], r["title"]) for r in known if r["active"]}
    for jid, w in web.items():
        key = rules.same_job_key(w["company"], w["title"])
        if jid in seen or key in names or (rules.coop_title(w["title"]) and not season.local(w.get("location", ""))):  # 标题写明 co-op 的不投；圣路易斯的除外
            continue
        seen.add(jid)
        names.add(key)
        jobs.append({"id": jid, "company": w["company"], "title": w["title"], "url": w["url"],
                     "ats": rules.detect_ats(w["url"]), "location": w.get("location", ""), "posted": 0,
                     "stage": w.get("stage", "web"), "fit": None, "note": w.get("note", ""), "source": "网上搜索"})
    return jobs


def labeller(cfg: dict):
    """岗位名称 → 分类标签。"""
    cats = [(c["名称"], words(c["岗位名关键词"])) for c in cfg["分类"]]
    return lambda title: next((n for n, pat in cats if pat.search(title.lower())), OTHER)


def pick(jobs: list[dict], cfg: dict, on_board: set[str]) -> dict[str, list[dict]]:
    """总表里还没有的岗位，按分类放好（对不上的归“其他”）。先可投，再网上搜到的，再需确认、未筛选；同一档里新发布的在前。"""
    hist = history.load(AUTOAPPLY / "applications.csv")
    exclude = words(cfg["排除"]) if cfg.get("排除") else None
    settings = yaml.safe_load((AUTOAPPLY / "config/settings.yaml").read_text(encoding="utf-8"))
    applied = {name_key(c) for c in settings["applying"].get("hold_companies") or []}
    label = labeller(cfg)
    out: dict[str, list[dict]] = {name: [] for name in [*(c["名称"] for c in cfg["分类"]), OTHER]}
    for j in jobs:
        title = j["title"].lower()
        if j["id"] in on_board or not j["url"].startswith(("http://", "https://")):
            continue
        if exclude and (exclude.search(title) if j.get("off_focus") else excluded(title, exclude)) and not j.get("listed"):  # 清单里的已经按本人的关键词筛过；不在 focus 里的不放宽
            continue
        if hist.blocking_status(j["url"], j["company"], j["title"]):
            continue
        name = label(j["title"])
        if name == OTHER and j.get("off_focus"):
            continue
        out[name].append({**j, "category": name, "applied": name_key(j["company"]) in applied})
    import manager  # 它要用到这个文件，所以用的时候才读
    walled = set(manager.load_plan().get("库存不算的系统") or [])
    rank = {"eligible": 0, "web": 0, "unsure": 1, "pending": 2}
    for lst in out.values():
        # 同一档里，程序能自动投的网站在前
        lst.sort(key=lambda j: (rank[j["stage"]], j["ats"] in walled, rules.unattended_tier(j["ats"]), -(j["posted"] or 9e12)))
        nth = Counter()
        for j in lst:  # 同一家公司的第 3 个起排到后面，免得一家占满一类
            nth[name_key(j["company"])] += 1
            j["extra"] = nth[name_key(j["company"])] > 2
        lst.sort(key=lambda j: j["extra"])
    return out


def same_posting(j: dict) -> tuple:
    """同一个岗位常有两个链接，还可能挂在母公司和子公司两个名下：城市和 JD 全文都一样，就是同一个。"""
    city = re.sub(r"\bcity\b|[^a-z]", "", (j["location"] or "").split(",")[0].lower())
    return (city, " ".join(j["jd"].split())) if j["jd"] else (j["id"],)


# ------------------------------------------------------------------ 读 JD

def jd_url(j: dict) -> str:
    """JD 在哪一页。breezy.hr 的 /apply、Cornerstone（csod.com）的 /application 只有申请表，没有 JD。"""
    url = re.sub(r"(/ux/ats/careersite/\d+)/requisition/(\d+)/application/?(?=\?|#|$)", r"\1/home/requisition/\2", j["url"])
    return re.sub(r"/apply/?$", "", url)


FROM_COPY = "JD 来自公开转载（freehire.me），官网程序读不到；投之前请点开官网看一眼"


NO_COPY = "官网不让程序读，公开转载上也没有，请自己点开看"


def public_copy(j: dict):
    try:
        return jd.public_copy(jd_url(j), j["company"], j["title"])
    except (requests.RequestException, http.RateLimited, ValueError):
        return None


def taken_down(j: dict) -> tuple:
    """公开转载记着官网哪天撤下了这个岗位，和它留着的 JD。先确认没有还开着的转载再问。"""
    try:
        return jd.copy_closed(jd_url(j), j["company"], j["title"])
    except (requests.RequestException, http.RateLimited, ValueError):
        return "", None


def workday_direct() -> bool:
    """准不准程序直接读 Workday 官网（settings.yaml）。不准的时候只读公开转载，转载不占“每次最多读Workday”的次数。"""
    return bool((config.settings().get("screening") or {}).get("workday_direct", True))


def read_job(j: dict) -> dict:
    """加上 jd（全文）和 open（True 开放 / False 已关闭 / None 没能确认）。当天读过的用缓存。"""
    cache = CACHE / f"{j['id']}.json"
    old = read_json(cache, None)
    if old and old["day"] == f"{datetime.now():%Y-%m-%d}":
        return {**j, "jd": old["jd"], "open": old["open"], "location": j["location"] or old["location"], "problem": ""}
    if j["ats"] == "workday" and not workday_direct():
        return read_copy_only(j)
    text, is_open, place, problem, d = "", None, "", "", None
    url = jd_url(j)
    try:
        d = jd.fetch_detail(url, j["ats"], j["company"])
        if d and d.via in ("page", "json-ld") and (there := landed(url)) is not True:
            is_open, problem = there, MOVED if there is None else ""
        elif d and d.via == "page" and len(d.text) < 1500 and len({w.lower() for w in JD_WORDS.findall(d.text)}) < 2:
            problem = NEED_BROWSER  # Taleo 等网站先给一个空壳，JD 要靠浏览器加载
        elif d:
            text, is_open, place = d.text, True, d.location
            if closed(d.text):
                text, is_open = "", False
        else:
            is_open, problem = still_there(url)
    except http.RateLimited:
        problem = "网站不让程序读，没读到 JD，请自己点开看"
    except (requests.RequestException, ValueError) as e:
        problem = f"没连上这个网站，没读到 JD，请自己点开看（{type(e).__name__}）"
    if is_open is None and problem != NEED_BROWSER and (d := public_copy(j)):  # 官网挂了，或者跳到了公告页（Docusign、Post）
        text, is_open, place = d.text, True, d.location
    if is_open and d and d.via == "freehire":
        problem = FROM_COPY
    if is_open is not None:
        save(j["id"], text, is_open, place)
    return {**j, "jd": text, "open": is_open, "location": j["location"] or place, "problem": problem}


def read_copy_only(j: dict) -> dict:
    """不去官网，只读公开转载。转载记着官网已经撤下的，JD 照样拿来核对，但不当成已关闭：它的记录不一定准，投的时候打开官网就知道。"""
    if d := public_copy(j):
        save(j["id"], d.text, True, d.location)
        return {**j, "jd": d.text, "open": True, "location": j["location"] or d.location, "problem": FROM_COPY}
    day, d = taken_down(j)
    if day:
        return {**j, "jd": d.text if d else "", "open": None, "location": j["location"] or (d.location if d else ""), "problem": f"可能已经关了：公开转载（freehire.me）记着官网 {day} 撤下了，投之前先看还在不在"}
    return {**j, "jd": "", "open": None, "problem": NO_COPY}


def save(jid: str, text: str, is_open: bool, place: str = "") -> None:
    CACHE.mkdir(exist_ok=True)
    (CACHE / f"{jid}.json").write_text(json.dumps({"day": f"{datetime.now():%Y-%m-%d}", "jd": text, "open": is_open, "location": place},
                                                  ensure_ascii=False), encoding="utf-8")


def read_in_browser(jobs: list[dict]) -> None:
    """要靠浏览器显示的页面：用普通 Chromium 打开读文字（同时 6 个）。人机验证、拒绝访问的不再试，留给本人点开。"""
    from playwright.async_api import Error, async_playwright

    async def one(browser, gate, j):
        async with gate:
            page = await browser.new_page()
            try:
                r = await page.goto(jd_url(j), timeout=25000, wait_until="domcontentloaded")
                try:
                    await page.wait_for_load_state("networkidle", timeout=5000)
                except Error:
                    pass  # 有的页面一直有后台请求
                texts = [await f.evaluate("document.body ? document.body.innerText : ''") for f in page.frames]
                text = "\n".join(ln.strip() for ln in max(texts, key=len).splitlines() if ln.strip())
                there = same_page(jd_url(j), page.url)
                if r and r.status in (404, 410) or closed(text) or there is False:
                    j["open"], j["problem"] = False, ""
                    save(j["id"], "", False)
                elif r and r.status in (401, 403, 429) or BOT_CHECK.search(text[:600]):
                    j["problem"] = "网站要求人机验证或拒绝访问，请自己点开看"
                elif there is None:
                    j["problem"] = MOVED  # 例如 ADP 的登录页、“招聘网站暂时关闭”的公告页
                elif len(text) >= jd.MIN_TEXT:
                    j["jd"], j["open"], j["problem"] = text, True, ""
                    save(j["id"], text, True, j["location"])
            except Error:
                pass  # 打不开：保留“请自己点开看”
            finally:
                await page.close()

    async def run():
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            gate = asyncio.Semaphore(6)
            await asyncio.gather(*(one(browser, gate, j) for j in jobs))
            await browser.close()

    if jobs:
        asyncio.run(run())


def same_page(url: str, final: str) -> bool | None:
    """打开链接后落在 final，还是不是这个岗位的页面：True 是 / False 岗位已关闭 / None 看不出来。"""
    if "error=true" in final:  # Greenhouse 把关闭的岗位转到 ?error=true
        return False
    if re.search(r"(?i)/(sign-?in|log-?in)(/|$)", urlsplit(final).path):  # ADP 登录页的网址里也带着岗位编号
        return None
    ids = re.findall(r"[0-9a-f]{8}-[0-9a-f-]{27}|\d{5,}", url)
    if not ids or any(i in final for i in ids):
        return True
    old, new = (set(re.findall(r"[a-z]{4,}", unquote(urlsplit(u).path).lower())) for u in (url, final))
    if len(old) >= 3 and len(old & new) >= 0.8 * len(old):  # SuccessFactors 会给岗位换编号，网址里的岗位名不变
        return True
    return None


def landed(url: str) -> bool | None:
    return same_page(url, http.session().get(url, timeout=http.TIMEOUT).url)


def still_there(url: str) -> tuple[bool | None, str]:
    r = http.session().get(url, timeout=http.TIMEOUT)
    if r.status_code in (404, 410) or same_page(url, r.url) is False:
        return False, ""
    if r.status_code in (401, 403, 429):
        return None, f"网站拒绝程序读取（{r.status_code}），请自己点开看"
    return None, NEED_BROWSER


def in_america(location: str) -> bool:
    """有一个地点在美国就算。“Palo Alto; Remote; Singapore”原来因为写着 Singapore 整个不要，也不进表，每次都白读一遍。
    只写 Remote 的不算看得出是美国。"""
    import sponsor  # 它要用到这个文件，所以用的时候才读
    parts = [p.strip() for p in re.split(r"[;|]", location) if p.strip()]
    return rules.is_us_location(location) or any(not re.fullmatch(r"(?i)remote|hybrid", p) and sponsor.in_us(p, "") for p in parts)


def fill(cands: dict[str, list[dict]], per: int, workday_max: int, us_only: bool, on_board: list) -> tuple[list[dict], int]:
    """每类读到 per 个没关闭的为止。各分类同时读；去掉关闭的、和表里（on_board）重复的以后不够，再读下一轮。"""
    kept: dict[str, list[dict]] = {name: [] for name in cands}
    rest = {name: list(lst) for name, lst in cands.items()}
    closed, workday, seen = 0, 0, {same_posting(dict(r)) for r in on_board}
    while True:
        batch = []
        for name in cands:
            n = per - len(kept[name])
            batch += rest[name][:n]
            rest[name] = rest[name][n:]
        if not batch:
            break
        todo, got = [], []
        for j in batch:
            if j["ats"] == "workday":
                workday += 1
                if workday > workday_max:
                    got.append(read_copy_only(j))
                    continue
            todo.append(j)
        with ThreadPoolExecutor(8) as pool:
            read = list(pool.map(read_job, todo))
        read_in_browser([g for g in read if g["problem"] == NEED_BROWSER])
        for g in read + got:
            same = same_posting(g)
            if g["open"] is False:
                closed += 1
            elif same not in seen and not (us_only and g["location"] and not in_america(g["location"])):
                seen.add(same)
                kept[g["category"]].append(g)
    print("  " + "，".join(f"{k} {len(v)}" for k, v in kept.items()))
    return [j for lst in kept.values() for j in lst], closed


# ------------------------------------------------------------------ 公司官网

def add_sites(jobs: list[dict]) -> list[str]:
    """填 site；返回还没有官网的公司。投递链接就在公司自己的域名上时，直接用这个域名。"""
    known = {k.lower(): v for k, v in read_json(SITES, {}).items()}
    missing = []
    for j in jobs:
        site = known.get(j["company"].lower(), "")
        if not site:
            labels = (urlsplit(j["url"]).hostname or "").split(".")
            tokens = [w for w in re.findall(r"[a-z0-9]+", j["company"].lower()) if len(w) > 3]
            if len(labels) >= 2 and labels[-1] in ("com", "org", "io", "ai", "net") and any(t in labels[-2] for t in tokens):
                site = f"https://www.{'.'.join(labels[-2:])}"
        j["site"] = site if site.startswith(("http://", "https://")) else ""
        if not j["site"] and j["company"] not in missing:
            missing.append(j["company"])
    return missing


# ------------------------------------------------------------------ 复查总表里的岗位

def recheck(b: board.Board, workday_left: int) -> tuple[int, int]:
    """还没投的岗位：超过 2 天没看过的，或者没读到 JD 的（隔天），重新打开看一次。返回（看了几个，关了几个）。"""
    old, retry = (f"{datetime.now() - timedelta(days=d):%Y-%m-%dT%H:%M:%S}" for d in (2, 0.8))
    due = [dict(r) for r in b.rows(board.NEW, board.QUEUED) if r["ats"] != "list"  # 招聘列表页不是某个岗位的 JD
           and r["checked_at"] < (old if r["jd"] else retry)]
    workday = [j for j in due if j["ats"] == "workday"][:max(0, workday_left) if workday_direct() else None]
    due = ([j for j in due if j["ats"] != "workday"] + workday)[:80]
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(read_job, due))
    read_in_browser([g for g in got if g["problem"] == NEED_BROWSER])
    gone = 0
    for g in got:
        if g["open"] is False:
            gone += b.move(g["id"], board.CLOSED, "找岗位 agent", "网站上已经没有这个岗位了", only_from=(board.NEW, board.QUEUED))
        else:
            b.add({**g, "applied": g["applied_before"]})
    return len(got), gone


# ------------------------------------------------------------------ 把没有 JD 的补上

REFUSED = re.compile(r"拒绝程序读取|不让程序读|人机验证|没有读 Workday")  # 上次就不让程序进的官网：不再去敲
KEEP_OUT = re.compile(r"(^|\.)(jobvite\.com|lever\.co|myworkdayjobs\.com|myworkdaysite\.com|simplify\.jobs)$")  # 网页一概不开。Simplify 的条款写明不许程序读
GAP = 4  # 同一个网站两次打开之间隔几秒


def read_missing(b: board.Board) -> Counter:
    """没投的岗位里没有 JD 的，全部补一遍：先找公开转载（不碰官网），最后才开官网，一个网站一次只开一页。
    ICIMS 整个连不上，Workday 不让程序读，每轮又只复查 10 个。"""
    import gate  # 它要用到这个文件，所以用的时候才读
    todo = [dict(r) for r in b.rows(board.NEW, board.QUEUED) if (len(r["jd"].strip()) < gate.SHORT or gate.verdict(r) == gate.NOJD) and r["ats"] != "list" and r["source"] != board.BY_HAND_SOURCE]
    seen, got = {same_posting(dict(r)) for r in b.rows() if r["jd"]}, Counter()

    def write(g: dict) -> None:
        if g["open"] is False:
            got["已关闭"] += b.move(g["id"], board.CLOSED, "找岗位 agent", g["problem"] or "网站上已经没有这个岗位了", only_from=(board.NEW, board.QUEUED))
            return
        b.add({**g, "applied": g["applied_before"]})
        if len(g["jd"].strip()) < gate.SHORT:
            got["还是没有"] += 1
        elif (same := same_posting(g)) in seen:
            got["重复"] += b.move(g["id"], board.DROPPED, "找岗位 agent", "和表里另一个链接是同一个岗位", only_from=(board.NEW, board.QUEUED))
        else:
            seen.add(same)
            got["补上了"] += 1

    print(f"没有 JD 的 {len(todo)} 个，先找公开转载", flush=True)
    sites: dict[str, list[dict]] = {}
    with ThreadPoolExecutor(4) as pool:
        for n, g in enumerate(pool.map(read_copy_only, todo), 1):
            old, host = next(j for j in todo if j["id"] == g["id"]), (urlsplit(g["url"]).hostname or "").lower()
            if g["open"] is None and not g["jd"] and not REFUSED.search(old["problem"]) and not KEEP_OUT.search(host):
                sites.setdefault(site_pace.system(g["url"]), []).append(old)
            else:
                write({**g, "problem": old["problem"] if g["problem"] == NO_COPY and old["problem"] else g["problem"]})
            if n % 25 == 0:
                print(f"  {n}/{len(todo)}", flush=True)

    def visit(jobs: list[dict]) -> list[dict]:
        out = []
        for j in jobs:
            out.append(read_job(j))
            if REFUSED.search(out[-1]["problem"]):  # 不让程序读：这个网站剩下的也不去了
                out += [{**x, "jd": "", "open": None} for x in jobs[len(out):]]
                break
            time.sleep(GAP)
        return out

    if sites:
        print(f"转载上没有的 {sum(map(len, sites.values()))} 个，去官网看", flush=True)
    with ThreadPoolExecutor(4) as pool:
        for part in pool.map(visit, sites.values()):
            for g in part:
                write(g)
    return got


def take_from(b: board.Board, path: Path) -> Counter:
    """把另一份总表里已经读到的 JD 和核对结论拿过来：只填这里还空着的，状态不动。结论照样带着 JD 和规则的记号，对不上的会重新核对。"""
    import gate
    got = Counter()
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as other:
        other.row_factory = sqlite3.Row
        for r in other.execute("SELECT id, jd, hard, problem FROM jobs WHERE jd != ''"):
            mine = b.get(r["id"])
            if mine is None or mine["status"] not in (board.NEW, board.QUEUED):
                continue
            if len(mine["jd"].strip()) < gate.SHORT <= len(r["jd"].strip()):
                b.conn.execute("UPDATE jobs SET jd = ?, problem = ?, checked_at = ? WHERE id = ?", (r["jd"], r["problem"], board.now(), r["id"]))
                got["JD"] += 1
            if r["hard"] and not mine["hard"] and b.get(r["id"])["jd"] == r["jd"]:
                b.conn.execute("UPDATE jobs SET hard = ? WHERE id = ?", (r["hard"], r["id"]))
                got["结论"] += 1
    return got


def finish(b: board.Board, source: Path | None = None, limit: int | None = None) -> None:
    """--jd：补 JD，核对完硬性条件，写好建议，报出前后各多少，再列出要问本人的话。可以重复运行。
    limit：这次最多核对几个（一个问一次模型，选简历最多再问一次）；0 就是完全不问模型，只补 JD、照规则定。"""
    import deadline  # 它们要用到这个文件，所以用的时候才读
    import gate
    import season
    import tag
    count = lambda: "，".join(f"{k or '没核对'} {n}" for k, n in Counter(map(gate.verdict, b.rows(*gate.OPEN))).most_common())  # noqa: E731
    before = count()
    if source:
        print("从那一份拿来：" + ("，".join(f"{k} {n} 个" for k, n in take_from(b, source).items()) or "没有新的"))
    print("JD：" + ("，".join(f"{k} {n} 个" for k, n in read_missing(b).items()) or "没有要补的"), flush=True)
    n, failed, out = gate.update(b, everything=True, limit=limit)
    print(f"核对了 {n} 个，没核对成 {failed} 个，不符合的 {len(out)} 个改成不投", flush=True)
    if limit is None:
        print(tag.tag_all(b))
    else:
        season.update(b), deadline.update(b)
        if limit and (new := {r["id"] for r in b.rows(*gate.OPEN) if gate.verdict(r) in (gate.PASS, gate.ASK) and r["advice"] in ("", tag.UNREAD)}):
            with closing(tag.DB(config.DB_PATH)) as adb:
                print(f"更新了 {tag.tag(b, adb, only=set(sorted(new)[:limit]))} 个岗位的标签")
    waiting = sum(not r["hard"] and len(r["jd"].strip()) >= gate.SHORT for r in b.rows(*gate.OPEN))
    print(f"\n跑之前：{before}\n跑之后：{count()}\n有 JD、还等着核对的 {waiting} 个\n\n还拿不准的，合并成这几句问本人：")
    gate.ask(b)


# ------------------------------------------------------------------ 补货

def pull_if_stale(hours: float = 1, screen: float = 12) -> str:
    """公开榜单超过一小时没更新就拉一次（只下载，不用大模型）；超过半天没筛选过，连筛选一起做。都不投递。
    原来 12 小时才拉一次，新岗位最久要等半天才看得到。
    新不新只看榜单里的岗位：我们自己放进去、每投一份就更新时间的（Manual）不算。算进去的话，一直在投就一直以为榜单是新的，
 起两天没拉过，补拉一次多出 1204 个。正在筛选、正在投也照拉：只下载，几秒钟。"""
    db = sqlite3.connect(f"file:{AUTOAPPLY / 'data/jobagent.db'}?mode=ro", uri=True, timeout=30)
    seen, screened = db.execute("SELECT MAX(CASE WHEN source != 'Manual' THEN last_seen END), MAX(screened_at) FROM jobs").fetchone()
    db.close()
    age = lambda t: (datetime.now() - datetime.fromisoformat(t)).total_seconds() if t else 9e9  # noqa: E731
    if age(seen) < hours * 3600:
        return "列表是新的，不用再拉"
    try:
        r = subprocess.run([str(AUTOAPPLY / ".venv/bin/jobagent"), *(["run", "--limit", "60"] if age(screened) >= screen * 3600 else ["fetch"])], cwd=AUTOAPPLY, timeout=1500,
                           capture_output=True, text=True)
    except subprocess.TimeoutExpired:
        return "拉取超过 25 分钟，先用已有的岗位"
    return "已拉取新列表" if r.returncode == 0 else f"拉取失败：{(r.stderr or r.stdout).strip()[-300:]}"


def sync(b: board.Board, cfg: dict, workday: int) -> tuple[int, int]:
    """EasonPilot 清单里的岗位（可投、需确认）全部放进总表，不设数量上限。返回（新加几个，已关闭几个）。"""
    todo = [j for lst in pick(load_jobs(), cfg, {r["id"] for r in b.rows()}).values() for j in lst if j.get("listed")]
    seen = {same_posting(dict(r)) for r in b.rows()}
    added = closed = 0
    for i in range(0, len(todo), 60):  # 一批一批写，中途断了也不白读
        part, skipped = [], []
        for j in todo[i:i + 60]:
            if j["ats"] == "workday" and (workday := workday - 1) < 0:
                skipped.append(read_copy_only(j))
            else:
                part.append(j)
        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(read_job, part))
        read_in_browser([g for g in got if g["problem"] == NEED_BROWSER])
        add_sites(got + skipped)
        for g in got + skipped:
            b.add(g)
            if g["open"] is False:
                b.move(g["id"], board.CLOSED, "找岗位 agent", "网站上已经没有这个岗位了", only_from=(board.NEW,))
                closed += 1
            elif (same := same_posting(g)) in seen:
                b.move(g["id"], board.DROPPED, "找岗位 agent", "和表里另一个链接是同一个岗位", only_from=(board.NEW,))
            else:
                seen.add(same)
                added += 1
        print(f"  已处理 {min(i + 60, len(todo))}/{len(todo)}", flush=True)
    return added, closed


def refill(b: board.Board, cfg: dict, workday: int) -> int:
    """弹药低于下限就补到上限。返回还差几个（0：够了）。"""
    low, target = cfg["低于多少个就去找"], cfg["补到多少个"]
    print(f"公开榜单：{pull_if_stale()}")  # 够不够都先拉：新出来的早点看到，早点投
    looked, gone = recheck(b, workday)  # 先去掉已经关闭的，数出来的才是真的
    if looked:
        print(f"复查 {looked} 个旧岗位，其中关闭 {gone} 个")
    if any(got := sync(b, cfg, workday)):
        print(f"从 EasonPilot 的清单同步了 {got[0]} 个新岗位，另有 {got[1]} 个已关闭")
    if (have := b.ammo()) >= low:
        print(f"弹药 {have} 个，不低于 {low}，不用找")
        return 0
    print(f"弹药 {have} 个，低于 {low}，开始补到 {target} 个。")
    added = got[0]
    import manager  # 它要用到这个文件，所以用的时候才读
    import more_boards
    ready, plan, known = manager.open_systems(), manager.load_plan(), manager.doors(b)[1]  # 没筛过的只拿现在就能自动投的网站：别的拿来也投不进去，只会占地方、费额度
    can = lambda j: j["ats"] in ready and not manager.slow(j, known) or j["ats"] == "workday" and bool(plan.get("Workday进得去的机房")) and more_boards.worth_finding(j["url"], plan)  # Workday 进得去的机房照样拿：12 个一直被压着  # noqa: E731
    while b.ammo() < target:
        cands = {k: [j for j in v if can(j)] for k, v in pick(load_jobs(), cfg, {r["id"] for r in b.rows()}).items()}
        per = max(1, -(-(target - b.ammo()) // len(cands)))
        jobs, _ = fill(cands, per, workday, cfg.get("只要美国", True), b.rows())
        workday = max(0, workday - sum(j["ats"] == "workday" for j in jobs))
        add_sites(jobs)
        new = sum(b.add(j) for j in jobs)
        added += new
        if not new:
            break
    short = max(0, target - b.ammo())
    print(f"补了 {added} 个，弹药现在 {b.ammo()} 个" + (f"，还差 {short} 个：现有列表用完了，需要上网搜" if short else ""))
    return short


def refresh(b: board.Board, cfg: dict) -> int:
    label = labeller(cfg)
    judged = {rules.job_id(w["url"]): w for w in read_json(WEB_JOBS, []) if w.get("stage")}
    n = 0
    for r in b.rows():
        j = {**dict(r), "category": label(r["title"])}
        add_sites([j])
        w = judged.get(r["id"]) if r["stage"] == "web" else None
        if w and w["stage"] == "skip":
            b.move(r["id"], board.DROPPED, "找岗位 agent", w.get("note", ""), only_from=(board.NEW,))
        if w:
            j["stage"], j["note"] = "unsure" if w["stage"] == "skip" else w["stage"], w.get("note", "")
        if j != dict(r):
            b.add({**j, "applied": r["applied_before"]})
            n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per", type=int, help="每类最多加多少个（默认看 岗位分类.yaml）")
    ap.add_argument("--workday", type=int, help="这次最多读多少个 Workday 的 JD")
    ap.add_argument("--list", action="store_true", help="只列候选，不联网")
    ap.add_argument("--sites", action="store_true", help="改了分类标签、公司官网.json 或 网上找到的.json 之后，更新到总表，不联网")
    ap.add_argument("--refill", action="store_true", help="弹药低于下限才找，补到上限")
    ap.add_argument("--sync", action="store_true", help="只把 EasonPilot 清单里的岗位全部同步进总表")
    ap.add_argument("--jd", action="store_true", help="没有 JD 的全部补一遍，硬性条件全部核对完，写好建议")
    ap.add_argument("--limit", type=int, metavar="N", help="和 --jd 一起用：这次最多核对几个；0 = 不问大模型，只补 JD、照规则定")
    ap.add_argument("--from", dest="source", type=Path, metavar="总表.db", help="和 --jd 一起用：先从这一份总表拿已经读到的 JD 和结论，省得再读一遍")
    a = ap.parse_args()
    lock = (HERE / "找岗位.lock").open("w")  # 同时只跑一个；程序退出时自动放开
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("找岗位 agent 已经在运行了")
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    if a.sites:
        with closing(board.Board()) as b:
            print(f"更新了 {refresh(b, cfg)} 个岗位")
            b.export()
        return
    if a.jd:
        with closing(board.Board()) as b:
            finish(b, a.source, a.limit)
            b.export()
        return
    per = a.per or cfg["每类最多"]
    workday = cfg["每次最多读Workday"] if a.workday is None else a.workday
    if a.refill or a.sync:
        with closing(board.Board()) as b:
            if a.sync:
                print("新加 %d 个，已关闭 %d 个" % sync(b, cfg, workday))
            else:
                refill(b, cfg, workday)
            missing = sorted({r["company"] for r in b.rows(board.NEW, board.QUEUED) if not r["site"]})
            b.export()
        if missing:
            print("还没有官网的公司：" + "、".join(missing))
        return
    with closing(board.Board()) as b:
        cands = pick(load_jobs(), cfg, {r["id"] for r in b.rows()})
        print("还没进总表的候选：" + "，".join(f"{k} {len(v)}" for k, v in cands.items()))
        if a.list:
            for k, v in cands.items():
                print(f"\n## {k}")
                for j in v[:per]:
                    print(f"- [{board.SCREEN[j['stage']]}] {j['company']} — {j['title']} ({j['ats']})")
            return
        jobs, closed = fill(cands, per, workday, cfg.get("只要美国", True), b.rows())
        missing = add_sites(jobs)
        new = sum(b.add(j) for j in jobs)
        used = sum(j["ats"] == "workday" for j in jobs)
        looked, gone = recheck(b, workday - used)
        path = b.export()
        print(f"新加 {new} 个（读到 JD {sum(bool(j['jd']) for j in jobs)} 个），去掉已关闭 {closed} 个；复查 {looked} 个旧岗位，其中关闭 {gone} 个")
        print("总表：" + "，".join(f"{k} {n}" for k in board.STATUSES if (n := b.counts()[k])) + f"\n给 Excel 看的副本：{path}")
        if missing:
            print("还没有官网的公司（查到后写进 公司官网.json，再运行 find_jobs.py --sites）：\n  " + "\n  ".join(missing))


if __name__ == "__main__":
    main()
