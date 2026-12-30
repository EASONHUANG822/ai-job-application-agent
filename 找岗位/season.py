"""分清 夏季实习 和 日常实习（学期中、兼职、全年、跨到秋季的），写进总表的 term 和 term_why。

    EasonPilot/.venv/bin/python 找岗位/season.py          # 给所有岗位重新判断一遍，并列出每类的依据

只按岗位名、JD 原文和岗位清单标的季节判断，判断不了就写“时间没写明”，不猜。
本人投递表里来的岗位，以本人放在哪张表为准（sheet.py 写入），这里不改。
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlsplit

import board

SUMMER, DAILY, UNKNOWN = TERMS = ("夏季实习", "日常实习", "时间没写明")
BY_SHEET = "你的投递表"  # term_why 以它开头的不再改
AUTOAPPLY_DB = Path(__file__).resolve().parent.parent / "EasonPilot/data/jobagent.db"

_LATE = r"(?:october|november|december)"
TITLE_SUMMER = re.compile(r"(?i)\bsummer\b")
TITLE_DAILY = re.compile(r"(?i)\b(year[- ]?round|part[- ]time|spring|fall|winter|co-?op|off[- ]cycle|academic year)\b")
# 临时工、季节工、写着做几个月的，哪里都没写暑期：和日常实习一样，只要圣路易斯的
TITLE_TEMPORARY = re.compile(r"(?i)\b(temporary|temp|seasonal|(?:[5-9]|\d\d|five|six|seven|eight|nine|ten|eleven|twelve)[- ]months?)\b")
# 肯定不是只在暑假：写明学期中也要上班，做半年以上，或做到年底
JD_DAILY = re.compile(
    r"(?i)during the (?:school|academic) (?:year|semester)|\b(?:six|nine|twelve|6|9|12)[- ]months?(?:, full[- ]time)?,? (?:paid )?(?:internship|commitment|co-?op)"
    rf"|(?:may|june)[^.]{{0,20}} (?:until|through|to) (?:mid |late |early )?{_LATE}\b(?! 20\d\d (?:to|or|and))|\bspring 2027 (?:internship|semester|term)")
JD_SUMMER = re.compile(
    r"(?i)\bsummer (?:of )?20\d\d|\b20\d\d summer|\bsummer (?:intern|analyst|associate|program|break|term|semester|month)|\b(?:this|the|over|next|a) summer\b"
    r"|\b(?:may|june)\b(?! 20(?:28|29))[^.]{0,45}\b(?:july|august|aug|september)\b|\b(?:start|begin)\w*[^.]{0,50}\b(?:may|june)\b[^.]{0,12}2027")
# 每周不到 30 小时，又没提暑假
# 或者写明这份工作是兼职的
JD_PART = re.compile(
    r"(?i)(?<!not a )\bpart[- ]time,? (?:(?!(?:or|and|jobs?|work|roles?)\b)\w+ ){0,3}intern(?:ship)?\b|(?<=[.:] )part[- ]time schedule\b|(?<![\d.–-])[12]\d(?:\s*(?:-|–|to)\s*[12]\d)?\+? hours (?:per|a|each) week"
    r"|(?<!there )\b(?:this|is) (?:is )?(?:an? )?(?:\w+,? )?part[- ]time\b,? (?:[\w-]+,? ){0,3}(?:position|role|job|opportunity|internship)\b"
    r"|\b(?:type|schedule|status|arrangement)\W{1,4}part[- ]time\b(?! (?:employees|staff|workers|associates|team members))"
    r"|(?:^|(?-i:, ?[A-Z]{2}) )part[- ]time (?:position|role|job)\b")  # PRC 的抬头“San Antonio, TX Part-Time Position”，正文是咖啡吧接待


# 提到学期中、每周几小时，但说的不是这份实习的时间：某公司提醒 CPT 学生、NLR 讲保险、某公司的套话；全职兼职都招、暑假能全职的也不算只在学期中
_ASIDE = re.compile(r"(?i)in some countries|(?:limited|restricted) to part[- ]time|not eligible for|full[- ]?time\W{1,3}(?:(?:and|or|to)\W{1,2})?part[- ]?time|part[- ]?time\W{1,3}(?:(?:and|or|to)\W{1,2})?full[- ]?time|maximum of (?:3\d|40) hours|co-?op (?:opportunities|positions|terms) (?:may|can)"
                    r"|\b(?:FT|full[- ]time) during (?:the |school )?(?:summer|breaks?)")
# 这几句说的是面试、修够学分、开学后“可能有”的兼职，不是这份实习的时间：只把这一句盖掉，同一段里别的话照样看
_NOT_THE_JOB = re.compile(r"(?i)\binterviews? (?:will |may |to )?(?:be (?:held|conducted) |begin |start |take place |are (?:held |conducted )?)(?:in |during )?(?:the )?(?:early |mid |late )?spring\b(?: 20\d\d)?(?: semester| term)?\b(?! (?:20\d\d )?(?:intern|co-?op))"
                          r"|\b(?:credits?|credit hours|standing|sophomore|junior|senior|freshman|graduat\w+|coursework|degree)\b[^.;]{0,40}\b(?:by|before|at) the end of (?:the )?spring(?: 20\d\d)?(?: semester| term)?\b"
                          r"|\bpart[- ]time (?:work|opportunities|employment)\b(?: (?:during|in|throughout) the (?:school|academic) (?:year|semester))? may be available"
                          # 做完暑假“也许能”接着做：Menasha、Oshkosh、SLAC
                          r"|\b(?:potential for|possibility of|flexibility for) (?:part[- ]time|remote) (?:work|hours|employment)\b(?: \([^)]{0,40}\))? during the (?:school|academic) (?:year|semester)|\bopportunity to continue (?:their|your|the) (?:\w+ ){0,2}during the (?:school|academic) (?:year|semester)")
JD_IS_SUMMER = re.compile(r"(?i)\bthis is a summer internship\b")  # 岗位自己说了，后面的“也能延长到全年”不算
# 圣路易斯和周边：日常实习只要这里的
_LOCAL = re.compile(r"(?i)\b(?:st\.?|saint) ?louis\b(?! park)"
                    r"|\b(?:clayton|chesterfield|maryland heights|creve coeur|brentwood|o.?fallon|(?:st\.?|saint) (?:charles|peters)|hazelwood|earth city|fenton|kirkwood|webster groves|ballwin|bridgeton|town and country|des peres"
                    r"|university city|florissant|wentzville|ladue|olivette|berkeley|sunset hills)\W+(?:mo|missouri)\b|\b(?:edwardsville|collinsville|belleville|scott afb|fairview heights|o.?fallon|sauget)\W+(?:il|illinois)\b")


def local(place: str) -> bool:
    return bool(_LOCAL.search(place or ""))


def far_daily(r) -> bool:
    """学期中上班、又不在圣路易斯的（远程也算不在）。没写地点的不算，留着看。"""
    return r["term"] == DAILY and bool((r["location"] or "").strip()) and not local(r["location"])


# 岗位名没写年份，网址里写着：Barclays 的“Markets Quantitative Analyst Intern”，网址是 …-Summer-Internship-Program-2028-…，那时本人已经毕业，填到注册才停下
_LATER_SUMMER = re.compile(r"(?i)(?<![a-z])summer(?:[-_ ]+(?!(?:j?r|req\w*|id|class|grad\w*)[-_ ])[a-z&,]+){0,5}[-_ ]+(?<!_)(20(?:2[89]|3\d))(?!\d)(?![-_ ]+(?:\d|grad|bachelor|master|phd))|(?<!\d)(?<!class[-_ ]of[-_ ])(?<!202[67][-_ ])(20(?:2[89]|3\d))[-_ ]+summer(?![a-z])")


def later_summer(r) -> str:
    """网址写明是 2027 年以后的暑期，岗位名和正文又都没说 2027 年暑期：返回网址里的那几个字。"""
    m = _LATER_SUMMER.search(unquote(unquote(urlsplit(r["url"] or "").path)))
    return "" if not m or "2027" in r["title"] or re.search(r"(?i)\b(?:summer|may|june|july|aug(?:ust)?)\b[^.;\n]{0,40}\b2027\b|\b2027\W{1,3}summer\b", r["jd"] or "") else m[0]


def _quote(text: str, m: re.Match) -> str:
    a, z = max(0, m.start() - 30), min(len(text), m.end() + 30)
    a = text.find(" ", a) + 1 if a else 0
    z = text.rfind(" ", m.end(), z) if z < len(text) and " " in text[m.end():z] else z
    return f"JD 写着“{text[a:z].strip()}”"


def classify(title: str, jd: str, listed: list[str] = ()) -> tuple[str, str]:
    """返回（哪一类，依据）。listed：岗位清单标的季节，例如 ["Summer 2027"]。"""
    text, daily = " ".join(jd.split()), TITLE_DAILY.search(title)
    plain = _NOT_THE_JOB.sub(lambda m: " " * len(m[0]), text)  # 一样长，摘原句时位置不变
    if TITLE_SUMMER.search(title):
        return SUMMER, f"岗位名写着 Summer，也写了 {daily[0]}" if daily and daily[0].lower() in ("spring", "fall", "winter") else "岗位名写着 Summer"
    if daily:
        return DAILY, f"岗位名写着 {daily[0]}"
    for term, pat in ((SUMMER, JD_IS_SUMMER), (DAILY, JD_DAILY), (SUMMER, JD_SUMMER), (DAILY, JD_PART)):
        for m in pat.finditer(text if term == SUMMER else plain):
            if term == SUMMER or not (re.search(r"(?i)exten[ds]", text[max(0, m.start() - 80):m.start()]) or _ASIDE.search(text[max(0, m.start() - 60):m.end() + 60])):  # “表现好可以延长到学期中”还是暑假的
                return term, _quote(text, m)
    seasons = [s for s in listed if s != "N/A"]
    if seasons and all(s.startswith("Summer") for s in seasons):
        return SUMMER, f"岗位清单标的是 {'、'.join(seasons)}，" + ("JD 没写具体时间" if text else "还没读到 JD")
    if text and (m := TITLE_TEMPORARY.search(title)):
        return DAILY, f"岗位名写着 {m[0]}，岗位名、JD 和清单都没写暑期"
    return UNKNOWN, "岗位名、JD 和清单都没写是哪个季节" if text else "还没读到 JD，清单也没写季节"


def update(b: board.Board) -> int:
    """给所有岗位写上分类，返回改了几个。"""
    listed = {}
    if AUTOAPPLY_DB.exists():
        with closing(sqlite3.connect(f"file:{AUTOAPPLY_DB}?mode=ro", uri=True, timeout=30)) as db:
            listed = {i: json.loads(t or "[]") for i, t in db.execute("SELECT id, terms FROM jobs")}
    n = 0
    for r in b.rows():
        if r["term_why"].startswith(BY_SHEET):
            continue
        got = classify(r["title"], r["jd"], listed.get(r["id"], []))
        if got != (r["term"], r["term_why"]):
            b.conn.execute("UPDATE jobs SET term = ?, term_why = ? WHERE id = ?", (*got, r["id"]))
            n += 1
    return n


def main() -> None:
    with closing(board.Board()) as b:
        print(f"更新了 {update(b)} 个")
        b.export()
        rows = b.rows()
        for r in sorted(rows, key=lambda r: (r["term"], r["term_why"])):
            print(f"[{r['term']}] {r['company']} — {r['title']}：{r['term_why']}")
        print("，".join(f"{k} {n}" for k, n in Counter(r["term"] for r in rows).most_common()))


if __name__ == "__main__":
    main()
