"""大公司自己的招聘官网（Phenom、Radancy 做的）只是一层外壳，点 Apply 才到真正的投递系统。这里读外壳那一页，拿到背后的链接，程序能投的放进总表。

    EasonPilot/.venv/bin/python 找岗位/fronts.py            # 最近两天新出的，补货时跑，一两分钟
    EasonPilot/.venv/bin/python 找岗位/fronts.py --whole    # 全部翻一遍（约 3,900 个美国实习，看过的不再看），最多十分钟

那天 Greenhouse 这些投空了，从这里一次挑出约 70 个新的（Workday 30、SuccessFactors 19、ApplicantPro 10）。
只读公开网页，不登录、不投递。列表和正文来自 freehire.me（more_boards.py 用的同一个公开搜索）。每家官网一次一页，隔 1.5 秒；
返回 401、403、429，或者要先过防火墙检查的（202 空页），这家一周内不再问，不绕过。方向、排除词、每家几个、正文合不合，照 more_boards.sift 的规矩。
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import more_boards  # 它先把 EasonPilot/src 放进 sys.path
import board
import board_list
import boards
import find_jobs
import manager
import requests
import sponsor
from jobagent import rules

SYSTEMS = ("phenom", "radancy")
SEEN = find_jobs.HERE / "官网外壳_看过.json"  # {"seen": {岗位编号: 哪天看的}, "no": {网站: 到几点之前不问}}
NAP, AT_ONCE, WEEK = 1.5, 40, 7 * 86400
KEEP = 120 * 86400  # 看过的记这么久
AGAIN = 14 * 86400  # 现在投不了的系统、没看出链接的：过这么久再看一遍，那时可能投得了了
_CHECK = re.compile(r"(?i)<title>\s*(just a moment|attention required|access denied|pardon our interruption|security check|request rejected|(verify|confirm) (that )?you)")
_LINKS = [re.compile(p) for p in (r'"applyUrl"\s*:\s*"([^"]+)"', r'data-(?:custom-)?apply-url="([^"]+)"',
                                  r'href="([^"]+)"[^>]*class="[^"]*(?:job-apply|apply)[^"]*"', r'class="[^"]*(?:job-apply|apply)[^"]*"[^>]*href="([^"]+)"')]
_KNOWN = re.compile(r"https?://[^\"'\s<>\\]*(?:myworkdayjobs|myworkdaysite|taleo\.net/careersection|successfactors|oraclecloud|greenhouse\.io|ashbyhq|avature|csod\.com|dayforce|paycor|paylocity)[^\"'\s<>\\]*")
_FLAG = re.compile(r'"(?:im)?[eE]xternalApply"\s*:\s*(true|false)')
_NAME = re.compile(r'"hiringOrganization"\s*:\s*\{[^{}]*?"name"\s*:\s*"([^"]{2,60})"')
_TRACKS = re.compile(r"(?i)utm_\w+|source|src|jobPipeline|shared_id")


class Refused(Exception):
    """这家官网不让程序看。"""


def ready() -> set[str]:
    """程序自己投得了的系统。"""
    return set(manager.TESTED) | {"workday"}


def clean(url: str) -> str:
    """去掉来源标记，Workday 的只留岗位页：带着就和总表里的对不上。"""
    p = urlsplit(html.unescape(url).replace("\\u0026", "&"))
    if "myworkday" in p.netloc:
        return urlunsplit((p.scheme, p.netloc, re.sub(r"/apply(/\w+)?/?$", "", p.path), "", ""))
    if not any(_TRACKS.fullmatch(k) for k, _ in parse_qsl(p.query, keep_blank_values=True)):
        return urlunsplit(p)
    return urlunsplit(p._replace(query=urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKS.fullmatch(k)])))


_COMMON = {"intern", "interns", "internship", "internships", "summer", "fall", "spring", "winter", "program", "co", "op", "coop", "student", "students", "and", "of", "in", "for", "the", "a", "us", "usa", "jr", "r", "req", "remote", "hybrid", "job", "jobs"}
_A_JOB = re.compile(r"(?i)/job/|/jobs?/\d|\d{3,}|[0-9a-f]{8}-[0-9a-f]{4}-|[?&]\w*(job|req)\w*=\w")  # 一个岗位的地址；登录页、首页、脚本不是


def _ids(s: str) -> set[str]:
    """网址里的编号；年份不是。"""
    return {x for x in re.findall(r"\d{4,}", s) if not re.fullmatch(r"20[2-3]\d", x)}


def _words(s: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+", s.lower()) if w not in _COMMON and len(w) > 1}  # engineer 和 engineering 算一样


def _fits(link: str, url: str, title: str) -> int:
    """这个投递链接是不是这一页说的岗位：2 编号一样，1 岗位名对得上，0 看不出来，-1 是别的岗位。"""
    p = urlsplit(link)
    if _ids(p.path + "?" + p.query) & _ids(urlsplit(url).path):
        return 2
    last = lambda path: next((x for x in reversed(path.split("/")) if re.search(r"[a-z]{3}", x) and not re.fullmatch(r"(?=\S*\d)[a-z0-9]{6,}|[0-9a-f-]{36}", x)), "")  # 写着岗位名的那一段  # noqa: E731
    theirs = _words(re.sub(r"_[A-Z]*[-_]?\d[\w-]*$", "", last(p.path.split("/job/", 1)[1]))) if "/job/" in p.path else set()
    ours = _words(title or last(urlsplit(url).path))
    if not theirs or not ours:
        return 0
    return 1 if len(theirs & ours) >= min(len(theirs), len(ours)) * .6 else -1


def behind(page: str, url: str, title: str = "", place: str = "") -> tuple[str, str]:
    """官网这一页背后的投递链接，和页面上写的公司名。在自己网站上填的（Phenom 自己的表）网址带 ?ats=phenom；没有链接、分不清是哪个岗位的，是空的。
    页面上还有“相似岗位”，它们的链接可能排在前面；这个岗位撤了，页面上就只剩它们的。"""
    t = html.unescape(page).replace("\\u002F", "/").replace("\\u0026", "&").replace("\\/", "/")
    own, links = False, {}
    for raw in [m for p in _LINKS for m in p.findall(t)] + _KNOWN.findall(t):
        if "/odata/" in raw:
            own = True  # SuccessFactors 的数据接口不是给人投递的地址：这一家的表在自己网站上
            continue
        try:
            link = clean(raw)
            if raw.startswith("http") and _A_JOB.search(urlunsplit(urlsplit(link)._replace(scheme="", netloc=""))):
                links.setdefault(link, _fits(link, url, title))
        except ValueError:  # 写坏了的网址
            continue
    who = " ".join(m[1].split()) if (m := _NAME.search(t)) else ""
    best = max(links.values(), default=-1)
    first = [x for x, how in links.items() if how == best]
    one = lambda some: len({frozenset(_ids(x)) or x for x in some}) == 1  # 同一个岗位的 jobdetail 和 jobapply 算一个  # noqa: E731
    if best >= 0 and not one(first) and (city := _words(place.split(",")[0])):  # 同名的岗位在几个城市
        first = [x for x in first if city <= _words(x)]
    if best >= 0 and one(first):
        return first[0], who
    if not links and (own or set(_FLAG.findall(t)) == {"false"}):
        return url.split("?")[0] + "?ats=phenom", who
    return "", who


def look(url: str) -> str | None:
    """官网的岗位页；撤下了是 None。"""
    r = requests.get(url, timeout=20, headers={"User-Agent": "job-finder/1.0"})
    if r.status_code in (202, 401, 403, 429) or r.headers.get("x-amzn-waf-action") or r.headers.get("cf-mitigated"):
        raise Refused(r.status_code)
    if r.status_code in (404, 410):
        return None
    r.raise_for_status()
    if _CHECK.search(r.text[:5000]):  # 写着 200 的检查页
        raise Refused(r.status_code)
    here, there = _ids(urlsplit(url).path), urlsplit(r.url).path
    if r.history and (here and not here & _ids(there) or re.search(r"(?i)/(search[\w-]*|jobs?|careers?)/?$", there)):
        return None  # 撤了的岗位被带到搜索页，那里第一个链接是别的岗位的
    return r.text


def listed(days: int | None, wants: boards.Wants, seen: dict, get=more_boards.ask) -> list[dict]:
    """外壳后面还没看过、方向对的美国实习。"""
    out = []
    for system in SYSTEMS:
        try:
            for j in more_boards.search(system, days, get):
                if j["slug"] in seen or not sponsor.INTERN.search(j["title"]) or board_list._NOT_OPEN.search(j["company"]):
                    continue
                if not wants.why_not(more_boards.employer(j["company"]), {**j, "location": more_boards.american(j["location"])}):
                    out.append(j)
        except more_boards.Stopped as e:
            print(f"  {e}，先看已经拉到的")
            break
    return out


def open_all(jobs: list[dict], state: dict, end: float, hop=None, look=look) -> tuple[list[dict], Counter]:
    """每个岗位背后的链接。看完的记进 state，没来得及的下次再看。"""
    hop, n, found, by_host = hop or front, Counter(), [], defaultdict(list)
    for j in jobs:
        if time.time() > end:
            n["下次再看"] += 1
            continue
        try:
            url = hop(j["url"])
        except more_boards.Stopped as e:
            print(f"  {e}，这一轮不再问它")
            break
        host = urlsplit(url).netloc
        if not url:
            n["没拿到官网链接"] += 1
        elif state["no"].get(host, 0) > time.time():
            n["官网不让看"] += 1
        elif rules.detect_ats(url) in ready():  # 直接就是投递系统的
            found.append({**j, "url": clean(url), "ats": rules.detect_ats(url)})
            state["seen"][j["slug"]] = int(time.time())
        else:
            by_host[host].append({**j, "page": url})

    def one_site(item) -> None:
        host, todo = item
        failed = 0
        later = lambda slug: state["seen"].__setitem__(slug, int(time.time()) - KEEP + AGAIN)  # noqa: E731
        for i, j in enumerate(todo):
            if time.time() > end:
                n["下次再看"] += len(todo) - i
                return
            try:
                page = look(j["page"])
            except Refused:
                state["no"][host] = time.time() + WEEK
                n["官网不让看"] += len(todo) - i
                return
            except requests.RequestException:
                failed += 1
                if failed >= 3:  # 整个网站坏了，不一个一个问
                    n["连不上"] += len(todo) - i + 2
                    return
                continue
            finally:
                time.sleep(NAP)
            if failed:
                n["连不上"] += failed
                failed = 0
            state["seen"][j["slug"]] = int(time.time())
            if page is None:
                n["已经撤了"] += 1
                continue
            url, who = behind(page, j["page"], j["title"], str(j.get("location") or ""))
            ats = rules.detect_ats(url) if url else ""
            if ats in ready():
                name = who if who and re.fullmatch(r"[\w-]+(\.[\w-]+)+", j["company"]) else j["company"]  # 转载有时把网址当公司名
                found.append({**{k: v for k, v in j.items() if k != "page"}, "url": url, "ats": ats, "company": name})
            else:
                n[f"投不了的系统（{ats or '没有链接'}）"] += 1
                later(j["slug"])
        if failed:
            n["连不上"] += failed

    with ThreadPoolExecutor(AT_ONCE) as pool:
        list(pool.map(one_site, by_host.items()))
    return found, n


def front(url: str) -> str:
    """freehire 的“去官网”链接 → 官网链接，不跟过去。"""
    try:
        r = more_boards.http.session(retry_429=False).get(url, allow_redirects=False, timeout=20)
    except requests.RequestException:
        return ""
    finally:
        time.sleep(more_boards.NAP["freehire"])
    if r.status_code in (401, 403, 429):
        raise more_boards.Stopped(f"freehire 返回 {r.status_code}")
    to = r.headers.get("location") or ""
    return to if to.startswith("https://") else ""


def save(state: dict) -> None:
    now = time.time()
    state = {"seen": {k: t for k, t in state["seen"].items() if now - t < KEEP}, "no": {k: t for k, t in state["no"].items() if t > now}}
    part = SEEN.with_suffix(".tmp")
    part.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(part, SEEN)


def run(whole: bool, seconds: float) -> int:
    end, state = time.time() + seconds, {"seen": {}, "no": {}} | find_jobs.read_json(SEEN, {})
    with closing(board.Board()) as b:
        wants = boards.Wants(b)
        found, n = open_all(jobs := listed(None if whole else 2, wants, state["seen"]), state, end)
        save({"seen": find_jobs.read_json(SEEN, {}).get("seen", {}), "no": state["no"]})  # 哪家不让看，马上记：后面断了也不再去问
        missed, plan = set(), manager.load_plan()

        def reader(j: dict, get) -> dict:
            """正文没拿到不等于岗位关了：这一个下次再看。"""
            if time.time() > end + 300 or not (full := more_boards.copied(j)):
                missed.add(j["slug"])
                raise LookupError("没拿到正文")
            return full
        new, pages, why = more_boards.sift(found, wants, plan, reader=reader)
        for slug in missed:
            state["seen"].pop(slug, None)
        for j in found:
            if j["ats"] == "workday" and not more_boards.worth_finding(j["url"], plan) and j["slug"] in state["seen"]:
                state["seen"][j["slug"]] = int(time.time()) - KEEP + AGAIN  # 这个机房现在进不去
        more_boards.add(new)
        added = more_boards.to_board(b, new) if new else 0
    more_boards.grow({w: p for w, p in pages.items() if w[0] in ("greenhouse", "ashby", "workday") and p["focus"]}, f"fronts.py {time.strftime('%Y-%m-%d')}")
    save(state)  # 放好了才记：中途断了，下次重看
    print(f"官网外壳：没看过的 {len(jobs)} 个，找到能投的链接 {len(found)} 个，放进总表 {added} 个；" + "，".join(f"{k} {v}" for k, v in (n + why).most_common()))
    for j in new:
        print(f"  + {j['company']} — {j['title']}（{str(j['location'])[:40]}）")
    return added


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--whole", action="store_true", help="全部翻一遍，不只最近两天")
    ap.add_argument("--seconds", type=float, help="最多看多久")
    a = ap.parse_args()
    run(a.whole, a.seconds or (600 if a.whole else 180))


if __name__ == "__main__":
    sys.exit(main())
