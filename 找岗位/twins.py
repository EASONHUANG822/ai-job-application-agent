"""是不是同一个岗位。同一个岗位常常挂在几处：公司名写法不同、标题多了季节或城市、同一个编号放在两个网站上。投过一条，别的就不再投。

以前只比公司名和标题，写法差一点就认不出来，4 个岗位因此各投了两次。
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from itertools import combinations
from urllib.parse import parse_qsl, urlsplit

from find_jobs import name_key, rules

SEASON, YEAR = re.compile(r"\b(?:summer|fall|autumn|spring|winter)\b"), re.compile(r"\b20\d\d\b")
FILLER = re.compile(r"\b(?:intern(?:ship)?s?|co op|program(?:me)?|the|and|for|of|in|a|start|date)\b")  # 标题里有没有都一样的字
NOT_A_CITY = {"united", "states", "america", "headquarters", "remote", "hybrid", "onsite"}
ENOUGH, NEARLY_ALL, MOSTLY, HALF = 60, 0.95, 0.7, 0.5  # 正文拆成连着五个词的片段：短的那份至少有这么多个才比；95% 也在另一份里算一样，不到一半算两回事


def plain(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def by_name(r: dict) -> tuple[str, str]:
    """同公司、同标题。一个岗位在两个城市各挂一条的也算，只投一条。"""
    return name_key(r["company"]), re.sub(r"\W+", " ", r["title"].casefold()).strip()


def by_number(url: str) -> tuple[str, str] | None:
    """链接里的（网站，岗位编号）。Workday 同一个编号放在几个招聘页上，后面会多出 -1、-2；像 R2026-5 这样的不能去掉。
    Oracle 的 acme-dev5、acme-test 是 acme 的另一个网址，编号是同一套；Dayforce 几家公司共用一个网址，编号各编各的。"""
    u = urlsplit(url or "")
    host, path, asked = (u.hostname or "").lower().removeprefix("www."), re.sub(r"/apply(/.*)?$|/$", "", u.path), {k.lower(): v for k, v in parse_qsl(u.query)}
    if who := re.match(r"([\w-]+)\.wd\d+\.myworkdayjobs\.com$", host) or (re.search(r"/recruiting/([^/]+)/", path) if host.endswith(".myworkdaysite.com") else None):
        no = re.search(r"_([^_/]*\d[^_/]*)$", path)
        short = re.sub(r"-\d$", "", no[1]) if no else ""
        return (who[1].lower(), (short if re.search(r"\d{3}", short) and not re.fullmatch(r"\D*20\d\d", short) else no[1]).lower()) if no else None
    if host.endswith(".isolvedhire.com"):  # ApplicantPro 的另一个网址，公司代号和编号都一样
        host = host.removesuffix(".isolvedhire.com") + ".applicantpro.com"
    # 编号在问号后面、或者网址里标题写不写都行的四种：以前认不出来，全靠公司名、标题和正文像不像
    if host.endswith(".taleo.net") and asked.get("job"):
        return host, asked["job"].lower()
    if host == "recruitingbypaycor.com":
        return (host, asked["id"].lower()) if asked.get("id") else None
    if no := re.search(r"/(?:JobDetail|FolderDetail|JobApplication|Job-Description)/(?:[^/]+/)?(\d+)$", path, re.I):  # Avature
        return host, no[1]
    if no := re.search(r"/postings/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?=/|$)", path, re.I):  # Pinpoint
        return "pinpointhq.com", no[1].lower()
    if host.endswith(".oraclecloud.com"):
        host = re.sub(r"-(?:dev|test)\d*(?=-|$)", "", host.split(".")[0])
    if host.endswith(".csod.com"):  # Cornerstone：同一个岗位有 /requisition/90768/application 和 /home/requisition/90768 两种链接
        no = re.search(r"/requisition/(\d+)(?=/|$)", path)
        return (host, no[1]) if no else None
    if host.endswith(".clearcompany.com"):  # apply.clearcompany.com/<公司>?jobId=<编号> 和 <公司>.clearcompany.com/careers/jobs/<编号>/apply 是同一个
        no = re.search(r"/careers/jobs/([0-9a-f-]{36})(?=/|$)", path, re.I)
        no = asked.get("jobid") or (no[1] if no else "")
        return ("clearcompany.com", no.lower()) if no else None
    if host.endswith(".applytojob.com"):  # JazzHR：/apply/jobs/details/<编号> 和 /apply/<编号>/<标题> 是同一个岗位
        no = re.search(r"^/apply/(?:jobs/details/)?(\w{8,})(?=/|$)", u.path)
        return (host, no[1].lower()) if no else None
    if host.endswith("dayforcehcm.com"):
        host += "/" + re.sub(r"^/\w\w-\w\w/|^/", "", path).split("/")[0].lower()
        if no := re.search(r"/jobs/(\d+)$", path):  # 编号常常只有三四位；同一个岗位的 CANDIDATEPORTAL 有的大写有的小写
            return host, no[1]
    if re.search(r"(?:^|\.)(?:paycomonline\.net|pageuppeople\.com|silkroad\.com)$", host):  # 也是共用网址、编号各编各的，网址里又看不出是哪家：不按编号认
        return None
    no = re.search(r"/(?:jobs?|roles|search|positions?)/(?:[^/]+/)?(\d{5,})(?=/|$)", path) or re.search(r"(JR\d{5,}|R\d{5,})(?=EXTERNAL)", asked.get("jobseqno", "")) \
        or re.search(r"/jobs/(\d{5,8})-(?=[\w-]*[a-z])", path, re.I)  # Teamtailor：careers.robot.com/jobs/619654-…，同一个岗位有的带 ?ats=teamtailor，有的没带；标题也会以数字开头（…-2027-summer-…）
    no = asked.get("gh_jid") or asked.get("opportunityid") or (no[1] if no else "")
    return (host, no.lower()) if no else None


def core(r: dict) -> str:
    """标题去掉季节、年份、地名和有没有都一样的字。"""
    place, title = set(plain(r["location"]).split()), plain(r["title"])
    for extra in (SEASON, YEAR, FILLER):
        title = extra.sub(" ", title)
    return " ".join(w for w in title.split() if w not in place)


def cannot_be(a: dict, b: dict) -> bool:
    """城市、季节或年份都写了，却一个都对不上。"""
    facts = lambda r: (set(re.findall(r"[a-z]{4,}", (r["location"] or "").lower())) - NOT_A_CITY, set(SEASON.findall(plain(r["title"]))), set(YEAR.findall(plain(r["title"]))))  # noqa: E731
    return any(x and y and not x & y for x, y in zip(facts(a), facts(b)))


def groups(rows: list[dict]) -> Callable[[dict], str]:
    """给每个岗位一个代号，代号一样的就是同一个岗位；返回查代号用的函数。算同一个的：
    ① 同公司同标题，除非是 Workday 上两个编号、正文也不像；② 编号一样，公司、网站或标题也对得上；
    ③ 标题去掉季节、地名后一样，城市对得上，正文几乎一样（公司名可以不同）；有一条没正文的，就要公司也一样；
       标题一字不差的，正文七成一样就算；只有一半多一样的，还要一边的公司名写在另一边里：路易斯安那州的招聘门户改写过 GDIT 的启事，差点投重；
    ④ 挂在两个招聘系统上，照 more_boards.other_door 的认法（rules.same_job_key）是同一个，城市、季节也对得上：正文两边写得不一样也算，不然两条都会投出去。"""
    head = {r["id"]: r["id"] for r in rows}

    def top(jid: str) -> str:
        while head.get(jid, jid) != jid:
            jid = head[jid]
        return jid

    pieces: dict[str, set[str]] = {}

    def text(r: dict) -> set[str]:
        if r["id"] not in pieces:
            w = plain(r["jd"]).split()
            pieces[r["id"]] = {" ".join(w[i:i + 5]) for i in range(len(w) - 4)}
        return pieces[r["id"]]

    def overlap(a: dict, b: dict) -> float | None:
        """正文有多少一样，0 到 1；有一份太短，不好说，是 None。"""
        x, y = text(a), text(b)
        return len(x & y) / short if (short := min(len(x), len(y))) >= ENOUGH else None

    def one_name(a: dict, b: dict) -> bool:
        x, y = by_number(a["url"]), by_number(b["url"])
        two = "workday" in a["url"] and "workday" in b["url"] and x and y and x[0] == y[0] and x[1] != y[1]
        return not (two and (n := overlap(a, b)) is not None and n < HALF)

    def one_number(a: dict, b: dict) -> bool:
        (site, no), (other, _) = by_number(a["url"]), by_number(b["url"])
        if site == other or name_key(a["company"]) == name_key(b["company"]):
            return True
        long = re.search(r"\d{5}", no)  # R12 这样短的编号，哪家都可能有
        return bool(long and core(a)) and core(a) == core(b) and ((n := overlap(a, b)) is None or n >= HALF)

    def one_text(a: dict, b: dict) -> bool:
        if cannot_be(a, b):
            return False
        if (n := overlap(a, b)) is None:
            return bool(core(a)) and name_key(a["company"]) == name_key(b["company"])
        return n >= NEARLY_ALL or n >= HALF and bool(core(a)) and by_name(a)[1] == by_name(b)[1] and (n >= MOSTLY or names(a, b) or names(b, a))

    def names(a: dict, b: dict) -> bool:
        """a 的公司名写在 b 的标题里，或者在 b 的正文里出现过两次以上。"""
        who = plain(a["company"])
        return len(who) >= 4 and (f" {who} " in f" {plain(b['title'])} " or f" {plain(b['jd'])} ".count(f" {who} ") >= 2)

    def one_key(a: dict, b: dict) -> bool:
        return rules.detect_ats(a["url"]) != rules.detect_ats(b["url"]) and not cannot_be(a, b)

    named, numbered, alike, keyed = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        named[by_name(r)].append(r), alike[core(r)].append(r), keyed[rules.same_job_key(r["company"], r["title"])].append(r)
        if no := by_number(r["url"]):
            numbered[no[1]].append(r)
    for some, one in ((named, one_name), (numbered, one_number), (alike, one_text), (keyed, one_key)):
        for a, b in (pair for those in some.values() for pair in combinations(those, 2)):
            if top(a["id"]) != top(b["id"]) and one(a, b):
                head[top(a["id"])] = top(b["id"])
    return lambda r: top(r["id"])
