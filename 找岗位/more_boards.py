"""扩大找岗位的范围：boards.py 只扫名单里的公司；这里去公开的职位搜索里找名单以外的公司，新公司加进名单，新岗位加进 网上找到的.json。

    EasonPilot/.venv/bin/python 找岗位/more_boards.py                 # 全部找一遍，约 15 分钟，一天一次就够
    EasonPilot/.venv/bin/python 找岗位/more_boards.py --fresh         # 只看最近两天新出的，约 1 分钟，可以每小时跑
    EasonPilot/.venv/bin/python 找岗位/more_boards.py --out 新.json    # 只写到这个文件，名单和 网上找到的.json 都不动
    EasonPilot/.venv/bin/python 找岗位/more_boards.py --add 新.json    # 把一份挑好的岗位加进 网上找到的.json，并且放进总表（只放这几个）
    EasonPilot/.venv/bin/python 找岗位/more_boards.py --check 代号.txt # 一行一个“greenhouse 代号”，问公开接口，在招美国实习的加进名单

三个来源，都只读公开接口，不投递、不登录：
1. freehire.me：公开的职位搜索，个人用免费，不用账号。只问程序真投成过的系统（SYSTEMS）上的美国实习；它给的编号里有招聘页代号，拼得出官网链接。
   那天 Greenhouse、Ashby 投空了，这三种有 6,900 个美国实习，从来没从这里找过。它们没有可以整页扫的公开接口，只在这里找，不进 boards.py 的名单。
2. 名单里的 Workday 招聘页：只问 总管计划.yaml 写着“进得去的机房”的，用它公开的岗位列表，一家一次，隔 6 秒，每次 40 家轮着来。
3. EasonPilot 从榜单拉到、一直压着的 Workday 岗位：补货不拿 Workday（怕拿来一堆进不去的），进得去的那几个机房的也跟着压住了，在这里放出来。
Greenhouse、Ashby 的新岗位再问一次官方接口，确认还开着、看过正文，才算数。碰到 429、403 或人机验证，那个网站这一轮就不再问。
方向、排除词、co-op、一家最多几个，都用 boards.py 的规矩；正文写明只收本科生、只收博士、在别的学期的也去掉。硬性条件最后还是 gate.py 判断。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from collections import Counter
from contextlib import closing
from datetime import datetime
from itertools import chain
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import boards  # 它先把 EasonPilot/src 放进 sys.path
import board
import board_list
import find_jobs
import gate
import manager
import requests
import season
import sponsor
import twins
import yaml
from jobagent import http, jd, rules

FREEHIRE = "https://freehire.me/api/v1/jobs/search"
SYSTEMS = ("greenhouse", "ashby", "oracle", "paylocity", "breezy", "successfactors", "workday")  # 程序真能自动投的。早就能投，五千多个美国实习从来没从这里找过
ON_SITE = {"paylocity", "breezy", "successfactors", "oracle"}  # 正文到官网的岗位页上读（find_jobs.read_job），没有现成的接口
DEEPEST = 9900  # 它最多翻到第 10,000 个；多了就按类别拆成两半问
# 程序后来打通了，这里一直没问，三千多个美国实习没找过（那天从 Paycor 挑出 70 个新的）。
# 官网链接由 link() 照编号拼，不走 freehire 的“去官网”跳转（/api/v1/go/…）：它的 robots.txt 不让程序走那条。拼出来的和公开数据集里的网址对过，一模一样。
# Cornerstone、Avature、Pinpoint 的编号里少一截（第几个招聘站、网址中间那段、岗位的长编号），用见过的网址和它们公开的岗位列表补（shapes、pinpoint_links）；补不出来的不要。
# Taleo、Cornerstone 的官网要浏览器才显示正文，Avature 有的公司不让程序读岗位页，这三种先读 freehire 上的转载，和 Workday 一样。
# ClearCompany 在它那里叫 hrmdirect，编号和官网的 jobId 一样。Dayforce 一天投不了几个，不在这里找
BY_COPY = {"taleo", "cornerstone", "avature", "paycor"}  # 正文先读公开转载：前三个不开浏览器官网只给一页菜单，字数还不少，会被当成正文
CLOSED = {"paycor", "avature"}  # robots.txt 不许程序成批读岗位页的：转载没有就算没能核对，不去官网读
BY_NUMBER = ("paycor", "applicantpro", "taleo", "cornerstone", "avature", "pinpoint", "teamtailor", "hrmdirect")
OURS = {"hrmdirect": "clearcompany"}  # freehire 的叫法 → 我们的叫法
NO_LIST = {OURS.get(s, s) for s in BY_NUMBER}  # 没有可以整页扫的公开接口，不进 boards.py 的名单
FRONTS = ("phenom", "radancy")  # 不是投递系统，是大公司官网的外壳，真正的链接在它后面：fronts.py 去读
NAP = {"freehire": 0.6, "greenhouse": 1.0, "ashby": 1.0, "workday": 6.0, "site": 1.0}  # 问完一次歇几秒
SITES = 40  # 每次问几家 Workday
STATE = find_jobs.HERE / "招聘页_workday.json"  # 每家 Workday 上次几点问的


class Stopped(Exception):
    """网站拒绝了，或者说太快了：这一轮不再问它。"""


def ask(site: str, url: str, body: dict | None = None, **params):
    """读一个公开接口。没有这一页是 None；429、403、人机验证就停。"""
    s, me = http.session(retry_429=False), {"User-Agent": "job-finder/1.0"} if site == "freehire" else None  # 它请程序说明自己是程序
    try:
        r = s.post(url, json=body, timeout=30) if body else s.get(url, params=params or None, timeout=30, headers=me)
    except requests.RequestException:
        return None
    finally:
        time.sleep(NAP[site])
    if r.status_code in (401, 403, 429) or r.headers.get("cf-mitigated"):
        raise Stopped(f"{site} 返回 {r.status_code}，Retry-After：{r.headers.get('Retry-After') or '没写'}")
    try:
        return r.json() if r.status_code == 200 else None
    except ValueError:
        return None


# ------------------------------------------------------------------ 来源一：freehire.me

def shapes(urls) -> dict[tuple[str, str], str]:
    """见过的网址 → 这家公司的网址怎么写：Cornerstone 是第几个招聘站（一家有几个的，用见得最多的），Avature 是中间那段（careers、en_US/careers）。"""
    seen: dict[tuple[str, str], Counter] = {}
    for url in urls:
        if m := re.search(r"//([\w-]+)\.csod\.com/ux/ats/careersite/(\d+)/", url or ""):
            seen.setdefault(("cornerstone", m[1].lower()), Counter())[m[2]] += 1
        elif m := re.search(r"//([^/]+\.avature\.net)/((?:[\w-]+/)*?)(?:JobDetail|FolderDetail|JobApplication)\b", url or ""):
            seen.setdefault(("avature", m[1].lower()), Counter())[m[2]] += 1
        elif m := re.search(r"//([^/]+)/(?:[a-z-]+/)?job/[^/]+/[^/]+/\d+/(\d{6,})$", url or ""):  # Radancy 的只能一个岗位一个岗位记
            seen.setdefault(("radancy", f"{m[1].lower()}:{m[2]}"), Counter())[url] += 1
    return {k: n.most_common(1)[0][0] for k, n in seen.items()}


SHAPES = find_jobs.HERE / "网址写法.json"  # dataset.py 每天从公开数据集整理：["cornerstone", "justborn", "1"]。只有总表里见过的公司不够用


def read_shapes() -> dict[tuple[str, str], str]:
    return {(system, page): shape for system, page, shape in find_jobs.read_json(SHAPES, [])}


def link(system: str, number: str, known: dict | None = None) -> str:
    """它的编号 → 官网链接。acme:123（Greenhouse、Ashby），acme.wd12.myworkdayjobs.com/Careers:/job/…（Workday）。known：shapes() 给的，拼不出来的是空的。"""
    page, _, job = number.partition(":")
    if system == "paycor":
        return f"https://recruitingbypaycor.com/career/JobIntroduction.action?clientId={page}&id={job}"
    if system == "applicantpro":
        return f"https://{page}.applicantpro.com/jobs/{job}"
    if system == "hrmdirect":
        return f"https://apply.clearcompany.com/{page}?jobId={job}"
    if system == "taleo":  # acme.taleo.net/ex:260008LF
        host, _, section = page.partition("/")
        return f"https://{host}/careersection/{section}/jobdetail.ftl?job={job}&lang=en"
    if system == "teamtailor":  # 公司自己的网址看不出是哪种系统，?ats= 让程序认出来
        return f"https://{page}/jobs/{job}" + ("" if page.endswith(".teamtailor.com") else "?ats=teamtailor")
    if system in ("cornerstone", "avature"):
        shape = (known or {}).get((system, page.lower()))
        if shape is None:
            return ""
        return f"https://{page}.csod.com/ux/ats/careersite/{shape}/home/requisition/{job}?c={page}" if system == "cornerstone" else f"https://{page}/{shape}JobDetail/{job}"
    if system == "pinpoint":
        return (known or {}).get((system, job), "")
    if system == "phenom":  # jobs.acme.com:ACMEUS123EXTERNALENUS：最后几个字母就是网址里的 /us/en/
        site = re.search(r"([A-Z]{2})(GLOBAL|[A-Z]{2})$", job)
        return f"https://{page}/{site[2].lower()}/{site[1].lower()}/job/{job}" if site else ""
    if system == "radancy":  # 网址中间两段拼不出来，公开数据集里有的才行
        return (known or {}).get((system, number.lower()), "")
    if system == "greenhouse":
        return f"https://job-boards.greenhouse.io/{page}/jobs/{job}"
    if system == "ashby":
        return f"https://jobs.ashbyhq.com/{quote(unquote(page))}/{job}"
    if system == "paylocity":
        return f"https://recruiting.paylocity.com/Recruiting/Jobs/Details/{job}"
    if system == "breezy":
        return f"https://{page}.breezy.hr/p/{job}"
    if system == "successfactors":  # 网址中间那段写什么都打得开，它只认编号；?ats= 让程序认出这是哪种系统
        return f"https://{page}/job/x/{job}/?ats=successfactors"
    host, _, rest = page.partition("/")
    if system == "oracle":  # acme.fa.us2.oraclecloud.com/CX_1:54646
        return f"https://{host}/hcmUI/CandidateExperience/en/sites/{rest}/job/{job}"
    return f"https://{host}/{'recruiting/' if host.endswith('.myworkdaysite.com') else ''}{rest}{job}"


def pinpoint_links(page: str, get=ask) -> dict[tuple[str, str], str]:
    """Pinpoint 的编号是数字，网址里是另一个长编号：这家公开的岗位列表上两样都有。"""
    host = page if "." in page else f"{page}.pinpointhq.com"
    return {("pinpoint", str(j["id"])): j["url"] for j in (get("site", f"https://{host}/postings.json") or {}).get("data") or [] if j.get("url")}


def search(system: str, days: int | None = None, get=ask, known: dict | None = None):
    """这个招聘系统上的美国实习，一个一个给出来。seniority 和 employment_type 各漏一些，两样都问。known：shapes() 给的。"""
    done, known, slug = set(), dict(known or {}), system in FRONTS or system in BY_NUMBER  # slug：正文要读转载的，没有它的转载编号就读不到
    listed: set[str] = set()  # 问过岗位列表的 Pinpoint 公司
    base = {"source": system, "countries": "US", "limit": 100, "sort": "posted_at", "order": "desc"} | ({"open_within_days": days} if days else {})
    todo = [{**base, "seniority": "intern"}, {**base, "employment_type": "internship"}]
    while todo:
        ask_for, offset, total = todo.pop(0), 0, 1
        while offset < total:
            d = get("freehire", FREEHIRE, **ask_for, offset=offset)
            if not d or d["meta"].get("ignored_params") or d["meta"].get("ignored_values"):  # 条件它没认，给的就是全部职位，不能用
                break
            total = d["meta"]["total"]
            if total > DEEPEST and not any(k.startswith("category") for k in ask_for):
                todo += [{**ask_for, "category": "other"}, {**ask_for, "category_exclude": "other"}]
                break
            for j in d["data"]:
                if j["external_id"] not in done and not j.get("closed_at"):
                    done.add(j["external_id"])
                    if slug and not j.get("public_slug") or not sponsor.intern(j["title"]):
                        continue
                    if system == "pinpoint" and ("pinpoint", j["external_id"].partition(":")[2]) not in known and (page := j["external_id"].partition(":")[0]) not in listed:
                        listed.add(page)
                        known |= pinpoint_links(page, get)
                    if not (url := link(system, j["external_id"], known)):  # 它的“去官网”链接（/api/v1/go/）robots.txt 写明不许程序走，所以照编号自己拼
                        continue
                    yield {"ats": OURS.get(system, system), "company": (j.get("company") or "").strip(), "title": " ".join(j["title"].split()), "url": url,
                           "location": j.get("location") or "", "posted": j.get("posted_at") or "", "us": True, "from": "freehire.me 公开职位搜索"} | ({"slug": j["public_slug"]} if slug else {})
            offset += 100
            if offset >= DEEPEST or not d["data"]:
                break


def around(get=ask):
    """圣路易斯和周边的实习、co-op、兼职，哪个学期的都要：按地名搜，上面按“实习”筛的会漏掉 co-op。"""
    done = set()
    for place in ("St. Louis", "Saint Louis", "Chesterfield Missouri", "Maryland Heights"):
        for kind in ("intern", "co-op", "part-time intern"):
            for j in (get("freehire", FREEHIRE, q=f"{place} {kind}", countries="US", limit=100) or {}).get("data") or []:
                number, where = j["external_id"], j.get("location") or ""
                if j.get("source") in SYSTEMS and (j["source"], number) not in done and not j.get("closed_at") and season.local(f"{where} {j['title']}"):
                    done.add((j["source"], number))
                    yield {"ats": j["source"], "company": (j.get("company") or "").strip(), "title": " ".join(j["title"].split()), "url": link(j["source"], number),
                           "location": where if season.local(where) else "St. Louis, MO", "posted": j.get("posted_at") or "", "us": True, "from": "freehire.me 公开职位搜索（圣路易斯）"}


# ------------------------------------------------------------------ 来源二：Workday 公开的岗位列表

def lists(site: str) -> tuple[str, str]:
    """名单里的写法（wd1.myworkdaysite.com/acmecorp/Acme_Corp_Careers、acme.wd12.myworkdayjobs.com/Careers）→（岗位列表的接口，岗位链接的开头）。"""
    host, *rest = site.split("/")
    tenant = rest[0] if len(rest) > 1 else host.split(".")[0]
    return f"https://{host}/wday/cxs/{tenant}/{rest[-1]}", f"https://{host}/{'recruiting/' + tenant + '/' if len(rest) > 1 else ''}{rest[-1]}"


def let_in(url: str, plan: dict) -> bool:
    return manager.let_in({"ats": rules.detect_ats(url), "url": url}, plan)


def worth_finding(url: str, plan: dict) -> bool:
    """这个机房的岗位要不要拿：进得去的，加上投成过的那几个（原来只拿 wd12，公开搜索里一万四千个美国实习几乎都没看）。"""
    more = plan.get("Workday进得去的机房") and plan.get("Workday也去找的机房") or []
    return let_in(url, {**plan, "Workday进得去的机房": [*(plan.get("Workday进得去的机房") or []), *more]})


def openings(site: str, company: str, get=ask) -> list[dict] | None:
    """这家挂着的实习。它按相关程度排，翻到一整页都不是实习为止。读不到是 None。"""
    api, start = lists(site)
    out, offset = [], 0
    while offset < 200:
        d = get("workday", api + "/jobs", {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": "intern"})
        if d is None:
            return out or None
        page = [j for j in d.get("jobPostings") or [] if sponsor.intern(j.get("title")) and j.get("externalPath")]
        out += [{"ats": "workday", "company": company, "title": " ".join(j["title"].split()), "url": start + j["externalPath"], "location": j.get("locationsText") or "", "posted": "",
                 "from": "Workday 公开的岗位列表"} for j in page]
        offset += 20
        if not page or offset >= (d.get("total") or 0):
            break
    return out


# ------------------------------------------------------------------ 来源三：榜单里压着的 Workday

def held_back(wants: boards.Wants, plan: dict) -> list[dict]:
    """EasonPilot 已经拉到、还没筛过、总表里也没有的。放出来的不算“已经有了”。"""
    on_board = {r["id"] for r in wants.rows} | {rules.job_id(w["url"]) for w in find_jobs.read_json(find_jobs.WEB_JOBS, [])}
    mine = [j for j in find_jobs.load_jobs() if j["ats"] == "workday" and j["source"] != "网上搜索" and not j["off_focus"] and j["id"] not in on_board and worth_finding(j["url"], plan)]
    wants.seen -= {j["id"] for j in mine}
    return [{"ats": "workday", "company": j["company"], "title": j["title"], "url": j["url"], "location": j["location"], "posted": "", "us": True, "from": "公开榜单里压着的 Workday"} for j in mine]


# ------------------------------------------------------------------ 挑

_SUMMER = re.compile(r"(?i)summer\s*(of\s*)?'?(20)?27|(may|june)[^.]{0,30}2027|2027 summer")
_OTHER = re.compile(r"(?i)\b(spring|winter|fall|autumn)\s*(/\s*\w+\s*)?(semester\s*)?'?20(26|27)|summer (of )?2026|\b2026 (summer|fall)")
_STUDIES = re.compile(r"(?i)graduat|enrol|matriculat|return|degree|diploma|class of|stand?ing\b|sophomore|junior|senior|coursework|\bstudies\b|\bGPA\b")  # 季节说的是哪时候毕业、在读，不是哪时候实习
_DOCTOR = re.compile(r"(?i)(currently|must be|be)\b[^.;]{0,40}\b(pursuing|enrolled|working towards?)\b[^.;]{0,30}\bph\.?\s?d\b(?![^.;]{0,60}\b(master|m\.?s\b))")
_MASTER = re.compile(r"(?i)\bmaster|\bM\.?S\b|\bbachelor|\bB\.?S\b|undergrad|\bMBA\b")


_SCHOOL = re.compile(r"\((?:U[A-Z][a-z]+|UT [A-Z]\w+|UC [A-Z]\w+|[A-Z][\w&. ]* (?:University|College|State))\)|\b(?:SUNY|CUNY)\b")  # “Summer Analyst (UMiami)”“SUNY Summer Intern”：只招那所学校的


def _other_term(t: str) -> str:
    """正文写的是别的时间的实习：“Our Spring 2027 internship”。同一句里说毕业、在读的不算（“graduating between Fall 2027 and Spring 2028”“returning to school in Fall 2027”）：
 一律当成别的季节，公开搜索里标题没写年份的、连标题写着 Summer 2027 的都丢过。放过来的还有 gate.py 读全文。"""
    for m in _OTHER.finditer(t):
        before = re.split(r"[.;:!?•]\s", t[max(0, m.start() - 160):m.start()])[-1]
        if not _STUDIES.search(before) and not re.match(r"(?i)[^.;]{0,40}\b(graduat|enrol)", t[m.end():]):
            return m[0]
    return ""


def body_no(text: str, title: str = "", place: str = "") -> str:
    """标题和正文里一看就不行的。拿不准的都留给 gate.py。"""
    t = " ".join(text.split())
    if m := re.search(r"(?i)\bskill ?br", title):
        return "只招快退役的军人（SkillBridge）"
    if m := _SCHOOL.search(title):
        return f"只招 {m[0]} 的学生"
    here = season.local(f"{place} {title}")  # 圣路易斯的日常实习也要
    if not here and (m := re.search(r"(?i)year[- ]?rou[n]?d|off[- ]cycle|academic year", title)):
        return f"不是暑期的（{m[0]}）"
    if not here and not _SUMMER.search(f"{title} . {t}") and (other := _other_term(t)):
        return f"正文写的是 {other}"
    if gate.undergrad_line(t):
        return "正文只提本科生"
    return "只收博士" if _DOCTOR.search(t) and not _MASTER.search(t) else ""


def plain(text: str) -> str:
    return jd.html_to_text(html.unescape(text or ""))


_STATE = re.compile(r"/job/[^/]*(?:\b(?:%s)|United-States[^/]*|USA?)(?=[-/])" % "|".join(sorted(rules.US_STATES)))  # 列表上只写“3 Locations”，网址里还有第一个城市：/job/Peoria-IL/


def posting(url: str) -> str:
    """SuccessFactors、Oracle 的同一个岗位，网址中间那段每个榜单写得不一样，只有网站和编号是准的。别的系统是空的。"""
    p = urlsplit(url)
    oracle = p.netloc.lower().endswith(".oraclecloud.com")  # 同一个岗位挂在几个站点（CX_1、CX_2001）、公司名各写各的：INL 和某公司
    m = re.search(r"/job/(\d+)" if oracle else r"/job/(?:.*/)?(\d{6,})/?$", p.path)
    return f"{p.netloc.lower()} {m[1]}" if m else ""


def one_job(url: str) -> str:
    """同一个岗位两种网址写法，只认网站和编号：上面两种系统；Dayforce（招聘页名字大小写不一样）；Phenom。认不出是空的。"""
    p = urlsplit(url)
    if key := posting(url):
        return key
    if (p.hostname or "").endswith("dayforcehcm.com") and (m := re.search(r"/([\w-]+)/[\w-]+/jobs/(\d+)", p.path)):
        return f"dayforce {m[1].lower()} {m[2]}"
    if m := re.match(r"/[a-z]{2,6}/[a-z]{2}/job/([\w-]+)", p.path):
        digits = re.findall(r"\d{4,}", m[1])
        return f"{(p.hostname or '').lower()} {digits[-1]}" if digits else ""
    return ""


STATES = ("Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware Florida Georgia Hawaii Idaho Illinois Indiana Iowa Kansas Kentucky Louisiana Maine Maryland Massachusetts Michigan Minnesota "
          "Mississippi Missouri Montana Nebraska Nevada Ohio Oklahoma Oregon Pennsylvania Tennessee Texas Utah Vermont Virginia Washington Wisconsin Wyoming").split() + ["New Hampshire", "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Rhode Island", "South Carolina", "South Dakota", "West Virginia"]
_HERE = re.compile(r"\b(US|USA|United States|UNITED STATES)\b|(?i:\b(%s)\b)" % "|".join(sorted(STATES)))  # SuccessFactors 的地点带国家：“Winnenden, DE, 71364”是德国，不是特拉华


def on_site(j: dict) -> dict | None:
    """到官网的岗位页上读正文。读不到、网站不让读的算没能核对，不放进来。"""
    d = find_jobs.read_job({**j, "id": rules.job_id(j["url"])})
    time.sleep(NAP["site"])
    if d["open"] is False:
        return None
    if not d["jd"]:
        raise LookupError(d["problem"])
    place = j["location"] or d["location"]
    here = _HERE.search(place) if j["ats"] == "successfactors" else sponsor.in_us(place, j["title"]) or not re.search(r",\s*[A-Z]{2}\b", place)
    return {**j, "jd": d["jd"], "location": place, "us": not place or bool(here and j.get("us"))}


def by_number(j: dict) -> dict | None:
    """读官网上的正文；读不到的读转载。已经关了是 None。"""
    if j["ats"] in BY_COPY:
        if (full := copied(j)) or j["ats"] not in CLOSED:
            return full or on_site(j)
        raise LookupError("没有转载")
    try:
        return on_site(j)
    except LookupError:
        if not (full := copied(j)):
            raise
        return full


def copied(j: dict) -> dict | None:
    """freehire 上这个岗位的转载，按它自己的编号拿，不会拿错。"""
    try:
        d = jd._copy_detail(http.get_public_json(f"{jd.FREEHIRE}/jobs/{quote(j['slug'])}").get("data") or {})
    except (requests.RequestException, http.RateLimited, ValueError):
        return None
    finally:
        time.sleep(NAP["freehire"])
    return d and {**j, "jd": d.text, "location": j["location"] or d.location}


def site_name(url: str) -> str:
    """招聘网站自己写的公司名（搜索里有的只写了网址 careers.aecc.com）。"""
    try:
        t = http.session(retry_429=False).get(url, timeout=20).text
    except requests.RequestException:
        return ""
    m = re.search(r'og:site_name"?\s+content="([^"]+)', t) or re.search(r'hiringOrganization"[^>]*content="([^"]+)', t)
    return " ".join(html.unescape(m[1]).split()) if m else ""


def read(j: dict, get=ask) -> dict | None:
    """官网现在的样子：正文、地点、公司名。已经关了是 None。"""
    if j["ats"] in NO_LIST:  # 不能看 slug：大名单（big_list.walk）给每个岗位也写了 slug，是公司代号
        return by_number(j)
    if j["ats"] in ON_SITE:
        return on_site(j)
    if j["ats"] == "workday":  # 正文只读 freehire 上的转载，不去问官网（settings.yaml 的 workday_direct: false）
        try:
            d = jd.public_copy(j["url"], j["company"], j["title"])
        except (requests.RequestException, http.RateLimited, ValueError):
            d = None
        place = (d and d.location) or j["location"]
        return {**j, "jd": d.text if d else "", "location": place, "us": j.get("us") or sponsor.in_us(place, j["title"]) or bool(_STATE.search(j["url"])), "company": j["company"] or employer(d.company if d else "") or lists(_site(j["url"]))[0].split("/")[-2]}  # 实在不知道就用网址里的代号
    page, job = (urlsplit(j["url"]).path.strip("/").replace("/jobs/", "/").split("/") + [""])[:2]
    if j["ats"] == "greenhouse":
        d = get("greenhouse", f"{boards.API['greenhouse'].format(page)}/{job}")
        return d and {**j, "jd": plain(d.get("content")), "title": " ".join(d["title"].split()), "location": (d.get("location") or {}).get("name") or j["location"], "company": employer(d.get("company_name") or "") or j["company"], "us": False}  # 在不在美国以官网写的地点为准
    d = get("ashby", boards.API["ashby"].format(page))
    mine = next((x for x in (d or {}).get("jobs") or [] if x["jobUrl"].rstrip("/").endswith(job) and x.get("isListed", True)), None)
    return mine and {**j, "jd": plain(mine.get("descriptionHtml")) or mine.get("descriptionPlain") or "", "title": " ".join(mine["title"].split()), "location": mine.get("location") or j["location"], "us": False}


_FOR_WHOM = re.compile(r"(?i)[\s\-–:,(]+(interns|early careers?( portal)?|campus( careers)?|internal( postings)?|students?)\)?\s*$")  # board_list.employer_name 没去掉的


def employer(name: str) -> str:
    """只留公司名，一家最多投几个才数得对：某公司 - Interns，某公司 Early Careers Portal，0001 某公司 Bank（Workday 的雇主编号）。"""
    name = board_list.employer_name(re.sub(r"^(0\d+\s*[\-–:]?|\d{3,}\s*[\-–:])\s*", "", name))
    return _FOR_WHOM.sub("", name) or name


_A_PAGE = re.compile(r"(?i)^([\w-]+)\.(?:taleo\.net|wd\d+\.myworkdayjobs\.com)(?:/|$)")  # 搜索里没有公司名的，写的是招聘页：textron.taleo.net/textron_ur


def called(company: str, url: str, known: dict[str, str]) -> str:
    """公司名那里写着招聘页的，用这个网站以前写过的公司名；没写过的用网址里的那个词。"""
    m = _A_PAGE.match(company)
    return (known.get(urlsplit(url).hostname or "") or m[1].capitalize()) if m else company


def _site(url: str) -> str:
    p = urlsplit(url)
    parts = [x for x in p.path.split("/job/", 1)[0].split("/") if x and x != "recruiting" and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", x)]
    return "/".join([p.netloc, *parts])


def page_of(j: dict) -> tuple[str, str]:
    """这个岗位在哪个招聘页上：名单里的（ats，board）。"""
    if j["ats"] in NO_LIST:
        return j["ats"], j["company"]
    if j["ats"] in ON_SITE:
        return j["ats"], urlsplit(j["url"]).hostname if j["ats"] != "paylocity" else j["company"]
    if j["ats"] == "workday":
        return "workday", _site(j["url"])
    return next(iter(boards.known([(j["url"], "")])), ("other", urlsplit(j["url"]).hostname or ""))  # 公司自己的网址看不出代号，别的系统没有名单


def american(place) -> str:
    """已经知道在美国的，地点只写 US；圣路易斯的留着地名，不然“日常实习只要圣路易斯的”认不出来。"""
    return "St. Louis, MO" if season.local(str(place)) else "US"


def sift(found, wants: boards.Wants, plan: dict, get=ask, reader=None) -> tuple[list[dict], dict, Counter]:
    """返回（新岗位，挂着美国实习的招聘页，每种原因各几个）。reader：正文已经有了的（dataset.py），不用再去问网站。"""
    reader = reader or read
    new, pages, why, stopped = [], {}, Counter(), set()
    had = {one_job(u) for u, _ in wants.pages} - {""}
    on_board = {twins.by_number(r["url"]) for r in wants.rows} - {None}  # 照编号拼的网址和总表里存的常常差一截（有没有标题、&lang=en、isolvedhire），公司名两边也各写各的：投过的会当成新的再进来一次
    names = {urlsplit(u).hostname: c for u, c in reversed(wants.pages) if posting(u)}  # 这个招聘网站以前写的是哪家公司
    known = {urlsplit(u).hostname: c for u, c in reversed(wants.pages) if re.search(r"\.(taleo\.net|myworkdayjobs\.com)/", u) and not _A_PAGE.match(c)}
    for j in found:
        if not (j.get("intern") or sponsor.intern(j["title"])) or board_list._NOT_OPEN.search(j["company"]) or (j["ats"] == "workday" and not worth_finding(j["url"], plan)):
            continue
        j["company"] = called(employer(j["company"]), j["url"], known)
        if j["ats"] in NO_LIST and (no := twins.by_number(j["url"])):
            if no in on_board:
                why["已经有了"] += 1
                continue
            on_board.add(no)
        if key := one_job(j["url"]):
            if key in had:
                why["已经有了"] += 1
                continue
            had.add(key)
        if posting(j["url"]):
            j["company"] = names.get(urlsplit(j["url"]).hostname) or j["company"]
            if j["ats"] == "oracle" and "oraclecloud" not in j["company"]:
                names.setdefault(urlsplit(j["url"]).hostname, j["company"])  # 同一个网站后面写 Chase、Alumni、JPMC 的，都算这一家
        page = pages.setdefault(page_of(j), {"company": j["company"], "focus": False})
        unclear = j["from"].startswith("Workday")  # 列表上只写“3 Locations”，读了正文、看了网址才知道是不是美国
        no = wants.why_not(j["company"], {**j, "location": american(j["location"]) if j.get("us") or unclear else j["location"]})
        page["focus"] |= no != "不合要求"
        if no:
            why[no] += 1
            continue
        try:
            full = None if j["ats"] in stopped else reader(j, get)
        except Stopped as e:
            print(f"  {e}，这一轮不再问它")
            stopped.add(j["ats"])
            full = None
        except LookupError:
            why["没能核对，下次再看"] += 1
            continue
        if j["ats"] in stopped:
            why["没能核对，下次再看"] += 1
            continue
        if not full:
            why["已经关了"] += 1
        elif unclear and not full["us"]:
            why["不在美国"] += 1
        elif no := wants.why_not(full["company"], {**full, "location": american(full["location"]) if full.get("us") else full["location"]}) or body_no(full["jd"], full["title"], str(full["location"])):
            why[no if no in ("不合要求", "已经有了", "这家投满了") else "正文不合"] += 1
        else:
            if posting(j["url"]) and re.fullmatch(r"[\w-]+(\.[\w-]+)+", full["company"]):  # 公司名那里只写了网址
                full["company"] = names[urlsplit(j["url"]).hostname] = employer(site_name(j["url"])) or full["company"]
            wants.take(full["company"], full)
            why["新岗位"] += 1
            new.append({k: full[k] for k in ("company", "title", "url", "location", "from", "jd")})
    return new, pages, why


# ------------------------------------------------------------------ 写

def grow(pages: dict, source: str) -> int:
    """新的招聘页加进名单，已有的只补 focus。返回加了几个。"""
    with boards.writing(boards.MORE):
        return _grow(pages, source)


def _grow(pages: dict, source: str) -> int:
    old = find_jobs.read_json(boards.MORE, [])
    have = {(m["ats"], m["board"].lower()): m for m in old}
    n = 0
    for (ats, name), p in pages.items():
        if ats in ON_SITE or ats in NO_LIST:
            continue
        if m := have.get((ats, name.lower())):
            m["focus"] = m.get("focus", False) or p["focus"]
        else:
            have[ats, name.lower()] = {"ats": ats, "board": name, "company": p["company"], "focus": p["focus"], "from": source}
            n += 1
    part = boards.MORE.with_suffix(".tmp")
    part.write_text(json.dumps(sorted(have.values(), key=lambda m: (m["ats"], m["board"].lower())), ensure_ascii=False, indent=0), encoding="utf-8")
    part.replace(boards.MORE)
    return n


def add(new: list[dict]) -> int:
    """加进 网上找到的.json（已有的不重复）。读到的正文放进缓存，find_jobs.py 当天就不用再去问网站，Workday 的也不会因为没有正文卡住。"""
    have = {rules.job_id(w["url"]) for w in find_jobs.read_json(find_jobs.WEB_JOBS, [])}
    for j in new:
        if j.get("jd"):
            find_jobs.save(rules.job_id(j["url"]), j["jd"], True, j["location"])
    if fresh := [j for j in new if rules.job_id(j["url"]) not in have]:
        boards.save_found([{k: v for k, v in j.items() if k != "jd"} for j in fresh])
    return len(fresh)


def to_board(b: board.Board, new: list[dict]) -> int:
    """只把这几个放进总表，别的候选不带进来。之后运行 tag.py 过硬性条件、配简历。"""
    cfg, ids = yaml.safe_load(find_jobs.CONFIG.read_text(encoding="utf-8")), {rules.job_id(j["url"]) for j in new}
    names = {rules.same_job_key(j["company"], j["title"]) for j in new}  # 网上找到的.json 里已经有另一个链接、还没进总表的，拿那一个：只认编号就两个都进不去
    cands = {k: [j for j in v if j["id"] in ids or j.get("source") == "网上搜索" and rules.same_job_key(j["company"], j["title"]) in names] for k, v in find_jobs.pick(find_jobs.load_jobs(), cfg, {r["id"] for r in b.rows()}).items()}
    jobs, _ = find_jobs.fill(cands, len(ids) or 1, len(ids), cfg.get("只要美国", True), b.rows())
    find_jobs.add_sites(jobs)
    n = sum(b.add(j) for j in jobs) + other_door(b, new, cfg)
    b.export()
    return n


def other_door(b: board.Board, new: list[dict], cfg: dict) -> int:
    """总表里只有投不了的那个网站的，把投得了的这个链接也放进去：上面那一步看公司名和岗位名、正文一样，会当成重复的。原来那条不动，投成了就由“投过同一个”拦住。"""
    rows, label, n = [dict(r) for r in b.rows()], find_jobs.labeller(cfg), 0
    same = lambda r: rules.same_job_key(r["company"], r["title"])  # noqa: E731
    only = {same(r) for r in rows if boards.shut(r)} - {same(r) for r in rows if not boards.shut(r)}
    for j in new:
        jid, ats = rules.job_id(j["url"]), rules.detect_ats(j["url"])
        if same(j) in only and ats in manager.CAN_REHEARSE and j.get("jd") and b.get(jid) is None:
            only.discard(same(j))
            n += b.add({**j, "id": jid, "ats": ats, "category": label(j["title"]), "source": "网上搜索", "stage": "web"})
    return n


# ------------------------------------------------------------------ 整轮

def workday_turn(plan: dict, n: int = SITES) -> list[dict]:
    """这次问哪几家 Workday：最久没问过的先来，挂过方向对的实习的排在前面。"""
    asked = find_jobs.read_json(STATE, {})
    sites = [m for m in find_jobs.read_json(boards.MORE, []) if m["ats"] == "workday" and let_in(f"https://{m['board']}/job/x", plan)]
    return sorted(sites, key=lambda m: (asked.get(m["board"], 0) // 86400, not m.get("focus"), asked.get(m["board"], 0)))[:n]


def look(days: int | None, sites: list[dict], get=ask, known: dict | None = None):
    """两个来源的全部实习。哪个网站拒绝了，就跳过它，别的照样看。known：shapes() 给的。"""
    for source in (around(get), *(search(system, days, get, known) for system in SYSTEMS + BY_NUMBER)):
        try:
            yield from source
        except Stopped as e:
            print(f"  {e}，这一轮不再问它")
            break
    asked = find_jobs.read_json(STATE, {})
    for m in sites:
        try:
            got = openings(m["board"], m["company"], get)
        except Stopped as e:
            print(f"  {e}，这一轮不再问 Workday")
            break
        asked[m["board"]] = time.time()
        yield from got or []
    if sites:
        STATE.write_text(json.dumps(asked), encoding="utf-8")


def check(names: list[tuple[str, str]], get=None) -> dict:
    """这些代号里，现在挂着美国实习的招聘页。"""
    got, held = boards.ask_all(names, get or boards.ask)
    out = {}
    for where, jobs in zip(names, got):
        if us := [j for j in jobs or [] if sponsor.intern(j["title"]) and sponsor.in_us(str(j["location"]), j["title"])]:
            out[where] = {"company": us[0].get("company") or where[1], "focus": False}
    if held:
        print("  " + "；".join(f"{site} 说太快了（{e.said or '没写等多久'}），停在这里" for site, e in held.items()))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true", help="只看最近两天新出的，不问 Workday 官网")
    ap.add_argument("--sites", type=int, default=SITES, help="这次问几家 Workday 的岗位列表，0 就不问")
    ap.add_argument("--out", type=Path, help="新岗位只写到这个文件，别的都不动")
    ap.add_argument("--add", type=Path, help="把这个文件里的岗位加进 网上找到的.json 和总表")
    ap.add_argument("--check", type=Path, help="一行一个“greenhouse 代号”或“ashby 代号”")
    a = ap.parse_args()
    if a.add:
        new = json.loads(a.add.read_text(encoding="utf-8"))
        n = add(new)
        with closing(board.Board()) as b:
            print(f"网上找到的.json 多了 {n} 个，总表多了 {to_board(b, new)} 个。接着运行 tag.py 过硬性条件、配简历")
        return
    if a.check:
        names = [tuple(ln.split(None, 1)) for ln in a.check.read_text(encoding="utf-8").splitlines() if ln.strip()]
        boards.AT_ONCE = 1  # 几千个一口气问，慢一点
        pages = check([w for w in names if w[0] in boards.API])
        print(f"问了 {len(names)} 个代号，在招美国实习的 {len(pages)} 个，名单里新加 {grow(pages, '代号清单')} 个")
        return
    plan = manager.load_plan()
    with closing(board.Board()) as b:
        wants = boards.Wants(b)
        new, pages, why = sift(chain(held_back(wants, plan), look(2 if a.fresh else None, [] if a.fresh else workday_turn(plan, a.sites), known=shapes(u for u, _ in wants.pages) | read_shapes())), wants, plan)
    if a.out:
        a.out.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
        grown = "没动"
    else:
        add(new)
        grown = f"加了 {grow(pages, 'more_boards.py ' + datetime.now().strftime('%Y-%m-%d'))} 个"
    print(f"看到 {len(pages)} 个挂着美国实习的招聘页，名单{grown}；" + "，".join(f"{k} {n}" for k, n in why.most_common()))
    print("新岗位的来源：" + ("，".join(f"{k} {n}" for k, n in Counter(j["from"] for j in new).most_common()) or "没有"))
    for j in new:
        print(f"  {j['company']} — {j['title']}（{j['location']}）{'' if j['jd'] else '，没读到正文'}")


if __name__ == "__main__":
    sys.exit(main())
