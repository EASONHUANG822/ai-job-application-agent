"""等本人点“我是真人”的岗位：六份同时在后台填，填好、核对过、就差他点一下的，窗口一个一个弹到最前面；他点完那个收起来，下一个马上来
（谁先弹由 EasonPilot 的 person.py 排：填好、核对过的才来排，没填好的不占位）。本人说“弹”才运行；一个窗口 5 分钟没人动就停。

    EasonPilot/.venv/bin/python 找岗位/together.py           # 只列出来，不打开任何网站
    EasonPilot/.venv/bin/python 找岗位/together.py go        # 开始，最多 20 家
    EasonPilot/.venv/bin/python 找岗位/together.py go 5 --only successfactors --lanes 1
    EasonPilot/.venv/bin/python 找岗位/together.py stop      # 他说“停”：等他点的那个窗口马上收起来，没交的放回名单；已经点了提交的照样等结果

验证只由本人点，程序不绕过。投递还是走 apply_jobs.py --submit：总核对、每家最多几个、每天上限都照旧。
Jobvite、Lever、Workable 本人点了也过不去，Oracle 是直接拒绝，都不列。没点成的放回原处，下次还在。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
import board  # noqa: E402
import manager  # noqa: E402
from jobagent import site_pace  # noqa: E402
from jobagent.apply import person  # noqa: E402

NEEDS_HIM = re.compile(r"真人|人机验证|安全检查|Verify you are human")
HOPELESS = {"jobvite", "lever", "oracle", "smartrecruiters", "icims", "workable"}  # workable：本人点了也过不去，一份没成过
CLICK = {"bamboohr", "jazzhr"}  # 表里有“我不是机器人”的框，要本人点；Dayforce 没有，自动投，弹了验证的才留给本人
ONE = {"workday", "oracle"}  # 自己定了一家一家来的，几路同时排它只会空等
LANES = 6  # apply_jobs.PLACES["本人点"] 有几路。填一份一分多钟，他点一份二十来秒：六份一起填，才接得上他一个接一个地点
SLOW = 2  # 六路里留两路先填没试填过的（SuccessFactors 一份要几分钟）：试填过的二十来秒就填好，四路够他点；都排在最后，他就要干等
SAME = 4  # 同一个招聘系统同时最多几份：总管计划.yaml 的“网站限速”就是 4，多派的只会占着岗位干等，不如去投别的系统
ORDER = ("bamboohr", "jazzhr", "successfactors", "dayforce", "greenhouse", "ashby", "other", "workday")  # 填得快的在前；Workday 一打开就要点，还要一家一家隔开
AWAY = re.compile(r"\d+ 分钟内没有(完成|过真人|点|做完|输入)")
WHO = "一起点"
BRAKED, FULL = 3, 4  # apply_jobs 的退出码
OFFLINE = "家里的网断了一会儿"  # apply_jobs.OFFLINE
ONLY_THIS = re.compile(f"{manager.SAME}|等你核对")  # 没打开，但不是系统在休息：同一个岗位的另一条正在投；配的简历他还没核对
AGAIN = 5  # 秒：没有位置、网断了，过这么久再试同一份
RESTS = 2  # 刹车以后最多连着歇几次；还没松，多半是攒了 3 份“没确认”或者额度用完了，要人先看


NO_LOGIN = "登录/注册多次没有成功"
UNANSWERED = re.compile("有必填题答不了|等本人答")  # 他还没给答案，再填一遍也停在同一题


def held_back(trial: str | None) -> bool:
    return bool(UNANSWERED.search(trial or "") or board.VETO.search(trial or ""))


def waiting(b: board.Board, plan: dict, only: str = "") -> list[dict]:
    """要本人点一下才投得出去的岗位，填得快的在前，每家不超过上限。"""
    sent, most, out = manager.applied(b), manager.most_per_company(plan), []
    rows = [dict(r) for r in b.rows(board.MANUAL) if NEEDS_HIM.search(r["reason"] or "") and r["ats"] not in HOPELESS]
    rows += [r for r in map(dict, b.rows(board.NEW)) if manager.worth(r, plan)
             and (r["ats"] in CLICK or r["ats"] == "workday" and not manager.let_in(r, plan)) and not held_back(r["trial"])]
    shut = {manager.name_key(r["company"]) for r in b.rows(board.MANUAL) if NO_LOGIN in (r["reason"] or "")}
    same = manager.same_jobs(b)
    had = manager.taken(b, same) | manager.turned_down(b, same)  # 投过的、正排着的，和核对否决过的（board.py release 写明改了什么才再投），换个链接也不再投
    waits = manager.stuck(b)  # 这家的表上有个坎还在等他答：别的岗位先不去撞
    rows = [r for r in rows if r["status"] == board.MANUAL or manager.rehearsed(r) or not manager.employer(r) & waits]
    rows = [r for r in rows if manager.name_key(r["company"]) not in shut and same(r) not in had]  # 密码不对：再试只会把账号锁住
    # 试填到底过的在前：他坐在电脑前，不要拿停在题上的占他的时间
    rows.sort(key=lambda r: (not manager.rehearsed(r), ORDER.index(r["ats"]) if r["ats"] in ORDER else 6, -manager.value(r)))
    for r in rows:
        if (not only or r["ats"] == only) and manager.already(sent, r) < most and same(r) not in had:
            sent.add(r, manager.already(sent, r))
            had.add(same(r))
            out.append(r)
    return out


def go(jobs: list[dict], run=None, here: bool = True, lanes: int = 1) -> list[str]:
    """lanes 份同时投，返回每家的结果。一个窗口从头到尾没人动，或者他说了停（stop），就放回去并停下；他动过、只是没交成的（网站不收），接着弹下一个。
    here=False：本人不在，弹了验证就跳过、不响铃、不跳窗口。
    同一家公司，同一时间只有一份在投；同一个招聘系统最多几份，看总管计划.yaml 的“网站限速”，多派的只会占着位置干等。"""
    import apply_jobs  # 它要用到 manager，用的时候才读
    began, limits = time.time(), manager.load_plan().get("网站限速") or {}
    run = run or (lambda cmd: subprocess.run(cmd, env={**os.environ, person.SESSION: str(began)} if here else None))
    said, resting, asked = [], set(), set()  # asked：这一轮里已经停在“要他答的题”上的公司，别的岗位多半也是那几道题
    todo, busy, gone, mine, told = list(jobs), [], threading.Event(), threading.Lock(), threading.Event()
    rest = {"end": 0.0, "n": 0}  # 刹车以后歇到什么时候，这是连着第几次（中间打开过一份，从头数）

    def stop() -> bool:
        """不再弹了。看记号，不只看这几路的结果：他说“停”的时候，刚好交完的那一路不能再去开一份新的。"""
        if here and not gone.is_set() and person.away_since(began):
            enough("你说了停，或者窗口里没人点")
        return gone.is_set()

    def enough(why: str) -> None:
        if not gone.is_set():
            gone.set()
            print(f"{why}，先停下。回来了再说“弹”。", flush=True)

    def most(r: dict) -> int:
        return 1 if r["ats"] in ONE else min(SAME, (limits.get(site_pace.system(r["url"])) or {}).get("同时开几个") or SAME)

    def take() -> dict | None:
        """下一个能投的，没有就是 None。剩下的都在等别的几路，或者位置都被占着：过一会儿再看。"""
        while not stop():
            with mine:
                if not todo and not busy:
                    return None  # 都投完了，不用等位置
            if time.time() < rest["end"]:
                time.sleep(min(1, AGAIN))
                continue
            if not apply_jobs.room("本人点" if here else "没人看"):
                full()
                time.sleep(AGAIN)
                continue
            with mine:
                todo[:] = [r for r in todo if r["ats"] not in resting and manager.name_key(r["company"]) not in asked]
                here_now = set().union(*(manager.employer(r) for r in busy))  # 名字不同、招聘页相同的，投递时也是一份投完才领下一份（one_at_a_time）：不占着这一路干等
                systems = Counter(r["ats"] for r in busy)
                slow_first = lanes >= SLOW + 3 and sum(not manager.rehearsed(r) for r in busy) < SLOW
                for r in sorted(todo, key=manager.rehearsed) if slow_first else todo:
                    if not manager.employer(r) & here_now and systems[r["ats"]] < most(r):
                        todo.remove(r), busy.append(r)
                        return r
                if not todo and not busy:
                    return None
            time.sleep(0.5)
        return None

    def full() -> None:
        if not told.is_set():
            told.set()
            print("位置都占着，等空出来再接着弹，不跳过", flush=True)

    def braked() -> None:
        """连着几份没投成：和自动投一样歇 REST 分钟，再接着。到 19:36：歇一次还没松，就当成“在休息”，把 ClearCompany、
        SuccessFactors、Ashby、Avature 一个个跳过去了，12 份一份没弹。"""
        with mine:
            if time.time() < rest["end"]:
                return  # 别的一路已经叫大家歇了
            rest["n"] += 1
            if last := rest["n"] > RESTS:
                why = f"歇了 {RESTS} 次刹车还没松（原因看上面“停下，不接着投”那一行）"
            else:
                rest["end"] = time.time() + manager.REST * 60
        if last:
            enough(why)
        else:
            print(f"歇 {manager.REST} 分钟再接着投", flush=True)

    def one(r: dict) -> bool:
        """False：没有轮到它（没有位置、网断了、刹车），等一会儿再试这一份。"""
        with closing(board.Board()) as b:
            if held_back((b.get(r["id"]) or {"trial": ""})["trial"]) or b.vetoed(r["id"]):
                return True  # 名单是开头列的，后来才知道有题要他答，或者被总核对否决了
            if not b.move(r["id"], board.QUEUED, WHO, "本人在，开窗口投" if here else "接着投", only_from=(r["status"],)):
                return True
        cmd = [sys.executable, str(HERE / "apply_jobs.py"), "--submit", *(["--headed"] if here else ["--chrome", r["ats"]]), "--id", r["id"]]
        code = getattr(run(cmd), "returncode", 0)
        with closing(board.Board()) as b:
            now = b.get(r["id"])
            if now["status"] != board.QUEUED:
                rest["n"] = 0
            if code == BRAKED:
                braked()
            if UNANSWERED.search(now["trial"] or "") and now["status"] == board.NEW or NO_LOGIN in (now["reason"] or ""):
                asked.add(manager.name_key(r["company"]))
            if now["status"] == board.QUEUED:  # 没打开
                b.move(r["id"], r["status"], WHO, r["reason"], only_from=(board.QUEUED,))
                if code in (FULL, BRAKED) or OFFLINE in (now["reason"] or ""):
                    if code == FULL:
                        full()
                    return False
                if ONLY_THIS.search(now["reason"] or ""):
                    return True
                resting.add(r["ats"])
                print(f"{r['company']} — {r['title']}：没打开，{r['ats']} 在休息，它的先不弹", flush=True)
                return True
            told.clear()  # 又有位置了；下次再满，再说一声
            said.append(f"{r['company']} — {r['title']}：{now['status']} {(now['reason'] or now['trial'] or '')[:80]}".strip())
            print(said[-1], flush=True)
            if here and AWAY.search(f"{now['reason']} {now['trial']}") and now["status"] != board.DONE:
                enough("窗口里没人点")
            return True

    def lane() -> None:
        while (r := take()) is not None:
            done = True
            try:
                done = one(r)
            except Exception as e:  # noqa: BLE001 - 一份出错，别的几路和下一份照常
                print(f"{r['company']} — {r['title']}：程序出错：{e}", flush=True)
            finally:
                with mine:
                    busy.remove(r)
                    if not done:
                        todo.insert(0, r)
            if not done:
                time.sleep(AGAIN)

    others = [threading.Thread(target=lane, daemon=True) for _ in range(max(1, min(lanes, len(jobs))) - 1)]
    for t in others:
        t.start()
    lane()
    for t in others:
        t.join()
    return said


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", choices=("list", "go", "stop"), default="list")
    ap.add_argument("n", nargs="?", type=int, default=20)
    ap.add_argument("--only", default="", help="只要一个招聘系统的")
    ap.add_argument("--lanes", type=int, default=LANES, help=f"几份同时填（默认 {LANES}），弹还是一个一个弹")
    a = ap.parse_args()
    if a.what == "stop":
        person.nobody_came()
        print("停了：等着点的窗口收起来，没交的放回名单；已经点了提交的照样等结果")
        return
    with closing(board.Board()) as b:
        jobs = waiting(b, manager.load_plan(), a.only)
    if a.what == "list":
        for ats, n in Counter(r["ats"] for r in jobs).most_common():
            print(f"{ats} {n} 个：" + "、".join(dict.fromkeys(r["company"] for r in jobs if r["ats"] == ats)))
        print(f"一共 {len(jobs)} 个")
        return
    go(jobs[:a.n], lanes=min(a.lanes, LANES))


if __name__ == "__main__":
    main()
