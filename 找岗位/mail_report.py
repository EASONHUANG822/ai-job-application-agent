"""每日汇报：本人每天只看这一页。邮箱里有什么要做的、投了哪些公司、别的求职邮件说了什么；投递时卡住、导师和 Claude 都解决不了、要本人来的。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/mail_report.py               # 读新邮件，写今天的汇报
    EasonPilot/.venv/bin/python 找岗位/mail_report.py --days 30     # 汇报最近 30 天的，不只是上次以后的
    EasonPilot/.venv/bin/python 找岗位/mail_report.py --done 12     # 编号 12 的那件事做完了，以后不再提醒
    EasonPilot/.venv/bin/python 找岗位/mail_report.py --refresh     # 不读邮箱，只按现有数据重写 最新.html（Orca 侧框看的那页）
    EasonPilot/.venv/bin/python 找岗位/mail_report.py --letters     # 只收新的投递确认信，不用大模型；rounds.py 每 5 分钟叫一次，“已投”那页就能很快显示
    EasonPilot/.venv/bin/python 找岗位/mail_report.py --install     # 每天 9:00 自动跑（--uninstall 取消）

只读：不发、不删、不标已读，不点邮件里的链接，不改岗位总表的状态，也不投递。邮件和总表对不上时只提醒，由本人或投递 agent 去核对。
读哪些邮件由 EasonPilot 的 inbox.py 决定：先在本机看标题和正文，只有求职邮件才交给大模型分类。

投递时卡住的问题由导师 agent（mentor.py）分析，每天自动跑时先让它看一遍新问题。

汇报存成 邮件汇报/<日期>.html（给人看）和 .md（给大总管读）；最新.html 永远是最新的一份，每分钟自己重新载入。
"""
from __future__ import annotations

import argparse
import html
import imaplib
import logging
import os
import plistlib
import re
import subprocess
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from email.utils import parseaddr
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
from jobagent import config, inbox  # noqa: E402
from jobagent.apply.mail import _close_name  # noqa: E402
from jobagent.db import DB  # noqa: E402
from jobagent.llm import LLM  # noqa: E402

import board  # noqa: E402
import mentor  # noqa: E402

OUT = HERE / "邮件汇报"
AGENT = "com.jobagent.mail-report"
PLIST = Path.home() / "Library/LaunchAgents" / f"{AGENT}.plist"
FIRST_DAYS = 30  # 第一次汇报看多久以前的
LATEST = "最新.html"
WAIT = timedelta(hours=2)  # 提交以后这么久还没有确认邮件，才说没收到
TODO, SENT, NEWS = "邮箱里要你做的", "邮件显示已经投递的公司", "其他求职邮件"
DECIDE, HAND = "投递卡住、要你来定的", "只能你自己投的"
CHECK = "邮件和岗位总表对不上的"
MEET = "已经约好的面试"
_BOOKED = re.compile(r"(?i)\binterview\b.*\b(scheduled|confirmed|booked)\b|\b(scheduled|confirmed|booked)\b.*\binterview\b|面试(已|已经)?(安排|约|定|确认)好|已(安排|约|定|确认)好?.{0,6}面试")


def _squash(name: str) -> str:
    return re.sub(r"[\W_]+", "", (name or "").casefold())


@lru_cache(maxsize=100_000)  # 作战室实时更新，每次都要比一万多对
def same_company(a: str, b: str) -> bool:
    """两个写法是不是同一家：完全一样、一个是另一个的开头几个词，或只差空格（Workday 的发件人是 highmarkhealth）。"""
    return bool(_squash(a)) and (_squash(a) == _squash(b) or _close_name(a, b))


_met: dict[str, tuple[set[str], set[str]]] = {}  # 邮件里的公司名 → （比过的公司，是同一家的）


def _same_as(name: str, companies: set[str]) -> set[str]:
    """companies 里哪些和 name 是同一家。比过的不再比：两千封邮件乘两千家，每次重比要 12 秒，作战室就打不开。"""
    seen, same = _met.setdefault(name, (set(), set()))
    new = companies - seen
    same |= {c for c in new if same_company(name, c)}
    seen |= new
    return same & companies


def since_last(today: date) -> datetime:
    """上一次汇报（今天以前的）是什么时候写的。同一天再跑一次，内容只多不少。"""
    before = [p for p in OUT.glob("????-??-??.md") if p.stem < today.isoformat()]
    return datetime.fromtimestamp(max(before).stat().st_mtime) if before else datetime.now() - timedelta(days=FIRST_DAYS)


def sent_mails(adb: DB, jobs: list) -> list[dict]:
    """所有申请确认邮件：时间、公司，和总表里对应的岗位（同一家有几个岗位时，标题写了哪个就是哪个）。"""
    tenants, out, companies = inbox._tenant_companies(adb), [], {r["company"] for r in jobs}
    for t, sender, subject in inbox.applied_mails(adb):
        name = inbox.sender_company(sender, subject, tenants)
        same = _same_as(name, companies)
        rows = [r for r in jobs if r["company"] in same] if same else []
        titled = [r for r in rows if _squash(r["title"])[:25] in _squash(subject)]
        out.append({"at": t.replace(tzinfo=None), "company": rows[0]["company"] if rows else name, "subject": subject,
                    "rows": titled or rows, "certain": bool(titled) or len(rows) == 1})
    return out


def mismatches(mails: list[dict], jobs: list, now: datetime) -> list[dict]:
    """总表和邮箱对不上的。只提醒，不改状态：没收到邮件不等于没投上，不能因此重投。"""
    out = []
    reading_from = min((m["at"] for m in mails), default=now)
    about: dict[str, list[dict]] = {}
    for m in mails:
        for x in m["rows"]:
            about.setdefault(x["id"], []).append(m)
    for r in jobs:
        at = datetime.fromisoformat(r["status_at"]) if len(r["status_at"]) > 10 else None
        if at is None or at < reading_from:
            continue  # 只有日期的是本人自己投的，没有准确时间
        got = [m for m in about.get(r["id"], []) if m["at"] >= at - timedelta(minutes=30)]
        if r["status"] == board.DONE and not got and now - at > WAIT:
            out.append({"text": f"{r['company']} — {r['title']}：总表写着投递成功（{at:%m-%d %H:%M}），但没找到确认邮件。不要重投，先看看垃圾邮件"})
        elif r["status"] in (board.UNSURE, board.FAILED, board.MANUAL) and got:
            out.append({"text": f"{r['company']} — {r['title']}：总表写着“{r['status']}”，但 {got[0]['at']:%m-%d %H:%M} 收到了这家的确认邮件，可能已经投上了，核对前不要再投",
                        "note": got[0]["subject"]})
    return out


def totals(adb: DB, jobs: list, confirmed: int) -> list[tuple[str, int, str]]:
    """最上面的总数：名称、数字、小字。投了多少以总表为准，其余数邮件。"""
    n = {s: sum(r["status"] == s for r in jobs) for s in (board.DONE, board.BY_HAND)}
    kinds = dict(adb.conn.execute("SELECT kind, count(*) FROM inbox_items GROUP BY kind").fetchall())
    return [("一共投了", sum(n.values()), f"程序投 {n[board.DONE]}，自己投 {n[board.BY_HAND]}"), ("确认邮件", confirmed, "封"),
            ("面试邀请", kinds.get("interview", 0), "封"), ("拒信", kinds.get("rejection", 0), "封")]


def meetings(adb: DB, today: date) -> list[dict]:
    """约好了、还没到日子的面试。约好以后就不是待办了，不单独列出来会被忘掉。同一家同一天只列一条，以最后一封信为准。"""
    out: dict[tuple, dict] = {}
    for r in adb.conn.execute("SELECT * FROM inbox_items WHERE kind IN ('interview', 'completed', 'update') AND status != 'done' "
                              "AND deadline >= ? ORDER BY received", (today.isoformat(),)):
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", r["deadline"]) or not _BOOKED.search(f"{r['subject']} {r['summary']}"):
            continue
        left = (date.fromisoformat(r["deadline"]) - today).days
        when = {0: "就是今天", 1: "明天"}.get(left, f"还有 {left} 天")
        out[_squash(r["company"]), r["deadline"]] = {
            "text": f"{r['deadline'][5:]} {r['company'] or '公司不明'}：{r['summary'] or r['subject']}", "urgent": left <= 2,
            "note": f"{when} · {r['received'][5:10]} 收到的信 · 会议链接在那封信里", "day": r["deadline"]}
    return sorted(out.values(), key=lambda x: x["day"])


def report(adb: DB, b: board.Board, since: datetime, now: datetime | None = None, unread: list[str] = ()) -> dict:
    """汇报的内容。每一条：text，可能有 note（小字）和 link。unread：还没有密码、读不到的邮箱。"""
    now = now or datetime.now()
    jobs = b.rows()
    applied = [r for r in jobs if r["status"] in (board.DONE, board.BY_HAND, board.UNSURE, board.FAILED, board.MANUAL, board.APPLYING, board.QUEUED)]
    mails = sent_mails(adb, applied)
    todo = []
    for i in inbox.open_items(adb):
        left = (date.fromisoformat(i["deadline"]) - now.date()).days if re.fullmatch(r"\d{4}-\d\d-\d\d", i["deadline"] or "") else None
        due = "邮件没写截止日期" if left is None else f"{i['deadline'][5:]} 截止，" + ("就是今天" if left == 0 else f"还有 {left} 天")
        todo.append({"text": f"[{inbox.LABEL[i['kind']]}] {i['company'] or '公司不明'}：{i['summary'] or i['subject']}",
                     "note": f"{due} · {i['received'][5:10]} 收到" + (f"，提醒过 {i['count']} 次" if i["count"] > 1 else "") + f" · 编号 {i['id']}",
                     "link": i["link"], "urgent": left is not None and left <= 2})
    new = [m for m in mails if m["at"] >= since]
    sent = [{"text": f"{m['at']:%m-%d %H:%M} {m['company']}" + (f" — {m['rows'][0]['title']}" if m["certain"] else ""),
             "note": "" if m["rows"] else "总表里没找到这家：可能是你自己投的，或者邮件里公司名的写法不一样"} for m in new]
    news = []
    for r in adb.conn.execute("SELECT * FROM inbox_items WHERE kind IN ('rejection', 'update', 'completed', 'other') AND received >= ? "
                              "ORDER BY received DESC", (since.isoformat(timespec="seconds"),)):
        if r["kind"] == "other" and not r["company"]:
            continue  # 简报、岗位推荐，和哪家的申请都没关系
        news.append({"text": f"{r['received'][5:10]} [{inbox.LABEL[r['kind']]}] {r['company'] or parseaddr(r['sender'])[0] or r['sender']}：{r['summary'] or r['subject']}"})
    return {"since": since, "now": now, MEET: meetings(adb, now.date()), TODO: todo, SENT: sent, NEWS: news, CHECK: mismatches(mails, applied, now),
            DECIDE: [], HAND: [], "unread": list(unread), "totals": totals(adb, jobs, len(mails)), "total": len(mails), "companies": sorted({m["company"] for m in mails}, key=str.casefold)}


def add_mentor(r: dict, b: board.Board, adb: DB, review: bool = False) -> None:
    """加上投递时卡住、要本人来的。review：先让导师看一遍新问题（要调用大模型，只在每天自动跑时做）。"""
    with closing(mentor.Cases()) as cases:
        if review:
            try:
                mentor.review(b, adb, cases, limit=12)
            except Exception as e:  # noqa: BLE001  导师没跑成，汇报照样要出
                logging.warning("导师没分析成：%s", e)
        r[DECIDE], r[HAND] = mentor.for_user(b, cases)


def headline(r: dict) -> str:
    return (f"约好的面试 {len(r[MEET])} 场，" if r[MEET] else "") + f"邮箱里要你做的 {len(r[TODO])} 件，投递要你定的 {len(r[DECIDE])} 件，新的确认邮件 {len(r[SENT])} 封，其他求职邮件 {len(r[NEWS])} 封" + (f"，对不上的 {len(r[CHECK])} 个" if r[CHECK] else "")


def warning(r: dict) -> str:
    return f"⚠️ 这个邮箱还读不到，下面不包括它收到的邮件：{'、'.join(r['unread'])}。运行“设置邮箱验证码”以后就能读" if r["unread"] else ""


def _sections(r: dict):
    for name, none in ((MEET, ""), (TODO, "没有要做的测评、面试或待办。"), (DECIDE, "没有要你定的。"), (HAND, ""), (SENT, "没有新的确认邮件。"), (NEWS, "没有别的求职邮件。"), (CHECK, "")):
        if r[name] or none:
            yield name, r[name], none


def as_text(r: dict) -> str:
    out = [f"# 每日汇报 {r['now']:%Y-%m-%d}", "", f"{headline(r)}。（{r['since']:%m-%d %H:%M} 以后收到的）"] + ([warning(r)] if warning(r) else [])
    for name, rows, none in _sections(r):
        out += ["", f"## {name}（{len(rows)}）", ""]
        out += [f"{n}. {x['text']}" + (f"\n   {x['note']}" if x.get("note") else "") + (f"\n   {x['link']}" if x.get("link") else "")
                for n, x in enumerate(rows, 1)] or [none]
    return "\n".join(out + ["", f"邮箱里一共有 {r['total']} 封申请确认邮件：{'、'.join(r['companies']) or '没有'}", ""])


STYLE = """:root{color-scheme:light dark;--bg:#fff;--fg:#1c1f23;--dim:#5d6670;--line:#dfe3e7;--acc:#0b5cad;--bad:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#16181b;--fg:#e8eaed;--dim:#a0a8b1;--line:#33383e;--acc:#7db8f5;--bad:#f2978f}}
body{margin:0 auto;max-width:760px;padding:24px 16px 60px;background:var(--bg);color:var(--fg);font:16px/1.6 -apple-system,"PingFang SC",sans-serif}
h1{font-size:22px;margin:0}h2{font-size:17px;margin:30px 0 4px}ol{list-style:none;margin:0;padding:0}li{border-top:1px solid var(--line);padding:10px 0;overflow-wrap:anywhere}
.d{color:var(--dim);font-size:14px}.urgent .d,.bad{color:var(--bad)}a{color:var(--acc);font-size:14px}p{margin:4px 0}
.t{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:12px;margin:16px 0}.t b{display:block;font-size:30px;line-height:1.2}"""


def as_html(r: dict, live: bool = False) -> str:
    """邮件里的字和链接都不可信：全部转义，链接只留 http(s)，并写出它通向哪个网站。"""
    e, body = html.escape, []
    for name, rows, none in _sections(r):
        body.append(f"<h2>{name}（{len(rows)}）</h2>")
        items = []
        for x in rows:
            url = x.get("link") or ""
            link = (f'<a href="{e(url)}" target="_blank" rel="noopener noreferrer">打开 {e(urlsplit(url).hostname or "")}</a>'
                    if re.match(r"https?://", url) else "")
            items.append(f'<li{" class=urgent" if x.get("urgent") else ""}>{e(x["text"])}'
                         + (f'<div class="d">{e(x["note"])}</div>' if x.get("note") else "") + link
                         + (f'<details class="d"><summary>导师和 Claude 的讨论</summary>{"".join(f"<p>{e(t)}</p>" for t in x["talk"])}</details>' if x.get("talk") else "") + "</li>")
        body.append(f"<ol>{''.join(items)}</ol>" if items else f'<p class="d">{none}</p>')
    top = "".join(f'<div>{e(name)}<b>{n}</b><span class="d">{e(note)}</span></div>' for name, n, note in r["totals"])
    reload = '<meta http-equiv="refresh" content="60">' if live else ""
    return (f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">{reload}'
            f"<title>每日汇报 {r['now']:%Y-%m-%d}</title><style>{STYLE}</style></head><body><h1>每日汇报 {r['now']:%Y-%m-%d}</h1>"
            f'<p class="d">更新于 {r["now"]:%m-%d %H:%M}</p><div class="t">{top}</div><p>{headline(r)}</p><p class="bad">{e(warning(r))}</p><p class="d">{r["since"]:%m-%d %H:%M} 以后收到的邮件。邮件里的事做完了，在“邮件汇报”对话里说编号；投递要你定的，在“Agent架构说明”对话里回答，说导师几号。</p>{"".join(body)}'
            f'<h2>到现在投过的公司</h2><p class="d">邮箱里一共 {r["total"]} 封申请确认邮件</p><p>{e("、".join(r["companies"])) or "没有"}</p></body></html>')


def notify(text: str) -> None:
    subprocess.run(["osascript", "-e", "on run a", "-e", 'display notification (item 1 of a) with title "求职每日汇报"', "-e", "end run", text],
                   capture_output=True, timeout=30)


def install() -> None:
    """每天 9:00 跑一次；那时电脑睡着，就在醒来以后补。只跑这个文件，不投递。"""
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(exist_ok=True)
    PLIST.write_bytes(plistlib.dumps({
        "Label": AGENT, "ProgramArguments": [sys.executable, "-B", str(HERE / "mail_report.py"), "--daily"], "WorkingDirectory": str(HERE.parent),
        "StartCalendarInterval": {"Hour": 9, "Minute": 0}, "StandardOutPath": str(OUT / "运行记录.log"), "StandardErrorPath": str(OUT / "运行记录.log")}))
    uninstall(keep_file=True)
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)], check=True)


def uninstall(keep_file: bool = False) -> None:
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{AGENT}"], capture_output=True)
    if not keep_file:
        PLIST.unlink(missing_ok=True)


def refresh() -> Path:
    """只重写 最新.html，不读邮箱。不碰 <日期>.md：since_last 靠它的修改时间知道上次读到哪。"""
    with closing(board.Board()) as b, closing(DB(config.DB_PATH)) as adb:
        r = report(adb, b, since_last(date.today()), unread=inbox.job_mailboxes()[1])
        add_mentor(r, b, adb)
    OUT.mkdir(exist_ok=True)
    (OUT / LATEST).write_text(as_html(r, live=True), encoding="utf-8")
    return OUT / LATEST


def run(days: int | None = None, daily: bool = False) -> int:
    today = date.today()
    since = datetime.now() - timedelta(days=days) if days else since_last(today)
    with closing(board.Board()) as b, closing(DB(config.DB_PATH)) as adb:
        boxes, unread = inbox.job_mailboxes()
        if not boxes:
            print("读不到邮箱：没有 Gmail 密码，或 settings.yaml 的 inbox.read_job_mail 没有打开")
            return 1
        inbox.scan(adb, LLM(rps=config.settings()["screening"].get("llm_rps", 1.0)), days=max(days or 0, FIRST_DAYS))
        r = report(adb, b, since, unread=unread)
        add_mentor(r, b, adb, review=daily)
    OUT.mkdir(exist_ok=True)
    page = OUT / f"{today}.html"
    page.write_text(as_html(r), encoding="utf-8")
    (OUT / LATEST).write_text(as_html(r, live=True), encoding="utf-8")
    page.with_suffix(".md").write_text(as_text(r), encoding="utf-8")
    print(headline(r) if daily else as_text(r) + f"\n{page}")  # 每天自动跑的：邮件内容不留在运行记录里
    if daily:
        notify(headline(r) + ("；有一个邮箱还读不到" if unread else ""))
        if any(r[k] for k in (MEET, TODO, DECIDE, SENT, NEWS, CHECK)):
            subprocess.run(["open", str(page)])  # 什么都没有的日子不弹网页
    return 0


def letters() -> int:
    """收新的投递确认信。最近两天没有投过的，或者现在连不上邮箱，就等下一次。"""
    since = (datetime.now() - timedelta(days=2)).isoformat(timespec="seconds")
    with closing(board.Board()) as b, closing(DB(config.DB_PATH)) as adb:
        if not any(r["status_at"] >= since for r in b.rows(board.DONE, board.UNSURE)):
            return 0
        try:
            return inbox.scan_confirmations(adb)
        except (OSError, imaplib.IMAP4.error):
            return 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int)
    ap.add_argument("--done", type=int, nargs="+", metavar="编号")
    for flag in ("--daily", "--refresh", "--letters", "--install", "--uninstall"):
        ap.add_argument(flag, action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%m-%d %H:%M:%S")
    for noisy in ("httpx", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if a.done:
        with closing(DB(config.DB_PATH)) as adb:
            print("\n".join(f"{n}：{'记下了，不再提醒' if inbox.mark(adb, n) else '没有这个编号'}" for n in a.done))
        refresh()
    elif a.refresh:
        print(refresh())
    elif a.letters:
        if n := letters():
            print(f"{datetime.now():%m-%d %H:%M:%S} 新收到 {n} 封投递确认信")
    elif a.install or a.uninstall:
        install() if a.install else uninstall()
        print("每天 9:00 自动汇报：" + ("已打开" if a.install else "已取消"))
    else:
        try:
            sys.exit(run(a.days, a.daily))
        except Exception as e:  # noqa: BLE001  定时跑的时候没人看着，出错也要让本人知道
            if a.daily:
                notify(f"今天的邮件没读成：{type(e).__name__}")
            raise


if __name__ == "__main__":
    main()
