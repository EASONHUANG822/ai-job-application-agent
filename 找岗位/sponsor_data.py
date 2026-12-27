"""雇主担保记录：把美国劳工部公开的 LCA 数据整理成 担保记录.db，给 sponsor.py 查。

    cd ~/job-agent
    uv run --no-project --with python-calamine python 找岗位/sponsor_data.py            # 下载缺的季度，重新整理（约 1.2 GB，几分钟）
    uv run --no-project --with python-calamine python 找岗位/sponsor_data.py --dir 文件夹  # 用已经下载好的文件

数据来自 https://www.dol.gov/agencies/eta/foreign-labor/performance ，一个季度更新一次。MyVisaJobs、Immihelp 上的雇主记录也出自这份数据；
那两个网站不让程序读（前者 403，后者 robots.txt 不许抓搜索结果），所以直接用源头。
LCA 是雇主申请 H-1B 之前要交的工资申报：只说明这家公司申报过，不等于签证获批，更不等于这个岗位会担保。
原始文件里有联系人的姓名、电话，这里一概不存。
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import tempfile
import time
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = HERE / "担保记录.db"
PAGE = "https://www.dol.gov/agencies/eta/foreign-labor/performance"
YEARS = 3  # 近几个财年（财年从前一年 10 月 1 日开始）

# 和本人五个方向相近的职位：按职业代码（SOC），再用岗位名补上代码看不出来的
FIELDS = {
    "商业分析与咨询": ("13-1111", "13-1161", "15-2031"),
    "数据科学": ("15-2051", "15-2041", "15-2099", "15-2098"),
    "数据工程": ("15-1242", "15-1243"),
    "量化与风险": ("13-2054", "13-2041", "13-2099", "15-2011", "15-2021"),
    "投行与研究": ("13-2051", "19-3011"),
}
TITLES = (("数据工程", r"data engineer|analytics engineer|data warehouse|\betl\b"),
          ("量化与风险", r"\bquant|\brisk (analyst|associate|model)|credit (analyst|risk)|model validation"),
          ("数据科学", r"data scien|data analy|product analyst|statistic|machine learning"),
          ("商业分析与咨询", r"business (analy|intelligence)|strategy (analyst|associate|consult)|management consult"),
          ("投行与研究", r"investment (analyst|bank)|equity research|valuation|financial analyst"))

SCHEMA = """
CREATE TABLE employers (      -- 每个雇主实体、财年、方向一行；母公司和子公司是不同的实体，不合并
    name TEXT NOT NULL, key TEXT NOT NULL, fein TEXT NOT NULL, place TEXT NOT NULL, fy INTEGER NOT NULL,
    field TEXT NOT NULL,      -- 五个方向之一；空的是其他职位
    cases INTEGER NOT NULL, new INTEGER NOT NULL,      -- 获认证的申报件数；其中新雇用的（不是续签、转公司）
    entry INTEGER NOT NULL,   -- 工资等级 I、II 的件数：接近应届生
    dependent INTEGER NOT NULL,                        -- 申报时自称 H-1B dependent 的件数（多为外包公司）
    last TEXT NOT NULL, titles TEXT NOT NULL           -- 最近一次认证的日期；最常见的岗位名
);
CREATE INDEX employers_key ON employers(key);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

_FORMS = r"(incorporated|inc|llc|l l c|llp|lllp|lp|l p|corporation|corp|company|co|limited|ltd|plc|pllc|pc|p c|na|n a|national association|" \
         r"gmbh|ag|sa|s a|nv|n v|pbc|the)"


def key(name: str) -> str:
    """公司名去掉大小写、标点和 Inc、LLC 这类后缀。USA、Group、Holdings 不去掉：那常常是另一个实体。"""
    s = re.sub(r"(?i)\b(d/?b/?a|f/?k/?a|a/?k/?a)\b.*", "", name)
    s = " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’.]", "", s.lower().replace("&", " and "))).split())
    s = re.sub(r"^the ", "", s)
    while (t := re.sub(rf"\s+(and )?{_FORMS}$", "", s)) != s:
        s = t
    return re.sub(r" and$", "", s)


def field(soc: str, title: str) -> str:
    code = soc[:7]
    # 岗位名更具体：很多 Data Engineer 报的是软件开发的代码
    if code.startswith(("13-", "15-", "19-3")):
        for name, pat in TITLES:
            if re.search(pat, title.lower()):
                return name
    return next((name for name, codes in FIELDS.items() if code in codes), "")


def links(years: int = YEARS) -> list[tuple[int, int, str]]:
    """网页上最近几个财年的季度文件：（财年，季度，网址），新的在前。"""
    html = urllib.request.urlopen(PAGE, timeout=60).read().decode("utf-8", "replace")
    got = {(int(y), int(q)): u for u, y, q in re.findall(r'href="([^"]*LCA_Disclosure_Data_FY(\d{4})_Q(\d)\.xlsx)"', html)}
    newest = max((y for y, _ in got), default=0)
    return [(y, q, u if u.startswith("http") else "https://www.dol.gov" + u) for (y, q), u in sorted(got.items(), reverse=True) if y > newest - years]


def download(folder: Path) -> None:
    for y, q, url in links():
        path = folder / f"LCA_Disclosure_Data_FY{y}_Q{q}.xlsx"
        if path.exists():
            continue
        print(f"下载 FY{y} Q{q}", flush=True)
        part = path.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, part.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        part.rename(path)
        time.sleep(2)


COLS = ("CASE_NUMBER", "CASE_STATUS", "VISA_CLASS", "JOB_TITLE", "SOC_CODE", "NEW_EMPLOYMENT", "EMPLOYER_NAME", "EMPLOYER_FEIN",
        "EMPLOYER_CITY", "EMPLOYER_STATE", "PW_WAGE_LEVEL", "H_1B_DEPENDENT", "DECISION_DATE")


def read(path: Path) -> list[dict]:
    """一个季度的文件，只留 COLS。FY2025 Q1 的列名写成 H-1B_DEPENDENT，所以比列名时只看字母和数字；缺了哪列就报错，不当成空的。"""
    from python_calamine import CalamineWorkbook
    rows = CalamineWorkbook.from_path(str(path)).get_sheet_by_index(0).iter_rows()
    plain = lambda c: re.sub(r"[^A-Z0-9]", "", str(c).upper())  # noqa: E731
    head = [plain(h) for h in next(rows)]
    at = [head.index(plain(c)) for c in COLS]
    return [{c: r[i] for c, i in zip(COLS, at)} for r in rows]


def read_all(files: list[Path]):
    """四个进程一起读，按 files 的顺序给出结果。"""
    with ProcessPoolExecutor(4) as pool:
        yield from zip(files, pool.map(read, files))


def build(files: list[Path], out: Path = DB, rows_of=read_all) -> dict:
    """新的季度先读：同一个案件编号只算一次，以最新的状态为准。整理完才替换旧的库。"""
    seen: set[str] = set()
    n, titles, last, names, places = defaultdict(Counter), defaultdict(Counter), {}, defaultdict(Counter), {}
    quarters = []
    files = sorted(files, key=lambda p: re.findall(r"FY(\d{4})_Q(\d)", p.name)[0], reverse=True)
    for path, rows in rows_of(files):
        fy, q = map(int, re.findall(r"FY(\d{4})_Q(\d)", path.name)[0])
        used = 0
        for r in rows:
            case = str(r["CASE_NUMBER"]).strip()
            if not case or case in seen:
                continue
            seen.add(case)
            name = " ".join(str(r["EMPLOYER_NAME"]).split())
            if r["CASE_STATUS"] != "Certified" or r["VISA_CLASS"] != "H-1B" or not key(name):
                continue
            title, fein = " ".join(str(r["JOB_TITLE"]).split()), str(r.get("EMPLOYER_FEIN") or "")
            k = (key(name), fein, fy, field(str(r["SOC_CODE"]), title))
            n[k].update(cases=1, new=int(float(r["NEW_EMPLOYMENT"] or 0) > 0), entry=int(str(r["PW_WAGE_LEVEL"]) in ("I", "II")),
                        dependent=int(str(r["H_1B_DEPENDENT"]).startswith("Y")))
            titles[k][title] += 1
            names[k[:2]][name] += 1
            places.setdefault(k[:2], f"{str(r['EMPLOYER_CITY']).title()}, {r['EMPLOYER_STATE']}")
            last[k] = max(last.get(k, ""), str(r["DECISION_DATE"])[:10])
            used += 1
        quarters.append(f"FY{fy} Q{q}")
        print(f"FY{fy} Q{q}：{used} 件", flush=True)
    tmp = out.with_suffix(".new")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    db.executemany("INSERT INTO employers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
        (names[k[:2]].most_common(1)[0][0], k[0], k[1], places[k[:2]], k[2], k[3], c["cases"], c["new"], c["entry"], c["dependent"], last[k],
         "；".join(t for t, _ in titles[k].most_common(4))) for k, c in n.items()])
    meta = {"quarters": "、".join(sorted(quarters)), "built": date.today().isoformat(), "source": PAGE, "cases": str(sum(c["cases"] for c in n.values()))}
    db.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
    db.commit()
    db.close()
    tmp.replace(out)
    return meta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path, help="LCA_Disclosure_Data_FY….xlsx 所在的文件夹；不写就下载到临时文件夹，用完删掉")
    ap.add_argument("--out", type=Path, default=DB)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as t:
        folder = a.dir or Path(t)
        if not a.dir:
            download(folder)
        print(build(sorted(folder.glob("LCA_Disclosure_Data_FY*_Q*.xlsx")), a.out))


if __name__ == "__main__":
    main()
