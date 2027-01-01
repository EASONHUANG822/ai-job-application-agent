"""一直自动投，跟着 Claude 额度走。

launchd 任务 com.jobagent.rounds 每 20 秒运行一次 tick。额度一重置就接着投；两次重置之间也不闲着（between）：每小时找一次新岗位，
有能投的马上投，哪一路空着就补上哪一路，互不等。两道核对、刹车、每天上限都照旧。Workday 那一路一家接一家，网站要安全检查就歇着，不绕过。

    EasonPilot/.venv/bin/python 找岗位/rounds.py status    # 下一轮几点
    EasonPilot/.venv/bin/python 找岗位/rounds.py off / on  # 先停 / 接着
    EasonPilot/.venv/bin/python 找岗位/rounds.py more      # 额度还有剩、又有新岗位，再投一轮
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
STATE, LOG = HERE / "自动开始.json", HERE / "自动开始.log"
MARK = HERE.parent / "EasonPilot" / "data" / "llm_no_credit"
MAIN = ("greenhouse,ashby,oracle,successfactors,paylocity,breezy,paycor,avature,cornerstone,pinpoint,teamtailor,applicantpro,clearcompany,dayforce,taleo,crelate,phenom", "--chrome", "ashby", "dayforce")  # 投成过的系统，和 manager.TESTED 一样
AFTER = 60  # 重置后多等几秒
RETRY = 30 * 60  # 问不到重置时间时，过多久再试
SAME = 5 * 60  # 能投的还是同样那几个时，多久再叫一次投递程序
TOP = 60  # 几路都开着时，多久看一次有没有新的能排上（挑一遍约 2 秒）
LETTERS = 5 * 60  # 多久收一次投递确认信
LOOK = 60 * 60  # 两轮之间，多久找一次新岗位
SHORT = 30 * 60  # 马上能投的不到“低于多少个就去找”（200）时，隔这么久又找一遍，找到够为止
DRY, DAY = 10 * 3600, 24 * 3600  # 一直不够、连着这么久一个新的都没找到，就停一天再找


def load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(**new) -> None:
    part = STATE.with_suffix(".new")
    part.write_text(json.dumps(load() | new, ensure_ascii=False), encoding="utf-8")
    os.replace(part, STATE)


def say(*a) -> None:
    with LOG.open("a", encoding="utf-8") as f:
        print(f"{datetime.now():%m-%d %H:%M:%S}", *a, file=f, flush=True)


def limits(lines) -> tuple[bool, float]:
    """（现在能不能用，几点重置）。读 claude -p 自己报的额度；没报就是 0。"""
    ok, reset = False, 0.0
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") == "rate_limit_event":
            info = d.get("rate_limit_info") or {}
            reset = float(info.get("resetsAt") or 0)
        elif d.get("type") == "result":
            ok = not d.get("is_error")
    return ok, reset


def ask() -> tuple[bool, float]:
    exe = next((str(p) for p in (Path.home() / ".local/bin/claude", Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude")) if p.exists()), "claude")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
    with tempfile.TemporaryDirectory() as empty:
        try:
            p = subprocess.run([exe, "-p", "--model", "claude-haiku-4-5", "--output-format", "stream-json", "--verbose", "--no-session-persistence", "Reply with: ok"],
                               cwd=empty, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            say("问不到额度：", type(e).__name__)
            return False, 0.0
    return limits(p.stdout.splitlines())


def tick(now: float | None = None) -> str:
    s, now = load(), now or time.time()
    if s.get("off"):
        return look(now) if s.get("look") else "没到时间"  # 投递停着，找岗位照旧
    if now < s.get("next", 0):
        return between(now) or "没到时间"
    ok, reset = ask()
    save(next=reset + AFTER if reset > now else now + RETRY)
    if s.get("probe"):  # 只试一下定时任务能不能用 Claude，不投
        save(probe=False, next=s["next_after_probe"])
        say("试过了，能用" if ok else "试过了，用不了", datetime.fromtimestamp(reset) if reset else "没报重置时间")
        return "只试"
    if not ok:
        say("Claude 还用不了，下次再看：", f"{datetime.fromtimestamp(load()['next']):%m-%d %H:%M}")
        return "用不了"
    MARK.unlink(missing_ok=True)  # 上一轮用完时留的记号；额度回来了
    say("开始一轮；下一轮", f"{datetime.fromtimestamp(load()['next']):%m-%d %H:%M}")
    save(round=load()["next"])
    return both()


def supply() -> tuple[int, int, float]:
    """（马上能投的几个，至少要有几个，最近一次找到能用的新岗位是什么时候）。"""
    import board
    import manager
    with closing(board.Board()) as b:
        got = max((r["found_at"] for r in b.rows() if r["status"] not in (board.DROPPED, board.CLOSED) and r["jd"] and r["found_at"]), default="")
        return manager.ready(b), board.low_water(), datetime.fromisoformat(got).timestamp() if got else 0


def look(now: float) -> str:
    """找新岗位、配好简历，不投。马上能投的够 200 个，一小时找一次；不够就半小时一次，一直找。连着 10 小时一个都没找到，停一天。"""
    s = load()
    if MARK.exists() or now < s.get("look_rest", 0) or now - s.get("looked", 0) < SHORT:
        return "没到时间"
    have, want, found = supply()
    if have >= want:
        save(short_since=0)
        if now - s.get("looked", 0) < LOOK:
            return "没到时间"
    else:
        since = s.get("short_since") or now
        if now - max(since, found) >= DRY:
            save(look_rest=now + DAY, short_since=0)
            say(f"马上能投的只有 {have} 个，连着 {DRY // 3600} 小时没找到新的，停一天再找，到", f"{datetime.fromtimestamp(now + DAY):%m-%d %H:%M}")
            return "停一天"
        save(short_since=since)
    save(looked=now)
    program("manager.py", "refill", start_new_session=True)
    return "去找岗位"


def between(now: float) -> str:
    """两轮之间也不闲着：每小时找一次新岗位；MAIN 里的系统有能投的马上投，不等下一轮；Workday 那一路空着就叫它看一眼。核对、刹车、每天上限照旧。
    那天到中午有 7.8 小时投递程序空着，新岗位要等下一轮才投。"""
    import apply_jobs
    import board
    import manager
    if MARK.exists():
        return ""  # Claude 额度用完了，等重置
    look(now)
    if now >= load().get("workday_after", 0) and now - load().get("workday_at", 0) >= SAME and not manager.busy(apply_jobs.PLACES["Workday"][0]):
        start_workday(now)
    systems = set(MAIN[0].split(","))
    with closing(board.Board()) as b:
        manager.after_maintenance(b)
        plan = manager.load_plan()
        if manager.auto_block(b, plan) or b.submitted_today() >= plan["每天投几个"]:
            return ""
        if all(map(manager.busy, apply_jobs.PLACES["投递"])):
            # 几路都开着，可能只是在等 Dayforce 歇完：这时候放回来、找来的没人去排，一等就是一刻钟。先排上，等着的那几路两秒内就会拿走
            if now - load().get("topped_at", 0) >= TOP:
                save(topped_at=now)
                if n := manager.top_up(b, plan, only=tuple(systems)):
                    say(f"几路都开着，又排上 {n} 个")
            return ""
        ready = [r for r in b.rows(board.QUEUED) if r["ats"] in systems and not waiting(r)]
        ready += [r for r in manager.pick(b, plan, manager.room(b, plan), trial="go") if r["ats"] in systems]
    same = sorted(r["id"] for r in ready)
    if not ready or (set(same) <= set(load().get("sent_for") or []) and now - load().get("sent_at", 0) < SAME):
        return ""  # 还是刚才那几个：投递程序自己没拿，隔几分钟再叫，不用每 20 秒叫一次
    save(sent_for=same, sent_at=now)
    say(f"有 {len(ready)} 个能投的，现在就投：", "、".join(r["company"] for r in ready[:8]))
    program("manager.py", "auto", "--only-ats", *MAIN, start_new_session=True)
    return "接着投"


def waiting(r) -> str:
    """排着、但现在还不能投的（等本人核对简历、网站在休息），和为什么。"""
    import apply_jobs
    with closing(apply_jobs.DB(apply_jobs.config.DB_PATH)) as adb:
        return apply_jobs.wait_for(adb, r)


def both() -> str:
    """两边一起开始，不等它们投完：收确认信、补上空着的那一路，都靠每 20 秒一次的 tick。"""
    program("manager.py", "auto", "--only-ats", *MAIN, start_new_session=True)
    start_workday(time.time())
    return "投了一轮"


def program(name: str, *args: str, **how) -> subprocess.Popen:
    with LOG.open("a", encoding="utf-8") as f:
        return subprocess.Popen(["/usr/bin/caffeinate", "-i", "-s", sys.executable, "-B", str(HERE / name), *args], cwd=HERE.parent, stdin=subprocess.DEVNULL, stdout=f, stderr=f, **how)


def letters() -> None:
    """收新的投递确认信。只在本机认，不用大模型。"""
    program("mail_report.py", "--letters", start_new_session=True)


def keep_room() -> None:
    """作战室的网页断了就重开。开着就什么也不做。"""
    program("company.py", "open", "--quiet", start_new_session=True)


def start_workday(now: float) -> None:
    save(workday_at=now)
    program("rounds.py", "workday", start_new_session=True)


def system(url: str) -> str:
    """哪个招聘系统；认不出来的，一家公司的网站算一个。"""
    import mentor
    name = mentor.vendor(url)
    return urlsplit(url).hostname or name if name == "公司自己的网站" else name


def cleared() -> None:
    """总管计划.yaml 的“放行的岗位”：刚打通、质检放行了的招聘系统，一家一家投，照名单的先后。
    同一个系统有一家没投成，这一轮就不再投它的别家：点提交以后那一步，要等第一家投出去才知道对不对。
    这个系统投成过的不受这条限制：某公司只是薪资那一格没填好，Paylocity 的别家照投。"""
    import board
    import manager
    bad: set[str] = set()
    for jid in manager.load_plan().get("放行的岗位") or []:
        with closing(board.Board()) as b:
            r, plan = b.get(jid), manager.load_plan()
            if r is None or r["status"] not in (board.NEW, board.QUEUED) or system(r["url"]) in bad:
                continue
            if why := manager.auto_block(b, plan):
                return say("放行的岗位先不投：", why)
            if manager.room(b, plan) <= 0 or (r["status"] == board.NEW and not manager.queue(b, [jid], who=manager.AUTO, cleared=True)[0]):
                continue
        say("放行的岗位：", r["company"])
        program("apply_jobs.py", "--submit", "--id", jid).wait()
        with closing(board.Board()) as b:
            if b.get(jid)["status"] != board.DONE and not any(system(x["url"]) == system(r["url"]) for x in b.rows(board.DONE)):
                bad.add(system(r["url"]))
                say(f"{r['company']} 没投成，这一轮不再投 {system(r['url'])} 的别家")


def workday() -> str:
    """Workday 那一路：一家接一家，投完为止，没投成的放一边、投下一家。
    网站要安全检查（整个 Workday 都先不去了）、点了提交却没看到确认、连着 BRAKE 家出错：歇半小时再来。"""
    import apply_jobs
    import board
    import manager
    with (HERE / "投递-workday.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "上一轮的还在投"
        cleared()
        tried, bad = set(), 0
        while not MARK.exists():
            with closing(board.Board()) as b:
                plan = manager.load_plan()
                job = next((dict(r) for r in [*(q for q in b.rows(board.QUEUED) if manager.let_in(dict(q), plan)), *manager.pick(b, plan, 999, trial="go")] if r["ats"] == "workday" and r["id"] not in tried), None)  # 已经排着的先投；进不去的机房是弹窗口那一路排的，这里没有窗口，去了只会被拦、整个 Workday 停两小时
                # 已经排着的，名额早就算过了：名额满了只是不再排新的
                if manager.auto_block(b, plan) or not job \
                        or job["status"] != board.QUEUED and (manager.room(b, plan) <= 0 or not manager.queue(b, [job["id"]], who=manager.AUTO)[0]):
                    return "投完" if tried else "没有能投的"
            tried.add(job["id"])
            say("Workday：投", job["company"])
            program("apply_jobs.py", "--submit", "--only-ats", "workday", "--id", job["id"]).wait()
            with closing(board.Board()) as b:
                r = dict(b.get(job["id"]))
                now, twin = r["status"], manager.SAME in (r.get("reason") or "") or (r.get("reason") or "").startswith(apply_jobs.OFFLINE)  # 同一个岗位的另一条正在投，或者家里断了网，这条接着排：不是网站要歇
                bad = 0 if now == board.DONE else bad + (now == board.FAILED and not manager.closed_as_written(r, r.get("status_at")))  # 停在提交前、等本人答题的不算出错
                if (now not in (board.QUEUED, board.UNSURE) or now == board.QUEUED and twin) and bad < manager.BRAKE:
                    continue
                for r in b.rows(board.QUEUED):  # 别占着今天的名额：排着 11 个投不出去的 Workday，把能投的 Greenhouse 挡住了
                    if r["ats"] == "workday" and manager.let_in(dict(r), plan):
                        b.move(r["id"], board.NEW, manager.AUTO, "Workday 先歇一会儿，再排", only_from=(board.QUEUED,))
            save(workday_after=time.time() + RETRY)
            say(f"Workday：{job['company']} {now}，歇到 {datetime.fromtimestamp(time.time() + RETRY):%H:%M} 再投")
            return "歇一会儿"
        return "额度用完了"


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "tick":
        if time.time() - load().get("letters", 0) >= LETTERS - 5:  # 每 20 秒醒一次是为了一有岗位就投，收信、看网页不用这么勤
            save(letters=time.time())
            letters(), keep_room()
        tick()
    elif cmd == "workday":
        workday()
    elif cmd == "more":  # 这一轮投完了、额度还有剩、又找到了新岗位：接着投，下一轮几点不变
        say("额度还有剩，加投一轮")
        both()
    elif cmd in ("on", "off", "look"):  # look：只找岗位，不投
        save(off=cmd != "on", look=cmd == "look")
    s = load()
    if cmd not in ("tick", "workday"):
        print("只找岗位，不投" if s.get("off") and s.get("look") else "停着" if s.get("off") else f"下一轮：{datetime.fromtimestamp(s['next']):%m-%d %H:%M}" if s.get("next") else "还没排")


if __name__ == "__main__":
    main()
