"""整理 招聘页名单.json：除了榜单上见过的，还有哪些用 Greenhouse、Ashby 的公司在招美国实习。boards.py 每小时照它多扫这些。

    EasonPilot/.venv/bin/python 找岗位/board_list.py          # 下载公开数据集（约 240 MB），重写名单
    EasonPilot/.venv/bin/python 找岗位/board_list.py --keep <文件夹>   # 用已经下载好的 greenhouse.parquet、ashby.parquet、greenhouse.csv

数据是 stapply 公开职位数据集（CC0，不用账号，每天更新一次），里面有约 11,000 个 Greenhouse、Ashby 招聘页的全部职位。
只收现在挂着美国实习的（什么方向都算：这家今天招机械实习，下个月可能招数据实习）。没挂过实习的 9,000 多家扫了也是空的，还会让网站嫌太快。
以前名单里有的留着，除非那个招聘页已经不在数据集里了。一两个星期跑一次就够。要先装 duckdb。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import tempfile
from pathlib import Path

import boards
import find_jobs
import sponsor
import yaml
from jobagent import rules

DATA = "https://storage.stapply.ai/jobs/v1/{}/jobs.parquet"
NAMES = "https://raw.githubusercontent.com/kalil0321/ats-scrapers/main/ats-companies/{}.csv"  # 公司名 → 招聘页代号


# 招聘页的名字常带着“给谁看的”：某公司 Careers、某公司 Internship Program、CTC Campus - External, Not Advertised
_FOR_WHOM = re.compile(r"""(?ix)[\s\-–:,(“"]+ (?: careers?(\ page)? | job\ board | global\ job\ board | company\ website | website | private | confidential | handshake | referrals? | early
    | (?:full\ time\ and\ )?(?:student\ |summer\ |native\ american\ )?internships?(?:\ program(?:me)?s?)?(?:\ and\ volunteers|\ \(us)?(?::\ summer\ \d+)? | interns\ and\ volunteers
    | co-?op\ program | summer\ associate\ program | (?:campus|university)(?:\ (?:recruiting|recruitment|jobs))? | invit(?:e|ation)\ only | external,?\ not\ advertised
    | early\ career\b.* | early\ talent\b.* | new\ grad\b.* | apply\ today!? )\)?\s*$""")


# 不对外的招聘页：给被邀请的、被内推的、快退伍的军人用的，不替他从这里投
_NOT_OPEN = re.compile(r"(?i)invit(e|ation) only|not advertised|referrals?\b|- private$|\(confidential\)|skillbridge")


def employer_name(name: str) -> str:
    """去掉这些字，只留公司名：同一家公司最多投几个，是按公司名数的。"""
    name = " ".join(name.split())
    while (short := _FOR_WHOM.sub("", name)) and short != name:
        name = short
    return name


def board_of(url: str, company: str, slugs: dict[str, str]) -> tuple[str, str] | None:
    """这个职位在哪个招聘页上。网址是公司自己的（…?gh_jid=123）看不出代号，按公司名查。"""
    for ats, pattern in boards._BOARD:
        if (m := pattern.search(url or "")) and m[1].lower() not in ("embed", "v1"):
            return ats, m[1].lower() if ats == "greenhouse" else m[1]
    slug = slugs.get(company.strip().lower())
    return ("greenhouse", slug.lower()) if slug and "gh_jid=" in (url or "") else None


def build(jobs, slugs: dict[str, str], old: list[dict] = (), focus: dict | None = None) -> list[dict]:
    """jobs：（网址，标题，公司，地点，国家代号），数据集里的全部职位。挂着方向对的实习（settings.yaml 的 focus）的写上 focus，boards.py 先扫它们。"""
    alive, take, good = set(), {}, set()
    for url, title, company, place, country in jobs:
        if not (where := board_of(url, company or "", slugs)):
            continue
        if _NOT_OPEN.search(company or ""):
            continue
        alive.add((where[0], where[1].lower()))
        if sponsor.INTERN.search(title or "") and (country == "US" if country else sponsor.in_us(place or "", title)):
            if rules.in_focus(title, focus):
                good.add((where[0], where[1].lower()))
            take.setdefault((where[0], where[1].lower()), {"ats": where[0], "board": where[1], "company": employer_name(company or where[1])})
    for m in old:
        if (key := (m["ats"], m["board"].lower())) in alive or m.get("from"):  # from：more_boards.py 从别处找来的，这份数据集里本来就没有
            take[key] = m  # 公司名也用原来的：有几个是人看过页面改的（LISC 的招聘页名字就叫 Internship Opportunities）
    return sorted(({**m, "focus": key in good or bool(m.get("from") and m.get("focus"))} for key, m in take.items()), key=lambda m: (m["ats"], m["board"].lower()))


def read(folder: Path):
    import duckdb
    with duckdb.connect() as c:
        for ats in boards.API:
            cur = c.execute("SELECT url, title, company, location, country_iso FROM read_parquet(?)", [str(folder / f"{ats}.parquet")])
            while rows := cur.fetchmany(5000):
                yield from rows


def download(folder: Path) -> None:
    import requests
    for url, name in [(DATA.format(a), f"{a}.parquet") for a in boards.API] + [(NAMES.format("greenhouse"), "greenhouse.csv")]:
        with requests.get(url, headers={"User-Agent": "job-finder/1.0"}, timeout=(10, 120), stream=True) as r, (folder / name).open("wb") as f:
            r.raise_for_status()
            for part in r.iter_content(1 << 20):
                f.write(part)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=Path, help="已经下载好的文件夹，不再下载")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = a.keep or Path(tmp)
        if not a.keep:
            download(folder)
        with (folder / "greenhouse.csv").open(encoding="utf-8", newline="") as f:
            slugs = {r["name"].strip().lower(): r["slug"] for r in csv.DictReader(f) if re.fullmatch(r"[\w-]+", r["slug"] or "")}
        old = find_jobs.read_json(boards.MORE, [])
        new = build(read(folder), slugs, old, yaml.safe_load((find_jobs.AUTOAPPLY / "config/settings.yaml").read_text(encoding="utf-8")).get("focus"))
    if len(new) < len(old) / 2:  # 数据集那天没下全，别把好名单冲掉
        raise SystemExit(f"这次只整理出 {len(new)} 个，不到原来 {len(old)} 个的一半，没有改名单")
    part = boards.MORE.with_suffix(".tmp")
    part.write_text(json.dumps(new, ensure_ascii=False, indent=0), encoding="utf-8")
    part.replace(boards.MORE)
    print(f"名单里有 {len(new)} 个招聘页（原来 {len(old)} 个）")


if __name__ == "__main__":
    main()
