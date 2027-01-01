"""扫公司自己的招聘页：我们见过的每一家用 Greenhouse、Ashby 的公司，直接读它公开的职位接口，找方向对的暑期实习。

    EasonPilot/.venv/bin/python 找岗位/boards.py          # 离上次不到一小时就不扫
    EasonPilot/.venv/bin/python 找岗位/boards.py --now    # 马上扫

为什么要有：原来只看别人整理的实习榜单，榜单漏掉的、还没更新的都看不到。这两种网站程序填得最快最稳。
找到的写进 网上找到的.json，由 find_jobs.py 打开核对、读 JD，再由 tag.py 过硬性条件。只读公开接口，不投递。
除了见过的，还扫 招聘页名单.json 里的：别的公司里，公开数据集上看得到招美国实习的那些。
合起来约 1,180 家，不一次扫完：每轮 300 家轮着来，挂过方向对的实习的公司约两小时轮到一次，别的约十小时一次。
碰到一次 429（太快了），整轮马上停；那个网站按它说的 Retry-After 歇够了再问，最少一小时，歇的时候 --now 也不问它。投递程序用的是同一个接口，惹急了会一起停。
方向（settings.yaml 的 focus）、排除词、一家最多几个，都照原来的规矩。max_age_days 空着就不看发布了多少天。
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
import board  # noqa: E402
import find_jobs  # noqa: E402
import manager  # noqa: E402
import season  # noqa: E402
import sponsor  # noqa: E402
from jobagent import config, rules  # noqa: E402
from jobagent.models import Posting  # noqa: E402

STATE = HERE / "招聘页.json"  # 上次几点扫的、扫了几家、多出几个；每家上次几点问的（asked）；说太快了的网站等到几点（held）、它当时怎么说的（said）
MORE = HERE / "招聘页名单.json"  # 榜单上没见过、但招美国实习的公司：[{ats, board, company, focus}]，focus：数据集上看到过方向对的
EVERY = 3600
BATCH, FIRST = 300, 200  # 每轮扫几家；其中几家留给挂过方向对的实习的公司
AT_ONCE, NAP = 3, 1.0  # 同时读几家、每家读完歇几秒。约每秒 3 次；每秒 15 次时被 Greenhouse 限流过，读 JD 和投递也用同一个接口
API = {"greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs", "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}"}
_BOARD = (("greenhouse", re.compile(r"greenhouse\.io/(?:embed/job_app\?for=)?([\w-]+)")), ("ashby", re.compile(r"ashbyhq\.com/([\w.%-]+)")))


def last() -> dict:
    return find_jobs.read_json(STATE, {})


def known(rows) -> dict[tuple[str, str], str]:
    """见过的招聘页 → 公司名。rows：（网址，公司）。"""
    out: dict[tuple[str, str], str] = {}
    for url, company in rows:
        for ats, pattern in _BOARD:
            if (m := pattern.search(url or "")) and m[1].lower() not in ("embed", "v1"):
                out.setdefault((ats, m[1].lower() if ats == "greenhouse" else m[1]), company)
    return out


def places(rows) -> dict[tuple[str, str], str]:
    """要扫的招聘页：见过的，加上名单里的。Ashby 的代号大小写不同也是同一家。"""
    out = known(rows)
    have = {(ats, name.lower()) for ats, name in out}
    for m in find_jobs.read_json(MORE, []):
        if m["ats"] in API and (m["ats"], m["board"].lower()) not in have:
            have.add((m["ats"], m["board"].lower()))
            out[m["ats"], m["board"]] = m["company"]
    return out


class Limited(Exception):
    """网站说太快了。seconds：它要我们等多久；said：它的 Retry-After 原话。"""
    def __init__(self, seconds: float, said: str = ""):
        super().__init__(seconds)
        self.seconds, self.said = seconds, said


def wait_of(after: str) -> float:
    """Retry-After 说的是等几秒：它可以写秒数，也可以写到几点。看不懂就是 0。"""
    if after.strip().isdigit():
        return int(after)
    try:
        return parsedate_to_datetime(after).timestamp() - time.time()
    except ValueError:
        return 0


def ask(where: tuple[str, str]) -> list[dict]:
    """这家现在挂着的职位。读不到就当没有，下次轮到再来；网站说太快了就报 Limited，整轮停下。"""
    import requests
    from jobagent import http
    ats, name = where
    try:
        r = http.session(retry_429=False).get(API[ats].format(name), timeout=20)
        if r.status_code == 429:
            after = r.headers.get("Retry-After", "")
            raise Limited(max(EVERY, wait_of(after)), after)
        jobs = r.json().get("jobs") or [] if r.status_code == 200 else []
    except (requests.RequestException, ValueError, AttributeError):
        return []
    finally:
        time.sleep(NAP)
    if ats == "greenhouse":
        return [{"title": j["title"], "url": j["absolute_url"], "location": (j.get("location") or {}).get("name") or "", "posted": j.get("first_published") or ""} for j in jobs]
    return [{"title": j["title"], "url": j["jobUrl"], "location": j.get("location") or "", "posted": j.get("publishedAt") or ""} for j in jobs if j.get("isListed", True)]


def ask_all(todo: list[tuple[str, str]], get) -> tuple[list[list[dict] | None], dict[str, Limited]]:
    """一家一家问。有一个网站说太快了，整轮就停，剩下的都不问（是 None）。返回（各家的职位，哪个网站说的）。"""
    held: dict[str, Limited] = {}

    def one(where):
        if held:
            return None
        try:
            return get(where)
        except Limited as e:
            held[where[0]] = e
            return None
    with ThreadPoolExecutor(AT_ONCE) as pool:
        return list(pool.map(one, todo)), held


def turn(todo: dict, good: set, asked: dict, n: int | None = None) -> dict:
    """这一轮扫哪些：最久没问过的先来，挂过方向对的实习的公司（good，代号都是小写）占 FIRST 个，不够的用另一边补满。"""
    n = BATCH if n is None else n
    order = sorted(todo, key=lambda w: (asked.get("/".join(w), 0), w[1].lower()))
    first = lambda w: (w[0], w[1].lower()) in good  # noqa: E731
    mine, rest = [w for w in order if first(w)], [w for w in order if not first(w)]
    k = min(len(mine), max(n * FIRST // BATCH, n - len(rest)))
    return {w: todo[w] for w in mine[:k] + rest[:n - k]}


# “Summer/Fall 2027”夏天也招。没写年份的也算；标题别处写了别的年份的不算（“2026 Summer/Fall”“Summer/Fall Intern 2026”）
_OR_FALL = r"\bsummer\s*(?:/|&|[-–—]|,|\bor\b|\band\b)\s*(?:fall|autumn|winter|spring)\b"
_THIS_SUMMER = re.compile(rf"(?i)\bsummer\W{{0,3}}(20)?27\b|{_OR_FALL}\W{{0,3}}(20)?27\b|^(?!.*\b20(?!27)\d\d\b)(?!.*\b(?:summer|fall|autumn|winter|spring)\W{{0,3}}(?!27\b|20)\d\d\b).*{_OR_FALL}")
_NEVER = re.compile(r"(?i)new grad|recruiter|part[- ]time")


_DAILY = re.compile(r"(?i)\b(spring|fall|autumn|winter)( semester)?( 2027)?\b|\bpart[- ]time\b|\bco-?ops?\b|\byear[- ]?round\b")


def other_time(title: str) -> bool:
    """标题写的是别的时间。写明了 Summer 2027 的不算：“(2028 graduates) … Intern (Summer 2027)”说的是毕业年份，“Fall 2026/Spring-Summer 2027”夏天也招。"""
    return bool(sponsor.OTHER_TIME.search(title) and (_NEVER.search(title) or not _THIS_SUMMER.search(title)))


# 说得出是哪一行的词：公司名里有也留着，不然“Langan Engineering Intern”去掉公司名就看不出是工程的了
_A_FIELD = re.compile(r"(?i)engineer|construct|build|legal|\blaw|attorney|design|scien|research|\blabs?\b|architect|survey|medic|health|clinic|hospital|nurs|dental|veterinar|"
                      r"therap|pharma|school|academy|church|ministr|sport|athlet|theat|film|museum|farm|energy|power|electric|mechanic|robot|semicon|aero|space|environment|manufactur")
_NOT_HIS = re.compile(r"(?i)\bchurch|ministr|chapel|diocese|baptist|lutheran|physical therapy|performing arts|immunolog|human services|prevention council|landscap")  # 这些机构没写方向的实习，多半就是传教、护理、演出、园艺


_STATE_CODES = frozenset("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())  # 地点写全称、岗位名写缩写的


def plain(title: str, company: str, place: str = "") -> str:
    """岗位名去掉公司名和地名。“2027 Graham Capital Summer Internship – CT / NYC”只剩“2027 Summer Internship”：没写方向，方向看正文。
    以前只认光写“Summer 2027 Internship”的，Graham Capital、Rothera、Foundation Risk Partners 这样的全当成方向不对。"""
    names = [w for w in re.findall(r"[^\W_]+", company) if len(w) > 1]
    short = "".join(w[0] for w in names)
    drop = {w.lower() for w in [*names, *re.findall(r"[^\W_]+", place), *([short] if len(short) > 1 else []), *(("nyc", "city") if "new york" in place.lower() else ())] if not _A_FIELD.search(w)}
    return " ".join(re.sub(r"[^\W_]+", lambda m: "" if m[0].lower() in drop or m[0] in _STATE_CODES else m[0], re.sub(r"(?<=\w)['’]s\b", "", title)).split())


def wanted(j: dict, focus: dict | None, exclude, max_age: int | None, who: dict | None = None, company: str = "") -> bool:
    """who：本人的学位、身份、学校，给 rules.hard_filter 用（co-op、只招某校、只要博士的不要）。"""
    try:
        posted = datetime.fromisoformat(j["posted"].replace("Z", "+00:00")).timestamp() if j["posted"] else 0
    except ValueError:
        posted = 0
    t = j["title"]
    here = season.local(f"{j['location']} {t}")  # 圣路易斯的，学期中、co-op 也要
    if here:
        t = _DAILY.sub(" ", t)
    return bool((j.get("intern") or sponsor.intern(j["title"])) and not other_time(t) and sponsor.in_us(str(j["location"]), t) and (rules.in_focus(t, focus) or _no_field(t, company, str(j["location"]), focus))
                and not (exclude and find_jobs.excluded(t, exclude)) and not rules.too_old(posted, max_age, time.time())
                and not rules.hard_filter(Posting(source="", company="", title=t, url=""), **(who or {})))


def _no_field(title: str, company: str, place: str, focus: dict | None) -> bool:
    """去掉公司名和地名，剩下的是没写方向的暑期项目。要排除的词照旧看整个岗位名（“Acme Tax Internship”）。"""
    if _NOT_HIS.search(company):
        return False
    bare = plain(title, company, place) if company else title
    return bare != title and rules.in_focus(bare, focus) and not rules.in_focus(title, {"titles": (focus or {}).get("exclude")})


def applicant() -> dict:
    p = config.profile()
    return {"level": config.applicant_level(p), "citizen": bool(p["work_authorization"].get("us_citizen_or_permanent_resident")), "schools": rules.applicant_schools(p)}


def shut(r: dict) -> bool:
    """总表里还没投、挂在程序投不了的网站上的。同一个岗位在投得了的网站上又找到时，不算“已经有了”。"""
    return r["status"] in (board.NEW, board.MANUAL) and r["ats"] not in manager.CAN_REHEARSE


class Wants:
    """本人要什么、已经有了什么：一个岗位是不是新的、方向对的，都在这里问（boards.py 和 more_boards.py 共用）。take() 收下一个，同一个就不会再收第二次。"""
    def __init__(self, b: board.Board):
        cfg = yaml.safe_load(find_jobs.CONFIG.read_text(encoding="utf-8"))
        settings = yaml.safe_load((find_jobs.AUTOAPPLY / "config/settings.yaml").read_text(encoding="utf-8"))
        self.exclude = find_jobs.words(cfg["排除"]) if cfg.get("排除") else None
        self.focus, self.max_age, self.who = settings.get("focus"), settings.get("max_age_days"), applicant()
        with closing(sqlite3.connect(f"file:{find_jobs.AUTOAPPLY / 'data/jobagent.db'}?mode=ro", uri=True, timeout=30)) as db:
            listed = db.execute("SELECT url, company, id, reason FROM jobs").fetchall()
        self.rows = [dict(r) for r in b.rows()]
        self.pages = [(u, c) for u, c, *_ in listed] + [(r["url"], r["company"]) for r in self.rows]
        # 判定过的不再要；只因为榜单上发布太久、名称看不出方向没要的，这里按公司页面上的日期和名称再看一次（find_jobs.load_jobs 也是这样）
        self.seen = {i for _, _, i, why in listed if "发布超过" not in (why or "") and not (why or "").startswith("岗位名称不在你的方向")} | {r["id"] for r in self.rows}
        self.seen |= {rules.job_id(w["url"]) for w in find_jobs.read_json(find_jobs.WEB_JOBS, [])}
        self.names = {rules.same_job_key(r["company"], r["title"]) for r in self.rows}
        self.shut = self.names - {rules.same_job_key(r["company"], r["title"]) for r in self.rows if not shut(r)}
        self.most, self.sent = manager.most_per_company(manager.load_plan()), manager.applied(b)

    def why_not(self, company: str, j: dict) -> str:
        """不要的原因；要的是空的。"""
        if not wanted(j, self.focus, self.exclude, self.max_age, self.who, company):
            return "不合要求"
        name = rules.same_job_key(company, j["title"])
        if rules.job_id(j["url"]) in self.seen or name in self.names and not (name in self.shut and j.get("ats") in manager.CAN_REHEARSE):
            return "已经有了"
        return "这家投满了" if manager.already(self.sent, {"company": company, "url": j["url"], "ats": j.get("ats") or "", "applied_before": 0}) >= self.most else ""

    def take(self, company: str, j: dict) -> None:
        name = rules.same_job_key(company, j["title"])
        self.seen.add(rules.job_id(j["url"])), self.names.add(name), self.shut.discard(name)


@contextmanager
def writing(path: Path):
    """读出来、加上、写回去的这一小段，同时只许一个程序做。"""
    with (path.parent / f".{path.name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save_found(new: list[dict]) -> None:
    """加进 网上找到的.json，只加不删。"""
    with writing(find_jobs.WEB_JOBS):
        _save_found(new)


def _save_found(new: list[dict]) -> None:
    old = find_jobs.WEB_JOBS.stat().st_mtime if find_jobs.WEB_JOBS.exists() else None
    part = find_jobs.WEB_JOBS.with_suffix(".tmp")
    part.write_text(json.dumps(find_jobs.read_json(find_jobs.WEB_JOBS, []) + new, ensure_ascii=False, indent=1), encoding="utf-8")
    part.replace(find_jobs.WEB_JOBS)
    if old:
        os.utime(find_jobs.WEB_JOBS, (old, old))  # 补货任务看这个文件的日期判断今天上网搜过没有；这里不算那一次


def scan(b: board.Board, get=ask) -> dict:
    wants = Wants(b)
    every, before = places(wants.pages), last()
    asked = {k: at for k, at in (before.get("asked") or {}).items() if tuple(k.split("/", 1)) in every}
    good = {(ats, name.lower()) for ats, name in [*known([(r["url"], r["company"]) for r in wants.rows]), *((m["ats"], m["board"]) for m in find_jobs.read_json(MORE, []) if m.get("focus"))]}  # 总表里只有方向对的
    resting = {site: until for site, until in (before.get("held") or {}).items() if until > time.time()}
    todo = turn({w: c for w, c in every.items() if w[0] not in resting}, good, asked)
    got, held = ask_all(list(todo), get)
    new = []
    for company, jobs in zip(todo.values(), got):
        for j in jobs or []:
            if wants.why_not(company, j):
                continue
            wants.take(company, j)
            new.append({"company": company, "title": j["title"].strip(), "url": j["url"], "location": j["location"], "from": "公司自己的招聘页"})
    if new:
        save_found(new)
    now = time.time()
    asked |= {"/".join(where): now for where, jobs in zip(todo, got) if jobs is not None}  # 没问到的，下一轮排在最前面
    n, said = sum(j is not None for j in got), before.get("said", [])
    said = (said + [f"{datetime.now():%m-%d %H:%M:%S} {site} 返回 429，Retry-After：{e.said or '没写'}；这一轮问了 {n} 家" for site, e in held.items()])[-20:]
    out = {"at": now, "boards": n, "all": len(every), "read": sum(bool(j) for j in got), "jobs": sum(len(j or []) for j in got), "new": len(new), "asked": asked,
           "held": {**resting, **{site: now + e.seconds for site, e in held.items()}}, "said": said}
    STATE.write_text(json.dumps(out), encoding="utf-8")
    return out | {"found": new}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--now", action="store_true", help="不管上次是几点，马上扫")
    if not ap.parse_args().now and time.time() - last().get("at", 0) < EVERY:
        print("公司招聘页一小时内扫过了")
        return
    with closing(board.Board()) as b:
        r = scan(b)
    print(f"扫了 {r['boards']} 家公司的招聘页（一共 {r['all']} 家，轮着来），读到 {r['read']} 家、{r['jobs']} 个职位，多出 {r['new']} 个方向对的实习")
    for site, until in r["held"].items():
        print(f"  {site} 说太快了，{datetime.fromtimestamp(until):%m-%d %H:%M} 以后再问它")
    for j in r["found"]:
        print(f"  {j['company']} — {j['title']}")


if __name__ == "__main__":
    main()
