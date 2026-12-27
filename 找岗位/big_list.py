"""每天扫大名单：公开名单里约 2.5 万家公司，轮着看它们自己的招聘页，找方向对的美国暑期实习。

    EasonPilot/.venv/bin/python 找岗位/big_list.py            # 扫一轮：每个网站看 TURN 家，约 6 分钟。manager.py refill 每小时叫一次
    EasonPilot/.venv/bin/python 找岗位/big_list.py --all      # 一轮接一轮，直到没扫过的都扫过一遍
    EasonPilot/.venv/bin/python 找岗位/big_list.py status     # 每天扫了多少、还剩多少家没扫过

和 boards.py 的分工：boards.py 每小时盯约 1,300 家已知招美国实习的；这里轮着看剩下的，它们现在大多没挂美国实习，开始招了才会出现。
Greenhouse、Ashby 上发现在招美国实习的，加进 招聘页名单.json，以后归 boards.py 盯。Paylocity、Breezy 的记在 good 里，每天先看一遍。
名单在 公司大名单.json，来自 GitHub 的 kalil0321/ats-scrapers。只读公开的岗位页，不登录、不投递。
一个网站同时只问一家，每家歇 NAP 秒；它返回 429 或 403，这个网站就停下，至少歇一小时，不绕过。方向、排除词、每家几个，都照 more_boards.sift 的规矩。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path

import boards  # 它先把 EasonPilot/src 放进 sys.path
import board
import find_jobs
import manager
import more_boards
import requests
import sponsor
from jobagent import http

HERE = Path(__file__).resolve().parent
NAMES = HERE / "公司大名单.json"  # {网站: {代号: 公司名}}
STATE = HERE / "公司大名单_进度.json"  # asked：每家上次几点看的；good：在招美国实习的；held：哪个网站歇到几点；days：每天扫了多少
LOCK = HERE / "公司大名单.lock"
TURN = {"greenhouse": 150, "ashby": 100, "breezy": 100, "paylocity": 300}  # 每轮每个网站看几家：约两天轮完一遍
NAP = 0.9
FIRST = dict.fromkeys(TURN, 300)  # --all：第一遍要快，每轮每个网站多看一些
AGAIN = 20 * 3600  # 在招美国实习的，隔多久再看
REST = 3600


def paylocity(page: str) -> list[dict]:
    m = re.search(r"window\.pageData\s*=\s*(\{.*?\});?\s*</script>", page, re.S)
    out = []
    for j in (json.loads(m[1]).get("Jobs") or []) if m else []:
        at = j.get("JobLocation") or {}
        us = at.get("Country") in ("USA", "US", "United States")
        place = ", ".join(x for x in (at.get("City"), at.get("State"), "United States" if us else at.get("Country")) if x) or j.get("LocationName") or ""
        if not j.get("IsInternal"):
            out.append({"title": " ".join(j["JobTitle"].split()), "url": f"https://recruiting.paylocity.com/Recruiting/Jobs/Details/{j['JobId']}", "location": place, "posted": j.get("PublishedDate") or "", "us": us})
    return out


def breezy(page: str) -> list[dict]:
    out = []
    for j in json.loads(page):
        at = j.get("location") or {}
        us = (at.get("country") or {}).get("id") == "US"
        place = ", ".join(x for x in (at.get("city"), (at.get("state") or {}).get("id"), "United States" if us else at.get("name")) if x)
        out.append({"title": " ".join(j["name"].split()), "url": j["url"], "location": place, "posted": j.get("published_date") or "", "us": us, "company": (j.get("company") or {}).get("name") or ""})
    return out


PAGES = {"paylocity": ("https://recruiting.paylocity.com/Recruiting/Jobs/All/{}", paylocity), "breezy": ("https://{}.breezy.hr/json", breezy)}


def ask(site: str, slug: str) -> list[dict]:
    """这家现在挂着的岗位。网站拒绝了报 boards.Limited；别的读不到就当没有，下一轮再看。"""
    if site not in PAGES:
        got = boards.ask((site, slug))
        for j in got:  # 有的公司把岗位放在自己的网站上，换成 Greenhouse 的地址，程序认得、也填得了
            if site == "greenhouse" and (m := re.search(r"(?:gh_jid=|/jobs/)(\d+)", j["url"])):
                j["url"] = f"https://job-boards.greenhouse.io/{slug}/jobs/{m[1]}"
        return got
    url, read = PAGES[site]
    try:
        r = http.session(retry_429=False).get(url.format(slug), timeout=20)
        if r.status_code in (403, 429):
            after = r.headers.get("Retry-After", "")
            raise boards.Limited(max(REST, boards.wait_of(after)), after)
        return read(r.text) if r.status_code == 200 else []
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        return []
    finally:
        time.sleep(NAP)


def load() -> dict:
    return {"asked": {}, "good": [], "held": {}, "days": {}} | find_jobs.read_json(STATE, {})


def save(s: dict) -> None:
    part = STATE.with_suffix(".tmp")
    part.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    os.replace(part, STATE)


def turn(names: dict, s: dict, now: float, sizes: dict | None = None) -> dict[str, list[str]]:
    """这一轮看哪些：在招美国实习、又隔了一天的先看，再看最久没看过的。在歇着的网站不看。"""
    out, good = {}, set(s["good"])
    for site, n in (sizes or TURN).items():
        if s["held"].get(site, 0) > now:
            continue
        at = lambda slug: s["asked"].get(f"{site}/{slug}", 0)  # noqa: E731,B023
        first = [x for x in names.get(site, {}) if f"{site}/{x}" in good and now - at(x) > AGAIN]
        rest = sorted((x for x in names.get(site, {}) if x not in set(first)), key=at)
        out[site] = (first + rest)[:n]
    return out


def walk(site: str, slugs: list[str], names: dict, get) -> tuple[list[str], list[dict], float]:
    """一家一家看。返回（看过的，全部岗位，网站要我们歇几秒）。"""
    seen, jobs = [], []
    for slug in slugs:
        try:
            got = get(site, slug)
        except boards.Limited as e:
            return seen, jobs, e.seconds
        seen.append(slug)
        jobs += [{**j, "ats": site, "company": j.get("company") or names[site].get(slug) or slug, "from": "公司自己的招聘页", "slug": slug} for j in got]
    return seen, jobs, 0


def scan(names: dict, get=ask, sizes: dict | None = None) -> tuple[Counter, list[dict]]:
    """扫一轮，合适的放进总表。看过哪些，等放好了才记：中途断了，下次重看。"""
    s, now = load(), time.time()
    todo = turn(names, s, now, sizes)
    with ThreadPoolExecutor(max(len(todo), 1)) as pool:
        got = dict(zip(todo, pool.map(lambda w: walk(w, todo[w], names, get), todo)))
    jobs = [j for _, js, _ in got.values() for j in js]
    interns = [j for j in jobs if sponsor.INTERN.search(j["title"])]
    with closing(board.Board()) as b:
        new, pages, why = more_boards.sift(interns, boards.Wants(b), manager.load_plan())
        here = {w: p for w, p in pages.items() if p["focus"]}  # 方向对的才加进每小时盯的名单
        more_boards.grow(here, "ats-scrapers 2026-12-26")
        added = 0
        if new:
            more_boards.add(new)
            added = more_boards.to_board(b, new)
    for site, (seen, _, wait) in got.items():
        s["asked"] |= {f"{site}/{x}": now for x in seen}
        if wait:
            s["held"][site] = time.time() + wait
    s["good"] = sorted(set(s["good"]) | {f"{j['ats']}/{j['slug']}" for j in interns if j.get("us") or sponsor.in_us(str(j["location"]), j["title"])})
    n = Counter({"公司": sum(len(seen) for seen, _, _ in got.values()), "岗位": len(jobs), "实习": len(interns), "放进总表": added})
    s["days"][str(date.today())] = dict(Counter(s["days"].get(str(date.today()), {})) + n)
    save(s)
    print(f"{time.strftime('%H:%M')} 大名单：看了 {n['公司']} 家、{n['岗位']} 个岗位，其中实习 {n['实习']} 个，放进总表 {added} 个", dict(why), flush=True)
    for site, (_, _, wait) in got.items():
        if wait:
            print(f"  {site} 说太快了，歇 {wait / 60:.0f} 分钟再看它", flush=True)
    for j in new:
        print(f"  + {j['company']} — {j['title']}（{str(j['location'])[:40]}）", flush=True)
    return n, new


def left(names: dict, s: dict) -> dict[str, int]:
    return {site: sum(f"{site}/{x}" not in s["asked"] for x in slugs) for site, slugs in names.items()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", choices=["status"])
    ap.add_argument("--all", action="store_true", help="一轮接一轮，直到没扫过的都扫过一遍")
    a = ap.parse_args()
    names = find_jobs.read_json(NAMES, {})
    if a.cmd:
        s = load()
        for day, n in sorted(s["days"].items())[-7:]:
            print(day, "，".join(f"{k} {v}" for k, v in n.items()))
        print("还没扫过的公司：", left(names, s))
        return
    lock = LOCK.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("大名单已经在扫了")
        return
    while True:
        n, new = scan(names, sizes=FIRST if a.all else None)
        if new:
            subprocess.run([sys.executable, "-B", str(HERE / "tag.py")], timeout=1800)  # 过硬性条件、配简历，配好的自动投
        if not a.all or not any(left(names, load()).values()):
            return
        if not n["公司"]:
            time.sleep(300)  # 都在歇着


if __name__ == "__main__":
    main()
