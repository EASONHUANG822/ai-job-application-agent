"""大总管：听本人的安排，叫下面四个 agent 干活，再汇报。和本人说话的是 Claude（.claude/skills/manager），这里是它用的命令。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/manager.py brief                    # 现在什么情况、有什么要本人处理
    EasonPilot/.venv/bin/python 找岗位/manager.py refill                   # 岗位不够就去找，再配简历、写建议
    EasonPilot/.venv/bin/python 找岗位/manager.py plan                     # 按 总管计划.yaml 挑出今天要投的，只列出来
    EasonPilot/.venv/bin/python 找岗位/manager.py plan --n 5 --category 量化 --term 夏季实习   # 今天临时改要求
    EasonPilot/.venv/bin/python 找岗位/manager.py rehearse --n 20          # 提前批量试填（不提交），看哪些能一路填到底
    EasonPilot/.venv/bin/python 找岗位/manager.py questions                # 试填时答不了的必填题，汇总起来一次问本人
    EasonPilot/.venv/bin/python 找岗位/manager.py auto                     # 全自动：条件都满足才投，见 auto_block()
    EasonPilot/.venv/bin/python 找岗位/manager.py auto --only-ats greenhouse   # 只排、只投这些招聘系统的；两个对话各开一个，可以同时投
    EasonPilot/.venv/bin/python 找岗位/manager.py run                      # 一直投（几个投递一起），直到没有了、或者该停下查原因
    EasonPilot/.venv/bin/python 找岗位/manager.py run --chrome ashby       # 同上，Ashby 用普通 Chrome 窗口投（没人看着，弹了人机验证就跳过，不响铃）
    EasonPilot/.venv/bin/python 找岗位/manager.py queue <ID> <ID> ...      # 本人点名要投的，放进 待投；试填通过的由 auto 放
    EasonPilot/.venv/bin/python 找岗位/manager.py drop <ID> ...            # 本人说不投的
    EasonPilot/.venv/bin/python 找岗位/mail_report.py                      # ⑤ 每日汇报，每天 9:00 自动跑；--done <编号> 记下邮件里做完的事
    EasonPilot/.venv/bin/python 找岗位/mentor.py review                    # ⑥ 导师：分析投递和试填卡住的问题，见 mentor.py

    ① 找岗位 find_jobs.py → ② 配简历、写建议 tag.py → ③ 投递 apply_jobs.py（④ 总核对 final_check.py 在点提交之前把关）

这里不提交任何东西。提交是 apply_jobs.py --submit，只投 待投 里的。
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import logging
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import requests
import yaml

import board
import gate
import sponsor
import twins
from find_jobs import name_key
from jobagent.llm import no_credit

HERE = Path(__file__).resolve().parent
PLAN = HERE / "总管计划.yaml"
WHO = "大总管（本人同意的名单）"
TESTED = {"greenhouse", "ashby", "oracle", "successfactors", "paylocity", "breezy", "paycor", "avature", "cornerstone", "pinpoint", "teamtailor", "applicantpro", "clearcompany", "dayforce", "taleo", "crelate", "phenom"}  # 真的投成功过的招聘系统
ONE_BY_ONE = {"oracle", "successfactors"}  # 每家公司各开各的门：有的让程序进，有的一打开就拒绝（403）
CAN_REHEARSE = TESTED | {"workday"}  # 可以提前试填的；Workday 要先注册账号，只有计划里“投要注册账号的网站”是 true 才会挑到
AUTO = "大总管（试填通过就投）"
REHEARSE = 20  # 一次试填多少个
REST = 4  # 连着没投成的，歇这么多分钟自动接着投
SAME = "是同一个岗位"  # 因为重复才不投的，理由里都有这几个字
BRAKE = 3  # 最近连续这么多份没投成或没确认，就停下来查原因，不接着投


def load_plan() -> dict:
    plan = yaml.safe_load(PLAN.read_text(encoding="utf-8"))
    return {**plan, "每天投几个": only_today(plan["每天投几个"], plan)}


def only_today(limit: int, plan: dict | None = None) -> int:
    """本人只给今天定的上限（总管计划.yaml 的“只管今天”）。日期过了自动不算，不用记得改回来。--max 也不能超过它。"""
    one = (plan or yaml.safe_load(PLAN.read_text(encoding="utf-8"))).get("只管今天") or {}
    return min(limit, one["最多投"]) if str(one.get("日期")) == date.today().isoformat() else limit


def pick(b: board.Board, plan: dict, n: int, today: str | None = None, trial: str = "") -> list[dict]:
    """今天投哪几个：只从 新找到 里硬性条件符合、能自动投的里挑。试填时卡住的不挑（补上答案、试填通过后才会再挑）。
    标“先确认”的也挑，只要硬性条件符合：没确认的多半是没写哪个季节、专业沾边，不算不符合。
    先后：快截止的 → 试填通过的 → 对他更好的（value）→ 投成功过的招聘系统 → 最新的。先后不决定投不投，库存够一天投完。页面真关了，投递程序记成“没投成：岗位已关闭”，不会再挑；没关的照样收
。
    trial："go" 现在就能投的：试填通过的，和投成功过的招聘系统里还没填过的；
    "ok" 只要试填通过的，"none" 只要还没试填过、而且招聘系统在 CAN_REHEARSE 里的（别的网站点“下一步”就可能留下草稿或账号）。
    先看过题、知道会停在哪道题上的（ask_ahead.py），等本人答了再填。"""
    import ask_ahead
    held = ask_ahead.waiting()
    today = today or date.today().isoformat()
    soon = (date.fromisoformat(today) + timedelta(days=7)).isoformat()
    blocked = {name_key(str(c)) for c in plan["不投的公司"]}
    how_ok = {"auto", "account"} if plan["投要注册账号的网站"] else {"auto"}
    resting = paused(plan)
    most, sent, (shut, known) = most_per_company(plan), applied(b), doors(b)
    waits = stuck(b)
    rows = [r for r in map(dict, b.rows(board.NEW)) if (rehearsed(r) or not employer(r) & waits) and not (r["ats"] in ONE_BY_ONE and host(r) in shut) and (r["id"] not in held or rehearsed(r)) and already(sent, r) < most and worth(r, plan) and let_in(r, plan) and board.how_to_apply(r["ats"], r["url"]) in how_ok and r["ats"] not in resting
            and "试填没完成" not in r["trial"] and (trial != "ok" or rehearsed(r)) and (trial != "go" or rehearsed(r) or (not r["trial"] and r["ats"] in CAN_REHEARSE)) and (trial != "none" or (not r["trial"] and r["ats"] in CAN_REHEARSE))
            and name_key(r["company"]) not in blocked
            and (not plan["分类"] or r["category"] in plan["分类"]) and (not plan["实习时间"] or r["term"] in plan["实习时间"])]
    rows.sort(key=lambda r: r["found_at"], reverse=True)
    rows.sort(key=lambda r: ("9999" if not r["deadline"] or r["deadline"] > soon else r["deadline"] if r["deadline"] >= today else "过期", not rehearsed(r), slow(r, known), -value(r), r["ats"] not in TESTED))
    same = same_jobs(b)
    out, per, had = [], Counter(name_key(r["company"]) for r in b.rows(board.QUEUED, board.APPLYING)), taken(b, same) | turned_down(b, same)
    for r in rows:
        if len(out) < n and same(r) not in had and per[name_key(r["company"])] < plan["同一家公司一次最多"] and already(sent, r) < most:
            per[name_key(r["company"])] += 1
            sent.add(r, already(sent, r))
            had.add(same(r))
            out.append(r)
    return out


def host(r: dict) -> str:
    return urlsplit(r["url"]).hostname or ""


_INSIDE = re.compile("有必填题答不了|浏览器操作出错|找不到「下一步」|约束力的条款|已经申请过这个岗位：招聘网站显示|试填完成")


def doors(b: board.Board) -> tuple[set[str], set[str]]:
    """（拒绝过程序、或要选图片验证的网址，进去过的网址）。只对 ONE_BY_ONE 里的系统有用：拒绝过的公司不再去第二次，不绕过，留给本人自己投；
    进去过的先投，没去过的排后面（Oracle 上一家拒绝，整个系统就先停一小时）。"""
    rows = [(dict(r), f"{r['trial']} {r['reason']}") for r in b.rows() if r["ats"] in ONE_BY_ONE]
    shut = {host(r) for r, why in rows if re.search("网站拒绝|选图片", why)}
    # 两样都有的算拒绝过：密歇根蓝十字在门口按 Apply 就超时，也写着“浏览器操作出错”，找岗位只看第二个集合，会一直去拿投不了的
    return shut, {host(r) for r, why in rows if r["status"] == board.DONE or _INSIDE.search(why)} - shut


def slow(r: dict, known: set[str]) -> bool:
    """Oracle 上没去过的公司：多半一打开就拒绝，拒绝一家整个系统就歇一小时，一晚上也试不了几家。照样排着试，只是不能当成手头有货。"""
    return r["ats"] == "oracle" and host(r) not in known


_WHOLE_FIRM = re.compile(r"有约束力的条款|条款里写着|“我是真人”的勾选框|Last 4 digits SSN|bondable|Reference #1|来源题只剩|ALL documents of my own free will")  # 这家每个岗位的申请表上都有的坎
_A_QUESTION = re.compile(r"有必填题答不了|等本人答|列表里没有你指定的选项")


# 碰巧的（弹了验证、断网、他不在电脑前），只关这一个岗位的（关了、条件不符），和他自己点一下、做一下就行的（真人勾选框、在线测评）：别的岗位照投
_BY_CHANCE = re.compile(r"岗位已关闭|不再接受|多半已经关|网站在维护|网断了|限流|额度|hit your|人机验证|真人|在线测评|分钟内没有|先不弹|否决过没有打开|条件不符|硬性|休息到|等本人答|程序出错")
_AGAIN_AFTER = 3  # 天。程序修好了没人来放，过这么久自己再拿一份去试


def _tried_at(trial: str) -> str:
    """“试填没完成：…”是哪一年哪一刻；没写时间的是空的。"""
    if not re.match(r"\d\d-\d\d \d\d:\d\d", trial or ""):
        return ""
    day = f"{date.today().year}-{trial[:11].replace(' ', 'T')}"
    return day if day[:10] <= date.today().isoformat() else f"{date.today().year - 1}{day[4:]}"


_ITS_OWN_WORDS = re.compile(r"硬性条件不符合：.*?（页面原句：“(.+?)”）")  # final_check.py 写的


def says_no(b: board.Board) -> dict[str, dict]:
    """整家都不收他的：两份都被总核对以“硬性条件不符合”拦下，引的是同一句公司原话，而这句在存的正文里没有，只印在官网页面上（MITRE 一晚上连着
    三份、Vertiv 八份，都是“不收持 F-1、OPT、CPT 的”）。别的岗位的正文里也看不出来，只能整家先不投。正文里就有的那句是那个岗位自己的条件，不算：
    汉高两份引的是同一句“2027 或 2028 年毕业的本科生”，它别的岗位投成了五份。后来又投成过一份的也不算。
    返回：哪一家（employer 的记号）→ 原话 quote、被它拦下的 jobs（编号）、公司名 company。"""
    plain = lambda s: " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))  # noqa: E731  一句话两次抄下来，标点和空格会不一样
    heard, sent, out = {}, {}, {}
    for r in map(dict, b.rows(board.NEW, board.MANUAL, board.DROPPED, board.DONE)):  # 改成“不投”的也算：那两份就是这样定的
        if r["status"] == board.DONE:
            for key in employer(r):
                sent[key] = max(sent.get(key, ""), r.get("status_at") or "")
            continue
        why, at = (r["reason"], r.get("status_at") or "") if r["status"] == board.MANUAL else (r["trial"], _tried_at(r["trial"]))
        for quote in _ITS_OWN_WORDS.findall(why or ""):
            if (words := plain(quote)) and words not in plain(r["jd"]):
                for key in employer(r):
                    heard.setdefault(key, []).append((words, quote, at, r))
    for key, said in heard.items():
        for words, quote, _, r in said:
            # 前面多半句“Due to the nature of our work, …”的也是同一句
            same = [x for x in said if x[0] == words or min(len(x[0]), len(words)) >= 40 and (x[0] in words or words in x[0])]
            if len({x[3]["id"] for x in same}) > 1 and sent.get(key, "") <= max(x[2] for x in same):
                out[key] = {"quote": quote, "company": r["company"], "jobs": sorted({x[3]["id"] for x in same})}
                break
    return out


def _stops(b: board.Board) -> dict[str, list[tuple[str, str]]]:
    """每家最近停在哪里：（时间，报错），先后排好。报错去掉各个岗位不一样的地方（数字、岗位名）；投成了的、试填到底的，报错是空的。"""
    out: dict[str, list[tuple[str, str]]] = {}
    for r in map(dict, b.rows(board.NEW, board.MANUAL, board.DONE)):
        at, why = r.get("status_at") or "", ""
        if r["status"] != board.DONE and not (why := (r["trial"] if r["status"] == board.NEW else r["reason"]) or ""):
            continue
        if r["status"] == board.NEW:
            at, why = _tried_at(why), why.partition("试填没完成：")[2]
        if not _BY_CHANCE.search(why):
            why = re.sub(r"\d+", "#", " ".join(why.replace(r.get("title") or "\n", "").split()))[:120]
            for key in employer(r):
                out.setdefault(key, []).append((at, why))
    return {key: sorted(x) for key, x in out.items()}


def stuck(b: board.Board) -> set[str]:
    """这家公司的申请表有个坎要等本人：同一家别的岗位先不去撞，免得白花几分钟和额度。
    条款、真人勾选框、社保号撞一次就算；答不了的题要两个岗位都停在题上才算。答案补上、trial 清掉以后自动放开。
    别的报错：最近两份停在同一页、报错一模一样，也算；中间投成过一份就不算，过了 _AGAIN_AFTER 天自己再试。
    公司自己写明不收他这种身份的（says_no）：也算，清掉那几份的 trial 才放开。"""
    n = Counter()
    for r in map(dict, b.rows(board.NEW, board.MANUAL)):
        why = (r["trial"] if r["status"] == board.NEW else r["reason"]) or ""  # trial 清掉了就是答案补好了，等着重投
        n.update(dict.fromkeys(employer(r), 2 if _WHOLE_FIRM.search(why) else int(bool(_A_QUESTION.search(why)))))
    since = f"{date.today() - timedelta(days=_AGAIN_AFTER)}"
    twice = {key for key, x in _stops(b).items() if len(x) > 1 and x[-1][1] and x[-1][1] == x[-2][1] and x[-2][0] >= since}
    return {key for key, times in n.items() if times > 1} | twice | set(says_no(b))


def after_maintenance(b: board.Board, now: datetime | None = None, hours: int = 6) -> int:
    """网站当时在维护、没填成的：过几个小时放回去再投。临时宕机的也一样，3 小时后就再试。同一个岗位一天最多放回两次，和断网的一样。"""
    now, n = now or datetime.now(), 0
    for r in b.rows(board.NEW):
        if "试填没完成：网站在维护" not in (r["trial"] or ""):
            continue
        at = datetime.strptime(f"{now.year}-{r['trial'][:11]}", "%Y-%m-%d %H:%M")
        if at > now:  # 去年 12 月的
            at = at.replace(year=now.year - 1)
        downs = b.conn.execute("SELECT COUNT(*) FROM log WHERE job_id = ? AND instr(reason, ?) > 0 AND at >= ?", (r["id"], "网站在维护", f"{now - timedelta(days=1):%Y-%m-%dT%H:%M:%S}")).fetchone()[0]
        if downs <= 2 and now - at >= timedelta(hours=3 if r["ats"] == "workday" or "临时宕机" in r["trial"] else hours):  # Workday 是 1 点到 4 点，这段时间它自己先停着（adapters.workday_down）
            b.conn.execute("UPDATE jobs SET trial = '' WHERE id = ?", (r["id"],))
            b.conn.commit()
            n += 1
    return n


def let_in(r: dict, plan: dict) -> bool:
    """Workday 分机房，网址里写着（acme.wd5.myworkdayjobs.com）。Wd12 和 myworkdaysite 29 次都进得去，wd1、wd3、wd5、wd503 的 9 次
    一打开就要“确认你是真人”。总管计划.yaml 写了哪些进得去，就只自动投那些；别的等本人在窗口里点一下（apply_jobs.py --headed），不绕过。"""
    doors = plan.get("Workday进得去的机房")
    host = urlsplit(r["url"]).hostname or ""
    return r["ats"] != "workday" or not doors or any(d in host.split(".") for d in doors)


def paused(plan: dict, now: datetime | None = None) -> set[str]:
    """现在先不碰的招聘系统（总管计划.yaml 的“先停的系统”）：网站弹了安全检查，过了写的时间再试。"""
    now = now or datetime.now()
    return {ats for ats, until in (plan.get("先停的系统") or {}).items() if datetime.fromisoformat(str(until)) > now}


def same_jobs(b: board.Board) -> Callable[[dict], str]:
    """查一个岗位的代号，代号一样的是同一个岗位（twins.py）。不投的、关了的不参加比较，除了核对否决过的、和因为重复才不投的。"""
    vetoed = b.all_vetoed()
    return twins.groups([dict(r) for r in b.rows() if r["status"] not in (board.DROPPED, board.CLOSED) or r["id"] in vetoed or SAME in (r["reason"] or "")])


def taken(b: board.Board, same: Callable[[dict], str]) -> set[str]:
    """已经投了、没确认、本人自己投了、正排着的岗位的代号。"""
    return {same(r) for r in b.rows(board.DONE, board.UNSURE, board.BY_HAND, board.QUEUED, board.APPLYING)}


def turned_down(b: board.Board, same: Callable[[dict], str]) -> set[str]:
    """核对否决过、还没改好的岗位的代号：换个链接也不投。"""
    return {same({"id": jid}) for jid in b.all_vetoed()}


def sent_twin(b: board.Board, jid: str) -> dict | None:
    """同一个岗位的另一条：已经投了、没确认、本人自己投了，或者正在投。因为重复拦过一次、本人看了还要投的，不再拦。"""
    log = b.conn.execute("SELECT who, reason FROM log WHERE job_id = ? AND (new = ? OR new = ? AND old != ?) ORDER BY n DESC", (jid, board.DROPPED, board.QUEUED, board.APPLYING)).fetchall()  # 投递自己放回待投的（系统在歇、中断了、等另一条）不算
    if log and log[0]["who"].startswith("本人") and any(SAME in (r["reason"] or "") for r in log):
        return None
    same = same_jobs(b)
    return next((dict(r) for r in b.rows(board.DONE, board.UNSURE, board.BY_HAND, board.APPLYING) if r["id"] != jid and same(r) == same({"id": jid})), None)


def value(r: dict) -> int:
    """对他有多好，按 10 分一档，只用来排先后：和经历的匹配分，加上这家给不给外国人担保（JD 写明给的、近年真给过的先投）。没打过分的算中间。"""
    return ((60 if r["fit"] is None else int(r["fit"])) + {"A": 20, "B": 10, "D": 0, "E": -10}.get((r["sponsor"] or "")[:1], 0)) // 10


def most_per_company(plan: dict) -> int:
    """一家公司一共最多投几个岗位。"""
    return plan.get("同一家公司一共最多") or (999 if plan.get("投以前投过的公司") else 1)


class Sent(Counter):
    """每家公司已经投了几个。一家可以有几个叫法（公司名、招聘页），合在一起只记一个数；这一轮刚挑的也用 add 记进来，不然换个叫法又能多挑。"""

    def __init__(self) -> None:
        super().__init__()
        self.firm: dict[str, str] = {}

    def keys_of(self, r: dict) -> set[str]:
        out = set()
        for key in employer(r):
            while self.firm.get(key, key) != key:
                key = self.firm[key]
            out.add(key)
        return out

    def of(self, r: dict) -> int:
        return sum(self[key] for key in self.keys_of(r))

    def add(self, r: dict, had: int | None = None) -> None:
        keys, had = self.keys_of(r), self.of(r) if had is None else had
        one = min(keys)
        for key in keys:
            self.firm[key], self[key] = one, 0
        self[one] = had + 1


def applied(b: board.Board) -> Sent:
    """每家公司已经投了几个：投出去的、没确认的、本人自己投的，和正排着的。
    名字不同、招聘页相同的算同一家，合在一起数：美光写成 Micron 和 Micron Technology，投了 8 个。"""
    sent = Sent()
    for r in b.rows(board.DONE, board.UNSURE, board.BY_HAND, board.QUEUED, board.APPLYING):
        sent.add(r)
    return sent


_OWN_CORNER = re.compile(r"^([\w-]+)\.(?:eightfold\.ai|avature\.net|csod\.com|breezy\.hr|pinpointhq\.com|teamtailor\.com|bamboohr\.com|applytojob\.com|applicantpro\.com|taleo\.net)$")  # 每家一个自己的子网址；Textron 在 Taleo 上有三个写法，差点数成三家


def employer(r: dict) -> set[str]:
    """这是哪一家：公司名，和它的招聘页。名字写得不一样、招聘页是同一个的，也是同一家。"""
    page = re.search(r"(?:greenhouse\.io/(?:embed/job_app\?(?:.*&)?for=)?|ashbyhq\.com/)([\w.%-]+)", r["url"])
    url = urlsplit(r["url"])
    host = (url.hostname or "").lower()  # careers.acuitybrands.com：写成几家公司的是同一家
    own = "ats" in r.keys() and r["ats"] in ("successfactors", "icims", "avature") and not re.search(r"(successfactors|sapsf|icims|avature)\.", host)
    corner = re.match(r"([\w-]+)\.wd\d+\.myworkdayjobs\.com$", host) or (re.search(r"/recruiting/([\w-]+)/", url.path) if host.endswith("myworkdaysite.com") else None)
    corner = f"workday {corner[1].lower()}" if corner else host if _OWN_CORNER.match(host) else ""
    if host == "jobs.dayforcehcm.com" and (org := re.match(r"/(?:[a-z]{2}-[a-z]{2}/)?([\w-]+)/", url.path, re.I)):
        corner = f"dayforce {org[1].lower()}"  # 几家公司 Group
    if "gh_jid=" in url.query and not host.endswith("greenhouse.io"):  # msgentertainment.com/job/…?gh_jid=…：几家公司 Holdings, LLC
        site, name = "".join(re.findall(r"[a-z0-9]", host.split(".")[-2] if "." in host else "")), "".join(re.findall(r"[a-z0-9]", r["company"].lower()))
        own = own or bool(site and name) and (name.startswith(site) or site.startswith(name))  # 好几家合用的网站（app.careerpuck.com）不算
    return {name_key(r["company"])} | ({"招聘页 " + page[1].lower()} if page and page[1] not in ("embed", "jobs") else set()) | ({"网站 " + host.removeprefix("www.")} if own and host else set()) \
        | ({"招聘页 " + corner} if corner else set())


def already(sent: Sent, r: dict) -> int:
    return max(sent.of(r), int(bool(r["applied_before"])))  # applied_before：本人名单里投过的公司，总表里不一定有那个岗位


def sent_there(b: board.Board, r: dict) -> list[tuple[datetime | None, str]]:
    """这一家（employer：名字不同、招聘页相同的也算）以前投过什么，给填表程序答“以前投过我们公司没有”用：（哪天，岗位名）。
    只答已经发生的事：正在填的那份不算；同一家同时只领一份（apply_jobs.next_job），所以不会有两份一起填、后交的那份答错。
    岗位名空着的 = 只能说投过，不往表上写细节：没确认的、本人自己投的又没写哪天的。哪天也不知道的写 None。"""
    out, here = [], employer(r)
    for x in b.rows(board.DONE, board.UNSURE, board.BY_HAND):
        if x["id"] == r["id"] or not here & employer(x):
            continue
        at = x["status_at"] or ""
        if x["status"] == board.DONE:  # 点提交的那次，不是后来改状态的时间
            at = b.conn.execute("SELECT MIN(at) FROM log WHERE job_id = ? AND new IN (?, ?)", (x["id"], board.DONE, board.UNSURE)).fetchone()[0] or at
        told = x["status"] == board.DONE or x["status"] == board.BY_HAND and len(at) == 10  # 他投递表里写的那天（sheet.py）
        out.append((datetime.fromisoformat(at) if at else None, x["title"] if told else ""))
    return out or ([(None, "")] if r["applied_before"] else [])


def worth(r: dict, plan: dict) -> bool:
    """硬性条件过了、没标“不建议投”的；拿不准的，只有本人看过、列在计划里的才算（他按类答的由 gate.py 直接改成符合或不投）。"""
    if r["id"] in {str(j) for j in plan.get("拿不准也投的岗位") or []}:
        return gate.verdict(r) in (gate.PASS, gate.ASK)
    return r["advice"] in ("建议投", "先确认") and gate.verdict(r) == gate.PASS


def open_systems(plan: dict | None = None) -> set[str]:
    """现在真能自动投的招聘系统：打通了的，去掉正被安全检查挡着的。找岗位、核对 JD 都先顾这些。"""
    return CAN_REHEARSE - set((plan or load_plan()).get("库存不算的系统") or [])


def stock(b: board.Board, plan: dict | None = None) -> int:
    """真能自动投的还有几个：待投的，加上新找到里值得投、试填没卡住、公司还没投满的。刚找来、还没写标签的先算上。
    以前把投过的公司、试填没过的都算进去，写着 227，其实只有几十，所以一直不去找新的。
    还没打通的招聘系统也不算：写着 139，能直接投的其实只有 24（同一天）。
    写着 240，马上能投的 23，公开榜单那一步因此一直跳过，两百多个能拿的没拿。多出来的是三种，都不算了：
    填到底、只差他点“我是真人”的；整家在等他答题的（stuck）；Oracle 上没去过的公司（slow）。"""
    plan = plan or load_plan()
    same = same_jobs(b)
    most, sent, had, n, blocked, (shut, known), waits = most_per_company(plan), applied(b), taken(b, same), 0, set(plan.get("库存不算的系统") or []), doors(b), stuck(b)
    for r in map(dict, b.rows(board.NEW)):
        if r["ats"] not in blocked and not (r["ats"] in ONE_BY_ONE and host(r) in shut) and not slow(r, known) and (rehearsed(r) or not employer(r) & waits) and board.how_to_apply(r["ats"], r["url"]) != "manual" and r["ats"] in CAN_REHEARSE and "试填没完成" not in r["trial"] and (not r["advice"] or worth(r, plan)) and already(sent, r) < most and same(r) not in had:
            sent.add(r, already(sent, r))
            had.add(same(r))
            n += 1
    return n + sum(r["ats"] not in blocked and not slow(r, known) and board.how_to_apply(r["ats"], r["url"]) != "manual" for r in map(dict, b.rows(board.QUEUED)))


def ready(b: board.Board, plan: dict | None = None) -> int:
    """马上能投的有几个：自动投会挑的，加上排着的 Workday。"""
    import together
    plan = plan or load_plan()
    # 试填到底、只差他点“我是真人”的不算：数出 117 个，六十来个是这种，自动投一个也投不了
    ids = {r["id"] for r in pick(b, plan, 10_000, trial="go") if r["ats"] in CAN_REHEARSE} | {r["id"] for r in together.waiting(b, plan, "workday") if r["status"] == board.NEW and not r["trial"]}
    known = doors(b)[1]
    return len({jid for jid in ids | {r["id"] for r in b.rows(board.QUEUED)} if not slow(dict(b.get(jid)), known)})


def rehearsed(r: dict) -> bool:
    """试填一路填到了提交前，总核对也没挑出问题。"""
    return "试填完成" in r["trial"] and "有问题" not in r["final_check"][:20]


def questions(b: board.Board) -> list[tuple[str, list[str]]]:
    """还没投的岗位里，试填时答不了的必填题：（题目，哪些公司问了）。同一道题只列一次，问得多的在前。"""
    asked: dict[str, tuple[str, list[str]]] = {}
    for r in b.rows(board.NEW, board.QUEUED, board.MANUAL):
        for text in (r["trial"], r["reason"] if r["status"] == board.MANUAL else ""):
            if "有必填题答不了：" in text:
                for q in text.split("有必填题答不了：", 1)[1].split("（可在 config/answers.yaml")[0].split("；"):
                    who = asked.setdefault(" ".join(q.split("（选项：")[0].casefold().split()), (q.strip(), []))[1]  # 选项不一样的还是同一道题
                    if r["company"] not in who:
                        who.append(r["company"])
    return sorted(asked.values(), key=lambda x: -len(x[1]))


def choices(question: str) -> list[str]:
    """停下时那道题的下拉框里有哪些选项（填表程序记的）；没有就是空的。"""
    from jobagent import config
    try:
        return json.loads((config.DATA_DIR / "unknown_choices.json").read_text(encoding="utf-8")).get(" ".join(question.casefold().split()), [])
    except (OSError, ValueError):
        return []


def auto_block(b: board.Board, plan: dict) -> str:
    """现在能不能自动投；能就是空的。本人在计划里关掉了看名单才投；连着出错、或有没确认的，先停下查清楚。"""
    if plan["投之前给我看一眼名单"]:
        return "总管计划.yaml 里还是“投之前给我看一眼名单”，没有自动投"
    if no_credit():
        return "大模型现在用不了（余额或用量用完），填表和核对都做不了"
    if bad_streak(b) >= BRAKE:
        return f"最近连续 {BRAKE} 份没投成或没确认，先查原因，没有接着投"
    if len(todo := b.rows(board.UNSURE)) >= BRAKE:  # 一两份没确认的放一边、不重投，别的照投；攒到 3 份多半是网站或程序真出了问题
        return f"有 {len(todo)} 个没确认的，先查邮箱"
    return ""


def queue(b: board.Board, ids: list[str], who: str = WHO, cleared: bool = False) -> tuple[list[str], list[str]]:
    """放进 待投。返回（放进去的，没放进去的和原因）。cleared：质检放行了的，这类网站平时不自动投也放。"""
    done, not_done = [], []
    shut = doors(b)[0] if who == AUTO else set()  # 本人点名的照放
    for jid in dict.fromkeys(ids):
        r = b.get(jid)
        name = f"{r['company']} — {r['title']}（{jid}）" if r else jid
        if r is None or r["status"] != board.NEW:
            not_done.append(f"{name}：{'现在是 ' + r['status'] if r else '没有这个岗位'}")
        elif (v := gate.verdict(r)) in ("", gate.FAIL, gate.NOJD):  # 拿不准的，本人看过名单同意了可以投
            not_done.append(f"{name}：" + (f"条件不满足，{gate.why(r)}" if v == gate.FAIL else "没有 JD 正文或还没核对硬性条件，先补 JD 再运行 tag.py"))
        elif not who.startswith("本人") and (why := b.vetoed(jid)):
            not_done.append(f"{name}：核对否决过，改好了用 board.py release 写明改了什么再投。{why[:120]}")
        elif not cleared and board.how_to_apply(r["ats"], r["url"]) == "manual":
            not_done.append(f"{name}：这个网站只能自己投 {r['url']}")
        elif r["ats"] in ONE_BY_ONE and host(r) in shut:  # cleared 也拦：Westfield 就拒绝过，手动排进去，整个 Oracle 又白歇一小时
            not_done.append(f"{name}：这家的网站拒绝过程序，不去第二次，只能自己投 {r['url']}")
        elif b.user_move(jid, board.QUEUED, who=who):
            done.append(name)
    return done, not_done


def room(b: board.Board, plan: dict) -> int:
    """今天还能放几个进 待投：每天的上限，减去投了的、排着的、正在投的。"""
    c = b.counts()
    return max(0, plan["每天投几个"] - b.submitted_today() - c[board.QUEUED] - c[board.APPLYING])


def top_up(b: board.Board, plan: dict, skip: set[str] = frozenset(), only: tuple = ()) -> int:
    """现在能投的（pick 的 "go"：没填过的也算，填完、核对没问题就当场提交）放进 待投，返回放了几个。
    skip：先不挑的岗位 ID 或招聘系统。only：只要这些招聘系统的，空的 = 都要。"""
    rows = [r for r in pick(b, plan, 999, trial="go") if not skip & {r["id"], r["ats"]} and (not only or r["ats"] in only)][:room(b, plan)]
    return len(queue(b, [r["id"] for r in rows], who=AUTO)[0]) if rows else 0


def run(chrome: list[str], skip: set[str], every: float = 3) -> str:
    """一直投，返回为什么停下。能投的（pick 的 "go"）随时排上，两个投递一起投；今天的上限用完了还没填过的，同时试填着，互相不等。
    该停下查原因的（auto_block）就不再开新的；手上正在投的让它投完。两边都是单独的程序，这里被关掉也不影响它们把手上的做完。"""
    import apply_jobs
    say = lambda *a: print(f"{datetime.now():%H:%M:%S}", *a, flush=True)  # noqa: E731
    going: dict[str, subprocess.Popen] = {}
    tried: set[str] = set()  # 这次已经试填过的：没有结果的（招聘系统先停、已经在投）不反复试
    failed, braked = 0, False
    while True:
        for name, p in list(going.items()):
            if p.poll() is not None:
                del going[name]
                braked = braked or p.returncode == 3  # apply_jobs.BRAKED
                failed = failed + 1 if p.returncode else 0
        plan = load_plan()
        with closing(board.Board()) as b:
            why = auto_block(b, plan) or ("投递刹车了，原因看上面" if braked else "") or ("试填或投递的程序连着 3 次出错退出，看上面的原因" if failed >= 3 else "")
            if not why:
                if n := top_up(b, plan, skip):
                    say(f"排上 {n} 个，今天已经投成功 {len(b.done_today())} 个")
                for place in apply_jobs.PLACES["投递"][:lanes(plan)]:
                    if place in going or not can_go(b, plan) or busy(place):
                        continue
                    going[place] = subprocess.Popen([sys.executable, "-B", str(HERE / "apply_jobs.py"), "--submit", "--max", str(plan["每天投几个"]), *(["--chrome", *chrome] if chrome else [])])
                if "试填" not in going and not busy("试填"):
                    if ids := [r["id"] for r in pick(b, plan, 999, trial="none") if not skip & {r["id"], r["ats"]} and r["id"] not in tried][:4 * (plan.get("同时试填几个") or 2)]:
                        tried |= set(ids)
                        say(f"试填 {len(ids)} 个")
                        going["试填"] = subprocess.Popen([sys.executable, "-B", str(HERE / "manager.py"), "rehearse", "--ids", *ids])
            if not going and (why or not (can_go(b, plan) or any(map(busy, ("试填", *apply_jobs.PLACES["投递"]))))):
                say("停下：" + (why or "没有可试填、可投的了"), f"今天已经投成功 {len(b.done_today())} 个")
                return why
        time.sleep(every)


def lanes(plan: dict) -> int:
    """同时投几份（总管计划.yaml），连专门投 Workday 的那一路一起算。不写就是两份。"""
    import apply_jobs
    return max(1, min(len(apply_jobs.PLACES["投递"]) + len(apply_jobs.PLACES["Workday"]), plan.get("同时投几份") or 2))


def send(b: board.Board, plan: dict, only: tuple, more: list[str]) -> int:
    """把待投的投完：有几份就开几路（最多 lanes），一起投。Workday 最多开几路，看 网站限速 里它的“同时开几个”。返回第一个不正常的退出码。"""
    rows = [r["ats"] for r in b.rows(board.QUEUED) if not only or r["ats"] in only]
    workday = (plan.get("网站限速") or {}).get("myworkdayjobs.com") or {}
    ready = sum(a != "workday" for a in rows) + min(rows.count("workday"), workday.get("同时开几个") or 1)
    import apply_jobs
    most = min(lanes(plan), len(apply_jobs.PLACES["Workday" if only == ("workday",) else "投递"]))
    each = [subprocess.Popen([sys.executable, "-B", str(HERE / "apply_jobs.py"), "--submit", *more]) for _ in range(max(1, min(most, ready)))]
    return next((code for p in each if (code := p.wait())), 0)


def can_go(b: board.Board, plan: dict) -> bool:
    """待投里有现在就能投的：今天没到上限，不是在等本人核对简历，招聘系统也没有先停。"""
    import apply_jobs
    if b.submitted_today() >= plan["每天投几个"]:
        return False
    with closing(apply_jobs.DB(apply_jobs.config.DB_PATH)) as adb:
        return any(not apply_jobs.wait_for(adb, r) for r in b.rows(board.QUEUED))


def busy(name: str) -> bool:
    """投递或试填，别处已经开着一个了。"""
    import fcntl
    with (HERE / f"{name}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def clean_streak(b: board.Board) -> int:
    """最近连续多少份投递没有出错（看到确认页面）。没确认、没投成、需手动投都算断。"""
    n = 0
    for r in b.conn.execute("SELECT new FROM log WHERE who = '投递 agent' AND old = ? AND new != ? ORDER BY n DESC", (board.APPLYING, board.QUEUED)):
        if r["new"] != board.DONE:
            break
        n += 1
    return n


def closed_as_written(r: dict, at: str) -> bool:
    """写着的截止日期在 at 那天以前，打开一看页面也真关了：意料之中，不是程序出错。"""
    return bool(r.get("deadline")) and r["deadline"] < (at or "")[:10] and (r.get("reason") or "").startswith("岗位已关闭")


def bad_streak(b: board.Board) -> int:
    """最近连续多少份没投成或没确认。停在提交之前的（需手动投）不算：没有投错。只看最近 REST 分钟的：歇过了就自己接着投。
    过了截止日期、页面也关了的不算：它们都排在最后，连着三个就把几路投递一起停了。"""
    n, since = 0, f"{datetime.now() - timedelta(minutes=REST):%Y-%m-%dT%H:%M:%S}"
    for r in map(dict, b.conn.execute("SELECT log.new, log.reason, log.at, jobs.deadline FROM log LEFT JOIN jobs ON jobs.id = log.job_id WHERE log.who = '投递 agent' AND log.old = ? "
                                      "AND log.new IN (?, ?, ?) AND log.at >= ? ORDER BY log.n DESC", (board.APPLYING, board.DONE, board.FAILED, board.UNSURE, since))):
        if r["new"] == board.DONE:
            break
        if r["new"] == board.FAILED and closed_as_written(r, r["at"]):
            continue
        n += 1
    return n


def brief(b: board.Board, plan: dict) -> str:
    import panel
    c, new = b.counts(), b.rows(board.NEW)
    today, week = date.today().isoformat(), (date.today() + timedelta(days=7)).isoformat()
    out = [f"正在运行：{'，'.join(panel.running()) or '没有'}",
           f"岗位：还没投 {c[board.NEW]} 个（建议投 {sum(r['advice'] == '建议投' for r in new)}，还没配简历 {sum(not r['advice'] for r in new)}），能自动投 {b.ammo()} 个，低于 {board.low_water()} 个会去找",
           f"投递：今天提交 {b.submitted_today()} 个，计划每天 {plan['每天投几个']} 个；待投 {c[board.QUEUED]}；一共投成功 {c[board.DONE]}，本人自己投 {c[board.BY_HAND]}",
           f"试填通过、随时可以投的 {len(pick(b, plan, 999, trial='ok'))} 个（每家公司算一个）；答不了的必填题 {len(questions(b))} 道",
           f"最近连续 {clean_streak(b)} 份没有错误；自动投：{auto_block(b, plan) or '开着，试填通过就投'}"]
    todo = b.rows(board.UNSURE, board.MANUAL, board.FAILED)
    out += [f"\n要你处理的 {len(todo)} 个："] + [f"- [{r['status']}] {r['company']} — {r['title']}（{r['id']}）：{r['reason']} {r['url']}" for r in todo] if todo else ["\n没有要你处理的"]
    if near := sorted((r for r in new if r["advice"] == "建议投" and today <= (r["deadline"] or "") <= week), key=lambda r: r["deadline"]):
        out += [f"\n一周内截止、还没投的 {len(near)} 个："] + [f"- {r['deadline']} {r['company']} — {r['title']}（{r['id']}）"
                + ("，只能自己投 " + r["url"] if board.how_to_apply(r["ats"], r["url"]) == "manual" else "") for r in near]
    closed = []  # 一家有几个记号（公司名、招聘页），各自抄下来的原话可能长短不一：被拦的是同几份的，只列一次
    for key, x in sorted(says_no(b).items(), key=lambda kx: -len(kx[1]["jobs"])):
        if one := next((c for c in closed if set(x["jobs"]) <= set(c[0]["jobs"])), None):
            one[1].add(key)
        else:
            closed.append((x, {key}))
    if closed:
        out += [f"\n公司自己写明不收、整家先不投的 {len(closed)} 家："] + [
            f"- {x['company']}：“{x['quote'][:200]}”（{len(x['jobs'])} 份被这句拦下，还有 {sum(bool(keys & set(employer(dict(r)))) and r['id'] not in x['jobs'] for r in new)} 个没投的跟着停）"
            for x, keys in closed]
    if mail := sorted((HERE / "邮件汇报").glob("????-??-??.md")):  # mail_report.py 每天写的
        text = mail[-1].read_text(encoding="utf-8")
        out += [f"\n每日汇报（{mail[-1].stem}）：{text.splitlines()[2]}"]
        for part in ("邮箱里要你做的", "投递卡住、要你来定的"):
            if f"## {part}（" in text and f"## {part}（0）" not in text:
                out += [f"{part}：", text.split(f"## {part}", 1)[1].split("\n## ", 1)[0].split("\n", 1)[1].strip()]
    if plan["备注"]:
        out += ["\n你交代过的："] + [f"- {x}" for x in plan["备注"]]
    return "\n".join(out)


DATASET = Path(__file__).with_name("上次读数据集.txt")  # 公开职位数据集每天更新一次，读一次就够
MANIFEST = "https://storage.stapply.ai/jobs/v1/manifest.json"  # 写着这份数据是几点做出来的
SITEMAPS, SITEMAPS_EVERY = Path(__file__).with_name("上次读官网目录.txt"), 20 * 3600  # 八百多家公司官网公开的岗位目录，一天看一遍
WHOLE, WHOLE_EVERY = Path(__file__).with_name("上次全找.txt"), 4 * 3600  # 马上能投的不够时，隔这么久把公开搜索整个翻一遍，不只看最近两天的


def new_data() -> bool:
    """数据集比上次读的时候新。它每天早上八点半左右换新的；原来按“今天读过没有”算，过了零点就去读，读到的一直是前一天那份。"""
    last = DATASET.stat().st_mtime if DATASET.exists() else 0
    try:
        made = requests.get(MANIFEST, headers={"User-Agent": "job-finder/1.0"}, timeout=20).json()["generated_at"]
        return datetime.fromisoformat(made).timestamp() > last
    except (requests.RequestException, ValueError, KeyError, TypeError):  # 问不到就照一天一次
        return time.time() - last >= 86400


def refill() -> int:
    """同时只跑一个：两边都来叫的时候，后来的直接走。"""
    with Path(__file__).with_name("补货.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("已经在找了")
            return 0
        return _refill()


def _refill() -> int:
    """先扫公司自己的招聘页（一小时最多一次），再看公开职位搜索里新出的，再 ① 找岗位 → ② 配简历。配完才知道有几个“不建议投”，所以还不够就再来一轮。"""
    subprocess.run([sys.executable, "-B", str(HERE / "boards.py")])  # 扫不成也照样往下找
    with closing(board.Board()) as b:
        whole = ready(b) < board.low_water() and (not WHOLE.exists() or time.time() - WHOLE.stat().st_mtime >= WHOLE_EVERY)
    if whole:
        WHOLE.touch()
    if new_data():
        DATASET.touch()  # 先记下：读不成也等下一份，不每小时下载一遍 1.6 GB
        subprocess.run([sys.executable, "-B", str(HERE / "dataset.py")])
    if not SITEMAPS.exists() or time.time() - SITEMAPS.stat().st_mtime >= SITEMAPS_EVERY:
        SITEMAPS.touch()
        with contextlib.suppress(subprocess.TimeoutExpired):  # 平常一分半钟
            subprocess.run([sys.executable, "-B", str(HERE / "sitemaps.py")], timeout=900)
    subprocess.run([sys.executable, "-B", str(HERE / "more_boards.py"), *(["--sites", "0"] if whole else ["--fresh"])])  # 名单以外的公司、没有整页接口的系统（Paylocity、SuccessFactors、Breezy）：公开职位搜索里最近两天新出的，约一分钟
    with contextlib.suppress(subprocess.TimeoutExpired):  # 它自己最多十分钟，再加放进总表；网站不出声的时候不等
        subprocess.run([sys.executable, "-B", str(HERE / "fronts.py"), *(["--whole"] if whole else [])], timeout=1500)  # 大公司官网外壳后面的
    for _ in range(2):
        for script, args in (("find_jobs.py", ["--refill"]), ("tag.py", [])):
            code = subprocess.run([sys.executable, "-B", str(HERE / script), *args]).returncode
            if code:
                return code
        with closing(board.Board()) as b:
            if b.ammo() >= board.low_water():
                break
    subprocess.run([sys.executable, "-B", str(HERE / "big_list.py")])  # 每小时看几百家没盯着的公司，两天左右轮一遍；放在最后，不耽误上面找到的先投
    subprocess.run([sys.executable, "-B", str(HERE / "ask_ahead.py"), "scan", "--max-calls", "6"])  # 新来的先看一遍题，答不了的早点问
    return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("brief"), sub.add_parser("refill")
    sub.add_parser("questions")
    p = sub.add_parser("auto")
    p.add_argument("--only-ats", default="", metavar="ashby,oracle", help="只排、只投这些招聘系统的，用逗号隔开")
    p.add_argument("--chrome", nargs="+", default=[], metavar="招聘系统", help="用普通 Chrome 窗口投的系统，例如 ashby")
    p = sub.add_parser("run")
    p.add_argument("--chrome", nargs="+", default=[], metavar="招聘系统", help="用普通 Chrome 窗口投的系统，例如 ashby")
    p.add_argument("--hold", nargs="+", default=[], metavar="ID或招聘系统", help="这次先不试填、不投的")
    for cmd in ("plan", "rehearse"):
        p = sub.add_parser(cmd)
        p.add_argument("--n", type=int)
        p.add_argument("--category", nargs="+")
        p.add_argument("--term", nargs="+")
    sub.choices["rehearse"].add_argument("--ids", nargs="+", help="只试填这几个")
    for cmd in ("queue", "drop"):
        sub.add_parser(cmd).add_argument("ids", nargs="+")
    a = ap.parse_args()
    if a.cmd == "refill":
        sys.exit(refill())
    if a.cmd == "run":
        sys.exit(run(a.chrome, set(a.hold)))
    plan = load_plan()
    with closing(board.Board()) as b:
        if a.cmd == "brief":
            print(brief(b, plan))
        elif a.cmd == "questions":
            rows = questions(b)
            print("\n".join(f"{i}. {q}\n   {'、'.join(who)}" + (f"\n   选项：{'／'.join(o)}" if (o := choices(q)) else "")
                            for i, (q, who) in enumerate(rows, 1)) or "没有答不了的必填题")
        elif a.cmd == "rehearse":
            import apply_jobs
            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
            for noisy in ("httpx", "openai", "urllib3"):
                logging.getLogger(noisy).setLevel(logging.WARNING)
            plan |= {k: v for k, v in (("分类", a.category), ("实习时间", a.term)) if v}
            ids = a.ids or [r["id"] for r in pick(b, plan, a.n or REHEARSE, trial="none")]
            trials = apply_jobs.rehearse(ids, accounts=plan["投要注册账号的网站"])
            for jid, text in trials.items():
                print(f"- {b.get(jid)['company']} — {b.get(jid)['title']}（{jid}，{b.get(jid)['ats']}）：{text}")
            print(f"试填 {len(ids)} 个，填到底 {sum(apply_jobs.TRIAL_OK in t for t in trials.values())} 个，都没有提交。现在试填通过、可以投的一共 {len(pick(b, plan, 999, trial='ok'))} 个")
        elif a.cmd == "auto":
            if why := auto_block(b, plan):
                sys.exit(why)
            only = tuple(x.strip().lower() for x in a.only_ats.split(",") if x.strip())
            top_up(b, plan, only=only)
            more = [*(["--only-ats", ",".join(only)] if only else []), *(["--chrome", *a.chrome] if a.chrome else [])]
            sys.exit(send(b, plan, only, more))
        elif a.cmd == "plan":
            plan |= {k: v for k, v in (("分类", a.category), ("实习时间", a.term)) if v}
            left = room(b, plan) if a.n is None else a.n
            rows = pick(b, plan, left)
            for i, r in enumerate(rows, 1):
                print(f"{i}. {r['company']} — {r['title']}（{r['location']}）\n   {r['term']}，截止 {r['deadline'] or '没写'}，简历 {r['resume']}：{r['resume_why']}\n   {r['note']}\n   {sponsor.brief(r)}" + ("" if r["ats"] in TESTED else "\n   这类网站还没真的投成功过，可能会退回来让你自己投") + f"\n   {r['id']}  {r['url']}")
            print(f"共 {len(rows)} 个" + (f"，今天还能投 {left} 个，符合条件的不够" if len(rows) < left else "") + "。还没有放进待投，也没有提交。")
        elif a.cmd == "queue":
            done, not_done = queue(b, a.ids)
            print(f"放进待投 {len(done)} 个：" + "".join(f"\n- {x}" for x in done) + (f"\n没放进去 {len(not_done)} 个：" + "".join(f"\n- {x}" for x in not_done) if not_done else ""))
            b.export()
        else:
            print(f"标成不投 {sum(b.user_move(j, board.DROPPED, who='本人（跟大总管说的）') for j in dict.fromkeys(a.ids))} 个")
            b.export()


if __name__ == "__main__":
    main()
