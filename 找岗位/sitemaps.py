"""公司自己招聘网站公开的岗位目录（robots.txt 里指的 sitemap，SuccessFactors 做的网站都有）：每天看一遍，约一分钟，挑出没见过的美国实习放进总表。

    EasonPilot/.venv/bin/python 找岗位/sitemaps.py            # 看一遍、挑、放进总表。接着运行 tag.py
    EasonPilot/.venv/bin/python 找岗位/sitemaps.py --dry      # 只看挑出哪些，什么都不写

洛克希德·马丁的实习别的榜单上都只有投不了的那个网站，这里才有投得了的。
只读公开网页，不登录、不投递。一家只问两三次；返回 401、403 的一周内不再问，返回 429 的这一轮全停。方向、排除词、每家几个、正文合不合，照 more_boards.sift 的规矩。
名单在 官网目录名单.json（网址 → 公司名）；总表里新出现的 SuccessFactors 网站自动算进来。
"""
from __future__ import annotations

import argparse
import html
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Event
from urllib.parse import unquote, urlsplit

import more_boards  # 它先把 EasonPilot/src 放进 sys.path
import board
import boards
import find_jobs
import manager
import requests
from jobagent import rules

HOSTS = find_jobs.HERE / "官网目录名单.json"
SEEN = find_jobs.HERE / "官网目录_看过.json"  # {"seen": {网站 编号: 哪天读的正文}, "no": {网站: 到几点之前不问}}
LANES, NAP, WEEK, KEEP = 24, 0.5, 7 * 86400, 120
MOST = 150  # 一轮最多读这么多页正文，多的明天再看
_INTERN = re.compile(r"(?i)\bintern(s|ship|ships)?\b|\bsummer\b")
_ST = "|".join(sorted(rules.US_STATES))
_END = re.compile(rf"\b({_ST})\b(?P<zip> \d{{5}}(?: \d{{4}})?)?\s*$")
_US = re.compile(r"(?i)\bunited states\b|\bUSA\b")


class Refused(Exception):
    """这个网站不让程序看。"""


def fetch(s: requests.Session, url: str) -> str:
    r = s.get(url, timeout=25)
    if r.status_code in (401, 403, 429):
        raise Refused(r.status_code)
    return r.text if r.status_code == 200 else ""


def catalogue(host: str, get=fetch) -> list[str]:
    """这个网站目录里的实习网址。"""
    with requests.Session() as s:
        s.headers["User-Agent"] = "job-finder/1.0"
        maps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", get(s, f"https://{host}/robots.txt"))[:3] or [f"https://{host}/sitemap.xml"]
        out, left = [], 8  # 有的目录下面还分几份
        while maps and left:
            left -= 1
            time.sleep(NAP)
            locs = [html.unescape(x) for x in re.findall(r"<loc>\s*([^<\s]+)", get(s, maps.pop(0)))]
            maps += [u for u in locs if u.endswith(".xml")]
            out += [u for u in locs if "/job/" in u and _INTERN.search(_slug(u))]
    return list(dict.fromkeys(out))


def _slug(url: str) -> str:
    """网址里写着地点和岗位名的那一段：Canton-Financial-Analyst-Intern-MI-48187。"""
    parts = urlsplit(url).path.split("/job/", 1)
    return re.sub(r"[-_\s]+", " ", unquote(parts[1].split("/")[0])) if len(parts) == 2 else ""


def _no(url: str) -> str:
    return (re.findall(r"\d{5,}", urlsplit(url).path.rsplit("/job/", 1)[-1].split("/", 1)[-1]) or [""])[-1]


def key(url: str) -> str:
    return f"{urlsplit(url).netloc.lower()} {_no(url)}"


def entry(url: str, company: str) -> dict | None:
    """目录里的一条 → more_boards.sift 认得的岗位；网址上看不出在美国的是 None。州名缩写后面没有邮编的（MI 也是米兰），读了岗位页才算数。"""
    t = _slug(url)
    m = _END.search(t)
    if not _no(url) or not m and not _US.search(t):
        return None
    place = f"{m[1]}, US" if m else "US"
    return {"ats": "successfactors", "company": company, "title": t[:m.start()].strip() if m else t, "url": url.split("?")[0].rstrip("/") + "/?ats=successfactors", "location": place,
            "posted": "", "us": True, "from": f"公司官网的公开岗位目录（{date.today()}）"}


def _meta(page: str, name: str) -> str:
    m = re.search(rf'itemprop="{name}"\s+content="([^"]*)"', page)
    return " ".join(html.unescape(m[1]).split()) if m else ""


def details(j: dict, page: str) -> dict | None:
    """照岗位页写的改好岗位名、地点、公司名；不在美国的是 None。"""
    land = _meta(page, "addressCountry")
    if land and land.upper() not in ("US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA"):
        return None
    m = re.search(r'itemprop="title"[^>]*>\s*([^<]{4,200})<', page) or re.search(r'property="og:title"\s+content="([^"]{4,200})"', page)
    title = re.sub(r"(?i)\s*job details$", "", " ".join(html.unescape(m[1]).split())) if m else j["title"]
    place = ", ".join(x for x in (_meta(page, "addressLocality"), _meta(page, "addressRegion")) if x)
    return {**j, "title": title, "location": f"{place}, US" if place else j["location"], "company": j["company"] or _meta(page, "hiringOrganization") or more_boards.site_name(j["url"])}


def hosts(rows: list[dict]) -> dict[str, str]:
    """要看的网站和公司名：名单上的，加上总表里挂在公司自己网址上的 SuccessFactors。"""
    out = dict(find_jobs.read_json(HOSTS, {}))
    for r in rows:
        at = urlsplit(r["url"]).netloc.lower()
        if r["ats"] == "successfactors" and "/job/" in r["url"] and not re.search(r"successfactors\.|sapsf\.|ns2cloud", at):
            out[at] = r["company"]  # 总表里的公司名是核对过的
    return out


def scan(names: dict[str, str], no: dict[str, float], get=fetch) -> tuple[list[dict], Counter]:
    """所有网站的实习。no：不让看的，记到几点之前不问。"""
    why, stop, now = Counter(), Event(), time.time()

    def one(host: str) -> list[str]:
        if stop.is_set() or no.get(host, 0) > now:
            return []
        try:
            return catalogue(host, get)
        except Refused as e:
            if e.args[0] == 429:
                stop.set()
                why["返回 429，这一轮不再问"] += 1
            else:
                no[host] = now + WEEK
                why["不让程序看"] += 1
        except (requests.RequestException, ValueError):
            why["没连上"] += 1
        return []

    with ThreadPoolExecutor(LANES) as pool:
        got = list(pool.map(one, names))
    why["网站"], why["实习"] = len(names), sum(map(len, got))
    return [j for host, urls in zip(names, got) for u in urls if (j := entry(u, names[host]))], why


def main(get=fetch) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只看，不写")
    a = ap.parse_args()
    state, today = {"seen": {}, "no": {}} | find_jobs.read_json(SEEN, {}), date.today()
    with closing(board.Board()) as b:
        wants, plan = boards.Wants(b), manager.load_plan()
        found, said = scan(hosts(wants.rows), state["no"], get)
        print("，".join(f"{k} {n}" for k, n in said.most_common()) + f"；在美国的 {len(found)}")
        had, read = set(state["seen"]) | {key(u) for u, _ in wants.pages if "/job/" in u}, []

        def reader(j: dict, _get=None) -> dict | None:
            if len(read) >= MOST:
                raise LookupError("明天再看")
            with requests.Session() as s:
                s.headers["User-Agent"] = "job-finder/1.0"
                try:
                    page = get(s, j["url"].split("?")[0])
                except (Refused, requests.RequestException) as e:
                    raise LookupError(str(e)) from e
            full = details(j, page) if page else None
            full = full and more_boards.on_site(full)
            read.append(key(j["url"]))
            return full

        fresh = [j for j in found if key(j["url"]) not in had and not more_boards.body_no("", j["title"], j["location"])]
        new, _, why = more_boards.sift(fresh, wants, plan, reader=reader)
        print("，".join(f"{k} {n}" for k, n in why.most_common()) + f"；读了 {len(read)} 页，留下 {len(new)} 个")
        for j in new:
            print(f"  {j['company']} — {j['title']}（{j['location']}）{j['url']}")
        if a.dry:
            return
        state["seen"] = {k: d for k, d in state["seen"].items() if (today - date.fromisoformat(d)).days < KEEP} | dict.fromkeys(read, str(today))
        state["no"] = {h: t for h, t in state["no"].items() if t > time.time()}
        more_boards.add(new)
        n = more_boards.to_board(b, new) if new else 0
        boards.write(SEEN, state) if hasattr(boards, "write") else _save(state)
        print(f"总表多了 {n} 个。接着运行 tag.py 过硬性条件、配简历")


def _save(state: dict) -> None:
    import json
    part = SEEN.with_suffix(".tmp")
    part.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    part.replace(SEEN)


if __name__ == "__main__":
    main()
