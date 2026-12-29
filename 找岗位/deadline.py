"""从 JD 里读申请截止日期，写进总表的 deadline（2027-01-31）和 deadline_why（原文）。读不到就空着，不猜。

    EasonPilot/.venv/bin/python 找岗位/deadline.py          # 给所有岗位重新读一遍，并列出依据
"""
from __future__ import annotations

import re
from contextlib import closing
from datetime import date

import board

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MON = r"(?P<{0}>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
# 2027-01-31 / 01/08/2027（美国写法，月在前）/ January 18th, 2027 / 18th December 2026 / 12 月 30 日
_DATE = re.compile(
    r"(?i)(?P<y1>20\d\d)-(?P<m1>\d\d?)-(?P<d1>\d\d?)|(?<![\d/])(?P<m2>\d\d?)/(?P<d2>\d\d?)/(?P<y2>20\d\d|\d\d)(?![\d/])"
    rf"|\b{_MON.format('m3')} (?P<d3>\d\d?)(?:st|nd|rd|th)?\b(?!\d)(?:,? ?(?P<y3>20\d\d))?"
    rf"|\b(?P<d4>\d\d?)(?:st|nd|rd|th)? (?:of )?{_MON.format('m4')},? (?P<y4>20\d\d)"
    r"|(?P<m5>\d\d?) ?月 ?(?P<d5>\d\d?) ?日")
# 说的是“申请到哪天为止”。日期要紧跟在后面、在同一句里
_BEFORE = re.compile(
    r"(?i)\b(?:application|apply|submission|posting) (?:deadline|closing date|close date|end date)|\bdeadline (?:to apply|for applications?|is\b|:)|\bclosing date|\bcloses on\b|\bposting closes\b"
    r"|\bapplications? (?:\w+ ){0,3}?(?:accepted|open|close[sd]?|due|received|submitted)\b|\bapply (?:by|before|no later than)\b|\bclosing the application window|截止")
_AFTER = re.compile(r"^ ?(?:日)?截止")  # “截止”
_OTHER = re.compile(r"(?i)interview|decision|notif|start|begin|program|class|graduat|posted|(?:posting date|\bdays (?:from|after|of)\b)(?!.*\b(?:until|till|through|thru|by|before|no later than)\b)")  # 中间提到这些，日期就不是截止日期
# “从 11 月 13 日到 1 月 1 日收申请”：头一个是开始收的日期，后一个才是截止
_TAKES = re.compile(r"(?i)accepted$|open$|received$|submitted$")
_WEEKDAY = r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?,? ?)?"
_SINCE = re.compile(rf"(?i)\b(?:from|between|after|since) ?{_WEEKDAY}$")
_TO = re.compile(rf"(?i)^[,\s]*(?:through|thru|to|until|till|and|[-–—])(?: and including)?\s*{_WEEKDAY}$")
# 日期前面有这些字，它就是截止，不管前面还说了什么（“open with a deadline of”、“for 5 days from posting or until”）；“after 1 月 15 日 will not be considered” 也是截止
_ENDS = re.compile(r"(?i)\b(?:until|till|through|thru|to|clos(?:es?|ing)|due|deadlines?|by|before|no later than|end(?:s|ing)?)\b|\bnow ?[-–—]")
_TOO_LATE = re.compile(r"(?i)^[^.;]{0,40}?\b(?:not|never|cannot|won['’]t|can['’]t|late|ineligible|disqualified)\b")


def _day(m: re.Match, seen: date) -> date | None:
    g = m.groupdict()
    n = next(i for i in "12345" if g[f"d{i}"])
    mon = g[f"m{n}"]
    month = int(mon) if mon.isdigit() else _MONTHS.index(mon[:3].lower()) + 1
    year = g.get(f"y{n}")
    try:
        if year:
            return date(int(year) % 100 + 2000, month, int(g[f"d{n}"]))
        d = date(seen.year, month, int(g[f"d{n}"]))  # 没写年份：找到岗位以后的第一个这一天
        return d if (seen - d).days <= 60 else date(seen.year + 1, month, d.day)
    except ValueError:
        return None


def find(text: str, seen: date) -> tuple[str, str]:
    """返回（截止日期，原文）。seen：找到这个岗位的日期。写了好几个截止日期时用最早的。"""
    text = re.sub(r"(?i)\b([ap])\.m\.?", r"\1m", " ".join(text.split()))
    got, dates, until = [], list(_DATE.finditer(text)), None
    for m, after in zip(dates, [*dates[1:], None]):
        d = _day(m, seen)
        lead = text[max(0, m.start() - 90):m.start()]
        cue = list(_BEFORE.finditer(lead))
        gap = lead[cue[-1].end():] if cue else ""
        if until and until[0] is m:
            a = until[1]
        elif cue and not re.search(r"[.;!?。；]", gap) and not _OTHER.search(gap) and not _DATE.search(gap):
            a = max(0, m.start() - 90) + cue[-1].start()
            span = after is not None and _TO.match(text[m.end():after.start()])
            ends = _ENDS.search(gap)
            opens = cue[-1].group()[-4:].lower() == "open" and not ends
            since = _SINCE.search(gap.strip()) and (span or not _TOO_LATE.match(text[m.end():]))
            if opens or since or span and not ends and _TAKES.search(cue[-1].group()):
                until = (after, a) if span else None
                continue
        elif _AFTER.match(text[m.end():]):
            a = m.start()
        else:
            continue
        if d is None or not -120 <= (d - seen).days <= 400:
            continue
        around = text[max(0, m.start() - 30):m.end() + 30]
        doubt = "要核实：" if "核实" in around or "第三方" in around else ""
        got.append((d.isoformat(), doubt + text[a:m.end() + (3 if a == m.start() else 0)].strip(" ，。")))
    return min(got, default=("", ""))


def update(b: board.Board) -> int:
    """给所有岗位写上截止日期，返回改了几个。先看 JD 和投递表里记的，再看备注。"""
    n = 0
    for r in b.rows():
        seen = date.fromisoformat(r["found_at"][:10])
        got = find(r["jd"], seen)
        if not got[0]:
            got = find(r["note"], seen)
        if got != (r["deadline"], r["deadline_why"]):
            b.conn.execute("UPDATE jobs SET deadline = ?, deadline_why = ? WHERE id = ?", (*got, r["id"]))
            n += 1
    return n


def main() -> None:
    with closing(board.Board()) as b:
        print(f"更新了 {update(b)} 个")
        b.export()
        for r in sorted(b.rows(), key=lambda r: r["deadline"]):
            if r["deadline"]:
                print(f"{r['deadline']} {r['company']} — {r['title'][:50]}：{r['deadline_why']}")


if __name__ == "__main__":
    main()
