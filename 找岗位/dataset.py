"""每天读一次公开职位数据集，把名单以外的公司也找一遍：Workday 五千多家，加上程序投得了的另外几个招聘系统。

    EasonPilot/.venv/bin/python 找岗位/dataset.py              # 下载（约 1.6 GB，一两分钟，读完就删）、挑、放进总表。接着运行 tag.py
    EasonPilot/.venv/bin/python 找岗位/dataset.py --dry        # 只看挑出哪些，什么都不写
    EasonPilot/.venv/bin/python 找岗位/dataset.py --keep <文件夹>   # 下载好的留在这里，已经有的不再下载

数据是 stapply 公开职位数据集（CC0，不用账号，每天更新一次），带正文，所以不用去问各家网站。来历见 找岗位来源.md。
方向、排除词、学期、地点都照 more_boards.sift 的规矩；一家公司连总表里还没投的、投过的一起，不超过“同一家公司一共最多”。
要先装 duckdb：uv pip install --python EasonPilot/.venv/bin/python duckdb
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import boards  # 它先把 EasonPilot/src 放进 sys.path
import board
import find_jobs
import gate
import manager
import more_boards
import sponsor
from jobagent import jd, rules

DATA = "https://storage.stapply.ai/jobs/v1/{}/jobs.parquet"
SYSTEMS = ("workday", "successfactors", "oracle", "avature", "paylocity", "breezy", "paycor", "cornerstone", "pinpoint", "teamtailor", "applicantpro", "isolved_hire", "clearcompany", "eightfold", "bamboohr", "jazzhr", "dayforce", "taleo", "crelate", "greenhouse", "ashby")  # 程序会投的，其中三个最后要本人点一下（together.CLICK）
FILE = {"taleo": "taleo_enterprise"}  # 数据集里的文件名不一样的；它叫 taleo 的那份是 Taleo Business Edition，另一个系统
SAME_AS = {"isolved_hire": "applicantpro"}  # 同一套招聘系统换了个名字，数据集里单独一个文件：3.2 万个岗位，第一次读多出 10 个能自动投的
SHELL = "talentbrew"  # Radancy 做的公司官网，只是外壳：只拿网址（fronts.py 要），不当成岗位
LISTED = ("workday", "greenhouse", "ashby")  # 招聘页名单.json 里收的系统
PARTIAL = ("cornerstone",)  # 数据集里的正文只有半截，“只收本科生”“要美国公民”常常不在里面
STALE = 4  # 数据集几天没重新看过的，可能已经关了
TAKEN = (board.NEW, board.QUEUED, board.APPLYING, board.DONE, board.UNSURE, board.BY_HAND)
_US_LINK = re.compile(r"(?i)united-states|\bUSA?\b")
_INSIDE = re.compile(r"(?i)non-?public|/private\b|/internal|confidential")  # 不对外的招聘页
_NAMES = {"jobs.bmwgroup.com": "BMW Group"}  # 数据集写错的公司名
FROM_DATA = "JD 来自公开职位数据集（stapply），官网程序读不到；投之前请点开官网看一眼"
_ENTRY = re.compile(r"\s*\((?:external|college|campus|intern|student|early)[^)]*\)\s*$", re.I)  # An employer (CollegeInternships)


def american(place: str, country: str, title: str, url: str, at_home: bool = False) -> bool:
    """数据集写了国家的听它的；没写的，地点或网址里要看得出在美国。什么都看不出的不要：里面混着马来西亚、新加坡、中国的。
    at_home：这家公司别的岗位几乎全在美国，那么只写“Multiple Locations”“Corporate Office”“Remote”或者空着的也是美国的。"""
    if country:
        return country == "US"
    if at_home and sponsor.in_us("", title) and rules.is_us_location(place):  # 美国公司也有写着 Toronto、London 的
        return True
    if place.strip():
        return bool(sponsor.in_us(place, title) and more_boards._HERE.search(place)) or bool(re.search(r",\s*(%s)\b" % "|".join(sorted(more_boards.rules.US_STATES)), place))
    return bool(_US_LINK.search(url))


_THIS_SUMMER = re.compile(r"(?i)\bsummer\W{0,3}(?:20)?27\b|\b2027\W{0,3}summer\b")
_STARTS_WORK = re.compile(r"(?i)new (?:college )?grad|full[- ]?time|entry[- ]level|\bgraduates\b|\bstart(?:s|ing)?\b|\bcamp|teacher|nurse|\bRN\b|residen|cohort|\bco[- ]ops?\b|\b(?:tax|audit|assurance|leasing) associate")
_CALLED_INTERN = re.compile(r"(?i)\b(?:this|our|the|an?|paid|summer|as|2027)\b(?:[ -]\w+){0,3} intern(?:ship)?s?\b")


def hidden_intern(title: str, text: str) -> bool:
    """岗位名只写了 Summer 2027、没写 intern，正文说了是实习的：某公司“Software Development - Summer 2027”、Superior“Information Technology … - Summer 2027”。
    提到一两次的多半是“有实习经历优先”，不算；夏天入职的正式工作也不算。"""
    if not _THIS_SUMMER.search(title) or _STARTS_WORK.search(title):
        return False
    said, called = len(re.findall(r"(?i)\bintern(?:ship)?s?\b", text)), len(_CALLED_INTERN.findall(text))
    return said >= 3 and called >= 1 or said >= 2 and called >= 2


def posting(system: str, row: dict, oldest: str, homes: frozenset | set = frozenset()) -> dict | None:
    """数据集的一行 → more_boards.sift 认得的岗位；不是美国实习、太久没更新的是 None。homes：岗位几乎全在美国的公司。"""
    title, place, url = " ".join((row["title"] or "").split()), row["location"] or "", row["url"] or ""
    if not url or str(row["fetched_at"] or "9") < oldest or _INSIDE.search(url) or not american(place, row["country_iso"] or "", title, url, (row["company"] or "") in homes):
        return None
    if not (by_name := sponsor.intern(title)) and not hidden_intern(title, row["description"] or ""):
        return None
    unmarked = system == "teamtailor" and not re.search(r"(?i)^https?://[^/?#]*\bteamtailor\.com(?=[/?#]|$)|[?&]ats=teamtailor\b", url)  # 网址的样子认得出也照旧加：不加，同一个岗位换了编号，会再进来一次
    if unmarked or system in ("teamtailor", "eightfold") and rules.detect_ats(url) != system:  # 挂在公司自己的网址上（careers.robot.com/jobs/619654-…、www.careers.teva/careers/job/…），光看网址认不出是哪种系统
        url += ("&" if "?" in url else "?") + f"ats={system}"
    return {"ats": SAME_AS.get(system, system), "company": _ENTRY.sub("", (row["company"] or "").strip()), "title": title, "url": url, "location": place, "posted": str(row["posted_at"] or ""), "us": True,
            "from": f"公开职位数据集 stapply（{date.today()}）", "text": row["description"] or ""} | ({} if by_name else {"intern": True})


def download(folder: Path) -> None:
    import requests

    def one(system: str) -> None:
        to = folder / f"{system}.parquet"
        if to.exists():
            return
        part = to.with_suffix(".part")
        with requests.get(DATA.format(FILE.get(system, system)), headers={"User-Agent": "job-finder/1.0"}, timeout=(10, 120), stream=True) as r, part.open("wb") as f:
            r.raise_for_status()
            for block in r.iter_content(1 << 20):
                f.write(block)
        part.replace(to)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, SYSTEMS))
    with contextlib.suppress(requests.RequestException):  # 只是补网址用的，下不来不耽误别的
        one(SHELL)


def rows(file: Path):
    import duckdb
    with duckdb.connect() as c:
        cur = c.execute("SELECT url, title, company, location, country_iso, posted_at, fetched_at, description FROM read_parquet(?) WHERE regexp_matches(title, '(?i)intern|co-?op|summer')", [str(file)])
        names = [d[0] for d in cur.description]
        while got := cur.fetchmany(5000):
            yield from (dict(zip(names, r)) for r in got)


def at_home(file: Path) -> frozenset:
    """写了国家的岗位里，九成五以上在美国的公司（至少 5 个岗位才算）。"""
    import duckdb
    with duckdb.connect() as c:
        return frozenset(r[0] for r in c.execute("SELECT company FROM read_parquet(?) WHERE company IS NOT NULL AND country_iso IS NOT NULL AND country_iso != '' GROUP BY company "
                                                 "HAVING count(*) >= 5 AND avg(CASE WHEN country_iso = 'US' THEN 1.0 ELSE 0 END) >= 0.95", [str(file)]).fetchall())


def opening(url: str) -> str:
    """Workday 的同一个岗位会挂在校招、社招几个入口上，编号一样：ameren …_034623 和 …_034623-1。别的系统是空的。"""
    p = urlsplit(url)
    m = re.search(r"_([A-Za-z]*-?[\d-]*?\d{4,})(?:-\d{1,2})?/?$", p.path) if (p.hostname or "").endswith(".myworkdayjobs.com") else None
    return f"{p.hostname.split('.')[0]} {m[1]}" if m else ""


def cap(new: list[dict], had: list[dict], most: int, plan: dict | None = None) -> list[dict]:
    """一家公司最多 most 个，总表里还没投的、投过的都算；核对过、条件拿不准或不建议投的不占名额，自动投不会挑它们
。先要标题写明 2027 的。"""
    room, seen = Counter(), {opening(r["url"]) for r in had} - {""}
    for r in had:
        # 没读到正文的还没核对，照旧占着
        checked = plan is not None and r["status"] == board.NEW and gate.verdict(r) in (gate.PASS, gate.ASK, gate.FAIL)
        if r["status"] in TAKEN and not (checked and r["advice"] and not manager.worth(r, plan)):
            room.update(manager.employer(r))
    out = []
    for j in sorted(new, key=lambda j: ("2027" not in j["title"], "portal" in j["company"].lower())):
        if (key := opening(j["url"])) in seen:
            continue
        who = manager.employer(j)
        if max(room[k] for k in who) < most:
            room.update(who)
            seen |= {key} - {""}
            out.append(j)
    return out


def with_text(j: dict, get=None) -> dict:
    """正文就用数据集里的，不去问网站。"""
    return {**{k: v for k, v in j.items() if k != "text"}, "jd": more_boards.plain(j["text"])}


def without_half(new: list[dict]) -> list[dict]:
    """正文只有半截的系统，正文留空：放进总表的时候 find_jobs 会自己去官网读全文，已经关了的也在那里去掉。"""
    return [{**j, "jd": ""} if rules.detect_ats(j["url"]) in PARTIAL else j for j in new]


def fill_in(b, found, dry: bool = False) -> list[str]:
    """总表里还没有正文的（Workday 官网不让程序读，公开转载上也没有），数据集里有同一个岗位的就补上，tag.py 才能核对硬性条件。返回补了哪些。"""
    want = {_same(r["url"]): r for r in b.rows(board.NEW) if not (r["jd"] or "").strip()}
    done = []
    for row in found if want else ():
        if (r := want.get(_same(row["url"] or ""))) is None or len(text := more_boards.plain(row["description"] or "")) < jd.MIN_TEXT:
            continue
        del want[_same(row["url"])]
        done.append(r["id"])
        if not dry:
            b.conn.execute("UPDATE jobs SET jd = ?, problem = ?, checked_at = ? WHERE id = ? AND TRIM(jd) = ''", (text, FROM_DATA, board.now(), r["id"]))
    return done


def _same(url: str) -> str:
    """同一个岗位的网址一样。Workday 的只看哪家公司和最后一段（标题加编号）：前面的语言、入口、地点各处写得不一样；光看编号不行，R25_1139 和 R26_1139 会混。"""
    p = urlsplit(url.lower())
    if not (p.hostname or "").endswith(".myworkdayjobs.com"):
        return rules.canonical_key(url).lower()  # 编号写在问号后面的（Taleo 的 job=、Paycor 的 id=）不能去掉，不然会补成别的岗位的正文
    return p.hostname.split(".")[0] + " " + re.sub(r"(\d{4,})-\d{1,2}$", r"\1", p.path.rstrip("/").removesuffix("/apply").rsplit("/", 1)[-1])


def save_shapes(folder: Path) -> int:
    """Cornerstone、Avature 每家公司的网址怎么写，Radancy 做的官网上每个实习的网址，给 more_boards.link 拼链接用。返回几条。"""
    import duckdb
    with duckdb.connect() as c:
        urls = lambda s, only="": [r[0] for r in c.execute(f"SELECT url FROM read_parquet(?){only}", [str(f)]).fetchall()] if (f := folder / f"{s}.parquet").exists() else []  # noqa: E731
        interns = " WHERE regexp_matches(title, '(?i)intern|co-?op|summer')"
        shapes = more_boards.shapes(urls("cornerstone") + urls("avature")) | more_boards.shapes(urls("cornerstone", interns) + urls("avature", interns) + urls(SHELL, interns))  # 一家有几个招聘站的，听挂着实习的那个（Farm Bureau：实习在 1，别的多在 28）
    if len(shapes) < 100:  # 那天没下全，别把好的冲掉
        return 0
    part = more_boards.SHAPES.with_suffix(".tmp")
    part.write_text(json.dumps([[*k, v] for k, v in sorted(shapes.items())], ensure_ascii=False), encoding="utf-8")
    part.replace(more_boards.SHAPES)
    return len(shapes)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只看，不写")
    ap.add_argument("--keep", type=Path, help="数据留在这个文件夹")
    a = ap.parse_args()
    oldest = str(date.today() - timedelta(days=STALE))
    with tempfile.TemporaryDirectory() as tmp, closing(board.Board()) as b:
        folder = a.keep or Path(tmp)
        folder.mkdir(parents=True, exist_ok=True)
        download(folder)
        plan, wants = manager.load_plan(), boards.Wants(b)
        found = (j for s in SYSTEMS for home in [at_home(folder / f"{s}.parquet")] for r in rows(folder / f"{s}.parquet") if (j := posting(s, r, oldest, home)))
        every, pages, why = more_boards.sift(found, wants, plan, reader=with_text)
        every = [{**j, "company": _NAMES.get(urlsplit(j["url"]).hostname or "") or j["company"]} for j in every]  # 总表里以前就写错的，sift 会照着写回来
        new = without_half(cap(every, wants.rows, wants.most, plan))
        texts = fill_in(b, (r for s in SYSTEMS if s not in PARTIAL for r in rows(folder / f"{s}.parquet") if str(r["fetched_at"] or "9") >= oldest), a.dry)
        print("，".join(f"{k} {n}" for k, n in why.most_common()) + f"；每家最多 {wants.most} 个，留下 {len(new)} 个；补上正文 {len(texts)} 个")
        for j in new if a.dry else ():
            print(f"  {j['company']} — {j['title']}（{str(j['location'])[:40]}）{j['url']}")
        if not a.dry:
            save_shapes(folder)
            grown = more_boards.grow({w: p for w, p in pages.items() if w[0] in LISTED and p["focus"]}, f"dataset.py {date.today()}")
            more_boards.add(new)
            print(f"总表多了 {more_boards.to_board(b, new)} 个，招聘页名单多了 {grown} 个。接着运行 tag.py 过硬性条件、配简历")


if __name__ == "__main__":
    main()
