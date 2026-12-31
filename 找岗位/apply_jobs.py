"""投递 agent：从岗位总表领取“待投”的岗位，用 EasonPilot 填表投递，把结果写回总表。

    cd ~/job-agent
    EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --trial            # 试填：填到提交前停下，状态仍是 待投
    EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --submit           # 真的提交，投完所有 待投（有每日上限）
    EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --submit --headed  # 开着窗口投，出现图片类人机验证时由本人完成
    EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --submit --watch   # 一直开着，总表里一有 待投 就去投
    EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --submit --only-ats greenhouse   # 只领这些招聘系统的。可以同时开两个投递，各领各的
    EasonPilot/.venv/bin/python 找岗位/apply_jobs.py --submit --chrome ashby   # Ashby 用普通 Chrome 窗口投，没人看着：弹了人机验证就跳过，不响铃

试填和投递是两条路，各用各的锁（试填.lock；投递.lock 到 投递-4.lock，前三个投别的网站，第四个只投 Workday）和浏览器资料夹，互相不等。每日上限、刹车几个投递共用。同一个岗位、同一家公司、同一个 Workday 站点，
同一时间只有一边在用（EasonPilot 的 shared.hold）；同一个招聘系统合计限速（site_pace，数字在 总管计划.yaml 的“网站限速”）。
边试填边投用 manager.py run。

只投 待投 里的岗位（由大总管放进来：试填通过的，或本人点名的），自己不挑。点提交之前先过总核对 agent（final_check.py），有问题就不提交，记为 需手动投。
Greenhouse 发到邮箱的验证码（包括写着“确认你是真人”的）自动从 Gmail 读取并填上。投递成功 = 看到了网站的确认页面；点了提交但没看到确认的记为 没确认，
不会自动再投，免得重复。遇到图片类人机验证（CAPTCHA）、登录或答不了的必填题就停下，记为 需手动投。
"""
from __future__ import annotations

import argparse
import fcntl
import logging
import re
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "EasonPilot" / "src"))
from jobagent import config, history, pipeline, report, resume_match, shared, site_pace  # noqa: E402
from jobagent.apply import answers, runner  # noqa: E402
from jobagent.apply import timing  # noqa: E402
from jobagent.db import DB  # noqa: E402

import board  # noqa: E402
import clerk  # noqa: E402
import final_check  # noqa: E402
import tag  # noqa: E402

timing.sink = clerk.note  # 每一步花了多久，交给书记员；记不下来也不影响投递

WHO = "投递 agent"
TRIAL_OK = "试填完成，没有提交"
# EasonPilot 的投递结果 → 总表的状态
RESULT = {"submitted": board.DONE, "unconfirmed": board.UNSURE, runner.SUBMITTING: board.UNSURE,
          "failed": board.FAILED, "skip": board.FAILED, "blocked": board.MANUAL}


# 锁的名字，几把就是能同时跑几个。Workday 单独一路，它慢，不占别的网站那三路
PLACES = {"投递": ("投递", "投递-2", "投递-3"), "Workday": ("投递-4",), "本人点": tuple(f"投递-{n}" for n in range(5, 11)), "没人看": ("投递-11", "投递-12"), "试填": ("试填",)}  # 本人在时弹的窗口另有六路，不占自动投的：六份同时在后台填，填好的一个一个弹
# “没人看”是点名、用普通 Chrome 投的（--chrome --id，多半是 Workday）。以前和“本人点”挤在一起，占掉两路，他坐在电脑前就要多等


def newest_code() -> float:
    """投递用到的程序最后一次改动的时间。"""
    return max((p.stat().st_mtime for d in (HERE, config.ROOT / "src" / "jobagent") for p in d.rglob("*") if p.suffix in {".py", ".js"} and not p.name.startswith("test_")), default=0.0)


STARTED = newest_code()


def plan() -> dict:
    path = HERE / "总管计划.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}


def site_limits() -> None:
    """总管计划.yaml 的“网站限速”和“先停的系统”告诉 EasonPilot。每次开始投、开始一批试填时读一次。"""
    p = plan()
    site_pace.configure({"" if name == "其他" else name: site_pace.Limit(x["同时开几个"], x["两家之间隔几秒"], x["遇到安全检查停几分钟"] * 60, x.get("头一次弹停几分钟", 0) * 60)
                         for name, x in (p.get("网站限速") or {}).items()})
    for ats, until in (p.get("先停的系统") or {}).items():
        if ats == "workday" and (left := (datetime.fromisoformat(str(until)) - datetime.now()).total_seconds()) > 0:
            site_pace.rest("https://x.myworkdayjobs.com", "总管计划.yaml 写了先停", left)


def rest_after_one(url: str) -> float:
    """这个网站每投完一份要歇几分钟（总管计划.yaml 的“投完一份歇几分钟”），没写是 0。用“歇”，不用“两家之间隔几秒”：隔得久，投递线会抱着那份干等；歇着的，它跳过去投别的。
    歇过以后第一份投成，16 分钟后第二份就弹真人检查。"""
    return float(((plan().get("网站限速") or {}).get(site_pace.system(url)) or {}).get("投完一份歇几分钟") or 0)


LOCKS = HERE  # 测试换成临时文件夹：真的在试填时，测试不该碰到它的锁


@contextmanager
def alone(name: str, busy: str):
    """投递同时最多跑三个，另有一路专门投 Workday，试填一个。程序退出时锁自动放开。没有位置：退出码 FULL，什么也没动，叫它的程序过一会儿再来。"""
    for place in PLACES[name]:
        with (LOCKS / f"{place}.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            yield
            return
    print(busy, file=sys.stderr, flush=True)
    full = SystemExit(busy)
    full.code = FULL
    raise full


def room(name: str) -> bool:
    """现在还有没有位置。只看一眼，不占。"""
    for place in PLACES[name]:
        with (LOCKS / f"{place}.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                continue
    return False


BRAKED = 3  # 因为刹车停下时的退出码
FULL = 4  # 位置满了、没有开始时的退出码。以前和别的出错一样是 1，together.py 分不出来，当成“这个系统在休息”，把它剩下的全跳过了
HELD_BACK = "否决过没有打开"  # 核对否决过的，在总入口拦下；不算“没填完”
SITE_DOWN = "网站在维护"  # ats_oracle、runner._site_was_down 写的；manager.after_maintenance 过几个小时放回去
UNFINISHED = 6  # 连着这么多份都没填完，就停
ONLY_PERSON = re.compile("人机验证|本人|我是真人|手动投|激活|网站拒绝|在线测评|"  # 停下的原因里有这些的，改程序也没用
                         # 没有推荐人，必须填的投不了，不再问；声明里顺带一句“reference requests”的不算
                         r"要一位推荐人|(?i:\b(list|provide|give|enter)\b[^.;：；]{0,40}\breferences\b|\breference #\d)")
# 总核对说岗位条件不符（要公民、常住本地、驾照）的：表填到底了，不是程序的毛病，不算“连着没填完”。总核对一句一条，用“；”隔开，
# 每一条都是条件不符才算：夹着一条填错的，照旧算。“硬性条件不符合：”是 final_check.check_page 自己写的，别的是大模型写的话，有填错的意思就不算
_VERDICT = re.compile(r"(?:没填完，没有提交：)?(?:总核对 agent 发现问题，没有提交：)+")
_UNFIT = re.compile(r"硬性|(要求|条件|资格)不符|时间(明显)?不符|(明显|明确)?不(符合|满足)[^，。；]{0,20}(要求|条件|资格)|(明显|明确|，)不(符合|满足)(?=[。（；]|$)")
_MISFILLED = re.compile(r"既定规则|填成|填的是|选成|选了|应(填|改|选|为|补)|需补|缺|漏|未(上传|勾选|包含|填)|没有(上传|勾选|填)|矛盾|留空|空白|与事实|与实际|答非所问")
NO_CREDIT = re.compile(r"API 限流|hit your \S+ limit|Claude 现在用不了")
NET_DOWN = re.compile(r"ERR_(NAME_NOT_RESOLVED|INTERNET_DISCONNECTED|ADDRESS_UNREACHABLE|NETWORK_CHANGED|CERT_AUTHORITY_INVALID)")
OFFLINE = "家里的网断了一会儿"  # 不是岗位的毛病：原样放回去。断了七分钟，五个岗位被记成“没填完”“需手动投”
IS_WORKDAY = "myworkdayjobs.com"  # 弹了整页检查：头一次停 30 分钟，恢复后一小时内又弹停两小时
REFUSED = re.compile("网站拒绝|选图片")  # 网站不让程序进：这个招聘系统先停（总管计划.yaml 的“遇到安全检查停几分钟”），不一家家去试


def online() -> bool:
    """电脑现在上不上得了网：问一声大模型的网站，回什么都算通。证书不对也算断：路由器断网时会用自己的页面顶替所有网站。"""
    try:
        requests.head("https://api.anthropic.com", timeout=8)
    except requests.RequestException:
        return False
    return True


def wait_online(most: int = 1800, every: int = 15) -> str | None:
    """断网的时候不领岗位，等网好了再接着投；最多等半小时。一直通着：什么也不返回；断过：“好了”或“还断着”。"""
    if online():
        return None
    logging.warning("网断了，先不领新岗位，等网好了接着投")
    end = time.time() + most
    while time.time() < end:
        time.sleep(every)
        if online():
            logging.info("网好了，接着投")
            return "好了"
    return "还断着"


def last_attempt(adb: DB) -> int:
    """投递记录现在到第几条。认“这一次”用它，不用钟点：钟会被拨回去。"""
    return adb.conn.execute("SELECT COALESCE(MAX(id), 0) FROM attempts").fetchone()[0]


def net_went_down(b: board.Board, adb: DB, jid: str, out, since: int) -> bool:
    """这份停下是不是因为断网。点过提交的不算（since 以后有记录）；同一个岗位一天只这样放回两次：网站自己没了，也会说“找不到网址”。
    点了“下一页”、新的一页一直没出来的也不算：有的网站最后一个按钮就叫“下一页”，点完就交了，没有点过提交的记录。"""
    if out.turned or re.search("提交后|点了提交|已经提交", out.reason) or adb.conn.execute(
            "SELECT 1 FROM attempts WHERE job_id = ? AND status IN ('submitting', 'submitted', 'unconfirmed') AND id > ?", (jid, since)).fetchone():
        return False
    if not NET_DOWN.search(out.reason) and online():
        return False
    before = b.conn.execute("SELECT COUNT(*) FROM log WHERE job_id = ? AND instr(reason, ?) > 0 AND at >= ?", (jid, OFFLINE, f"{datetime.now() - timedelta(days=1):%Y-%m-%dT%H:%M:%S}")).fetchone()[0]
    return before < 2


def unfinished(out) -> bool:
    """填的时候就停下了，没有点过提交，改好程序或补上答案还能再投。点过提交的（“提交后”“点了提交”）不算。"""
    return out.status in ("blocked", "failed") and not ONLY_PERSON.search(out.reason) and not re.search("提交后|点了提交|已经提交", out.reason)


def not_for_him(reason: str) -> bool:
    """停下只因为岗位的硬性条件他不满足。"""
    reason = " ".join((reason or "").split())
    if not (m := _VERDICT.match(reason)):
        return False
    said = [x for x in re.split(r"(?<=[。）])；|；(?=硬性条件不符合：)", reason[m.end():]) if x.strip()]
    return bool(said) and all(x.startswith("硬性条件不符合：") or bool(_UNFIT.search(x)) and not _MISFILLED.search(x) for x in said)


def write_back(b: board.Board, jid: str, status: str, reason: str) -> None:
    b.move(jid, RESULT[status], WHO, reason, only_from=(board.APPLYING, board.QUEUED))


def put_back(b: board.Board, jid: str) -> bool:
    """待投里的这个，是投递 agent 看过结果、自己放回来的（断网、额度用完）。看记录，不看总表上的说明：它会被“这个系统要休息到几点”盖掉。"""
    last = b.conn.execute("SELECT who, old, new FROM log WHERE job_id = ? ORDER BY n DESC LIMIT 1", (jid,)).fetchone()
    return last is not None and (last["who"], last["old"], last["new"]) == (WHO, board.APPLYING, board.QUEUED)


def catch_up(b: board.Board, adb: DB) -> None:
    """上次中途断掉的，和绕过总表直接用 EasonPilot 投的：按 EasonPilot 的投递记录把结果补上。"""
    for r in b.rows(board.APPLYING, board.QUEUED, board.NEW):
        a = adb.conn.execute("SELECT * FROM attempts WHERE job_id = ? AND mode = 'submit' ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
        # 投出去过的（或者可能投出去了的）不管多早都要补上；没投成的旧结果不算：改好以后放回 新找到 的，会被它打回去
        sent = a is not None and RESULT.get(a["status"]) in (board.DONE, board.UNSURE)
        fresh = a is not None and (sent if r["status"] == board.NEW else a["at"] >= r["status_at"] and (sent or not put_back(b, r["id"])))  # 没填完、放回 新找到 的，不能再被改成没投成
        if r["status"] == board.APPLYING or (fresh and a["status"] in RESULT):
            if (mine := shared.hold("job-" + r["id"])) is None:
                continue  # 另一个投递正在投它，不是中断
            mine.release()
        if fresh and a["status"] in RESULT:
            if a["status"] != "submitted":
                b.veto(r["id"], a["reason"] or "")
            b.move(r["id"], RESULT[a["status"]], WHO, a["reason"] or "", only_from=(r["status"],))
        elif r["status"] == board.APPLYING:  # 点提交之前 EasonPilot 一定会先记一笔；没有记录就是还没提交
            b.move(r["id"], board.QUEUED, WHO, "上次中断了，还没提交，重新排队", only_from=(board.APPLYING,))


def hand_over(b: board.Board, adb: DB, job) -> None:
    """网上搜到的岗位 EasonPilot 还不认识，先加进去。它的筛选结果不拦：要不要投由本人在总表里定。
    最后更新一次标签，总表上写的简历就是这次要上传的那份。"""
    if adb.get(job["id"]) is None:
        pipeline.add(adb, job["url"], job["company"], job["title"])
    tag.hand_over(b, adb, job["id"])


def resume_hold(adb: DB, jid: str) -> str:
    """这个岗位配的简历本人还没核对（profile.yaml 里 reviewed: false），就先不投。返回原因，没有就是空的。"""
    row = adb.get(jid)
    if row is None or not runner.unreviewed_resume(config.profile(), row):
        return ""
    return f"等你核对「{resume_match.label(row['resume'])}」简历，核对好后会自动投"


def wait_for(adb: DB, r) -> str:
    """待投里的这个现在为什么还不能投：等本人核对简历，或者这个招聘系统正在要人机验证、先停一会儿。空的 = 能投。"""
    return resume_hold(adb, r["id"]) or runner.left_alone(adb.get(r["id"]) or r)


FOR_HIM, HIS = "本人在，开窗口投", timedelta(minutes=2)  # together.py 放进待投时写的；窗口那一路两三秒就来领，过了两分钟还没领，多半是它断了


def one_at_a_time(r) -> shared.Held | None:
    """同一家公司同时只投一份：名字不同、招聘页相同的也算同一家（manager.employer）。runner.claim 只认一模一样的公司名，几家公司 Electronics
    会一起填，后交的那份“以前投过我们公司没有”就答错了。另一份在填：返回 None，先领别家的；程序断了，锁自己会放开。"""
    import manager
    return shared.hold(*sorted(f"employer-{key}" for key in manager.employer(r) if key))


def next_job(b: board.Board, adb: DB, only: str | None, held: set[str], limit: int | None = None, systems: tuple = ()):
    """领下一个能投的，返回（岗位, 占住的公司和网站）。等简历核对的留在 待投，写上原因，不占用这次机会。
    这家公司正在试填或投别的岗位（换了名字的也算）、或这个招聘系统要隔一会儿的，先投别家；只剩这样的就返回（None, True）：等一会儿再来。
    limit：每日上限，另一个投递手上正在投的也算。systems：只领这些招聘系统的，空的 = 都领。"""
    later = False
    for r in b.rows(board.QUEUED):
        if r["id"] in held or (only and r["id"] != only) or (systems and r["ats"] not in systems):
            continue
        if not only and r["reason"] == FOR_HIM and r["status_at"] >= f"{datetime.now() - HIS:%Y-%m-%dT%H:%M:%S}":
            continue  # 正要给本人弹窗口的，自动投别抢：没有窗口，弹了真人检查只能白填一遍，还会让这个系统歇几个小时
        if why := wait_for(adb, r):
            held.add(r["id"])
            b.conn.execute("UPDATE jobs SET reason = ? WHERE id = ? AND status = ?", (why, r["id"], board.QUEUED))
            print(f"先不投 {r['company']} — {r['title']}：{why}")
        elif (firm := one_at_a_time(r)) is None:
            later = True
        elif (mine := runner.claim(adb.get(r["id"]) or r)) is None:
            firm.release()
            later = True
        elif job := b.claim(r["id"], limit):
            return job, shared.Both(firm, mine)
        else:
            firm.release(), mine.release()  # 刚被另一个投递领走，或者加上它手上的已经到上限
            later = True
    return None, later


def accounts_ok() -> bool:
    """用户同意过在 Workday 上注册账号没有（真实提交时 EasonPilot 总是可以登录，这里管的是试填）。"""
    return bool(plan().get("投要注册账号的网站"))


GONE = (board.APPLYING, board.DONE, board.UNSURE, board.BY_HAND)


def untouched(before: dict[str, str]):
    """试填轮到某个岗位时再看一眼：这期间开始投了、投完了的就不试填了。before：开始时的状态。EasonPilot 在别的线程里问。"""
    def still(row) -> bool:
        with closing(board.Board()) as b:
            now = b.get(row["id"])["status"]
        return now != board.APPLYING and (now not in GONE or now == before[row["id"]])
    return still


def sent_twin(b: board.Board, jid: str) -> dict | None:
    import manager  # 它要用到 board，用的时候才读
    return manager.sent_twin(b, jid)


def tell_history(b: board.Board, adb: DB, jid: str) -> None:
    """“以前投过我们公司没有”：除了 EasonPilot 自己的记录，总表里这一家投过的也算。两个名字（总表的、EasonPilot 的）都记上，总核对用的也是这一份。"""
    import manager
    job, row = b.get(jid), adb.get(jid)
    there = manager.sent_there(b, job)
    for name in {job["company"], row["company"] if row else job["company"]}:
        answers.also_sent[history.company_key(name)] = there


def apply_one(b: board.Board, adb: DB, job, mode: str, headed: bool = False, mine=None, chrome: tuple = ()) -> str:
    """投一个，返回结果说明。真的提交时 job 已经领走（投递中），mine 是领的时候占住的公司和网站。
    chrome：这些招聘系统用普通 Chrome 窗口投，没人看着，弹了人机验证就跳过。"""
    notes: list[str] = []  # 总核对的提醒，不拦
    since, opened = last_attempt(adb), False
    if mode == "submit" and (why := b.vetoed(job["id"])):  # 不管从哪条路排进来的，都拦在这里
        out = runner.Outcome("blocked", f"{why}（{HELD_BACK}，还没写明改了什么：board.py release）")
        save_trial(b, job["id"], out)
        b.move(job["id"], board.NEW, WHO, out.reason, only_from=(board.APPLYING,))
        return out.reason
    if mode == "submit" and (twin := sent_twin(b, job["id"])):  # 投过的那条常常公司名或链接不一样；正在投的那条还不知道成不成，这条接着排
        why = f"和 {twin['id']}（{twin['company']}，{twin['status']}）是同一个岗位"
        b.move(job["id"], board.QUEUED if twin["status"] == board.APPLYING else board.DROPPED, WHO, why, only_from=(board.APPLYING,))
        return why
    try:
        hand_over(b, adb, job)
        if mode == "submit" and (why := resume_hold(adb, job["id"])):  # 刚加进 EasonPilot 的，现在才知道配哪份简历
            b.move(job["id"], board.QUEUED, WHO, why, only_from=(board.APPLYING,))
            return why
        tell_history(b, adb, job["id"])
        opened = True
        results = runner.run_apply(adb, mode, ids=[job["id"]], target=1, workers=1, headless=False if headed or job["ats"] in chrome else None, allow_accounts=accounts_ok(),
                                   reviewer=final_check.reviewer(dict(b.get(job["id"])), notes), attended=headed, held={job["id"]: mine} if mine else None,
                                   descriptions={job["id"]: b.get(job["id"])["jd"] or ""}, places={job["id"]: b.get(job["id"])["location"] or ""},
                                   still=None if mode == "submit" else untouched({job["id"]: job["status"]}))
    except runner.AlreadyRunning:
        if mode == "submit":
            b.move(job["id"], board.QUEUED, WHO, "EasonPilot 正在投别的岗位，稍后再投", only_from=(board.APPLYING,))
        raise
    except (Exception, SystemExit) as e:  # EasonPilot 用 SystemExit 报告读不到链接等问题
        logging.exception("投递出错")
        if mode == "submit" and not opened and net_went_down(b, adb, job["id"], out := runner.Outcome("failed", f"程序出错：{e}"), since):
            b.move(job["id"], board.QUEUED, WHO, f"{OFFLINE}，没有提交，网好了再投：{out.reason}"[:300], only_from=(board.APPLYING,))
        elif mode == "submit":
            catch_up_one(b, adb, job["id"], f"程序出错：{e}")
        return f"程序出错：{e}"
    out = next((o for r, o in results if r["id"] == job["id"]), None)
    if out is None and mode != "submit" and not untouched({job["id"]: job["status"]})(job):
        return "没试填：已经在投，或者投过了"
    if out is None:
        out = runner.Outcome("blocked", "EasonPilot 没有投这个岗位（公司在禁用名单里，或浏览器没能打开）")
    if out.status in ("blocked", "failed") and REFUSED.search(out.reason):  # 某公司拒绝了，一分钟后又去了某公司
        site_pace.rest(job["url"], out.reason)
    elif out.wall and IS_WORKDAY in (site_pace.system(out.url or ""), site_pace.system(job["url"])):  # 礼来弹了整页检查，一分钟后又去了某公司：一次就停
        site_pace.rest_after_check("https://x." + IS_WORKDAY, out.reason)
    elif out.reason.startswith("提交时出现人机验证") and site_pace.system(job["url"]) in site_pace.LIMITS:
        site_pace.rest(job["url"], out.reason)
    elif mode == "submit" and out.status in ("submitted", "unconfirmed") and (minutes := rest_after_one(job["url"])):
        site_pace.rest(job["url"], "投完一份，歇一歇再投下一份", minutes * 60)
    if results:
        report_path = runner.write_review(results, mode)
        logging.info("每题答案和截图：%s", report_path)
    save_check(b, job["id"], out, notes)
    b.veto(job["id"], out.reason if out.status != "submitted" else "")
    if out.status in ("failed", "retry") and NO_CREDIT.search(out.reason):  # 额度用完不是这个岗位的毛病：原样放回去，不记成“试填没完成”
        out.status = "held"
    if mode == "submit" and out.status in ("failed", "retry", "blocked") and net_went_down(b, adb, job["id"], out, since):
        out.status, out.reason = "held", f"{OFFLINE}，没有提交，网好了再投：{out.reason}"[:300]
    if out.status == "held":  # 这个招聘系统先停：没有打开过，状态和试填结果都不动
        if mode == "submit":
            b.move(job["id"], board.QUEUED, WHO, out.reason, only_from=(board.APPLYING,))
    elif mode == "submit" and (not job["trial"] or out.reason.startswith(SITE_DOWN)) and unfinished(out):
        # 没试填过、直接投的：没填完就和试填没过一样，放回去等改好，不算只能自己投
        save_trial(b, job["id"], out)
        b.move(job["id"], board.NEW, WHO, f"没填完，没有提交：{out.reason}", only_from=(board.APPLYING,))
    elif mode == "submit":
        write_back(b, job["id"], out.status if out.status in RESULT else "failed", out.reason)
    else:
        save_trial(b, job["id"], out)
    return f"{runner.LABEL.get(out.status, out.status)} {out.reason}"


def save_check(b: board.Board, jid: str, out, notes: list[str]) -> None:
    if verdict := next((a["value"] for a in reversed(out.answers) if a["label"] == runner.REVIEW_LABEL), ""):
        final_check.save(b, jid, final_check.summary([] if verdict == "通过" else [verdict], notes))


def save_trial(b: board.Board, jid: str, out) -> None:
    text = TRIAL_OK if out.status == "dry_run" else f"试填没完成：{out.reason}"
    b.conn.execute("UPDATE jobs SET trial = ? WHERE id = ?", (f"{board.now()[5:16].replace('T', ' ')} {text}", jid))


def rehearse(ids: list[str], workers: int | None = None, accounts: bool = False) -> dict[str, str]:
    """提前批量试填，几个浏览器同时开，绝不提交，也不改状态。返回每个岗位的试填结果。和投递可以同时跑；同时只跑一批试填。
    workers：同时开几个浏览器，默认看 总管计划.yaml 的“同时试填几个”。
    accounts：允许在 Workday 登录或注册账号（总管计划.yaml 的“投要注册账号的网站”）。注册会真的留下账号和一份没提交的草稿。
    每填完一个马上记下来，开着的投递就能接着投它，不用等这一批全部填完。"""
    with alone("试填", "已经有一批在试填了"), closing(board.Board()) as b, closing(DB(config.DB_PATH)) as adb:
        site_limits()
        ready, checks, notes, before = [], {}, {}, {}
        for jid in ids:
            if b.vetoed(jid):
                continue  # 再试一次碰巧通过，就会自动投出去
            before[jid] = b.get(jid)["status"]
            try:
                hand_over(b, adb, b.get(jid))
            except (Exception, SystemExit) as e:  # 一个读不到，不影响别的
                save_trial(b, jid, runner.Outcome("failed", f"程序出错：{e}"))
                continue
            tell_history(b, adb, jid)
            notes[jid] = []
            checks[jid] = final_check.reviewer(dict(b.get(jid)), notes[jid])
            ready.append(jid)
        saved = set()

        def save(row, out) -> None:
            if row["id"] in checks and row["id"] not in saved and out.status != "held":  # 先停的招聘系统：没有打开过，不算试填没过
                saved.add(row["id"])
                save_check(b, row["id"], out, notes[row["id"]])
                b.veto(row["id"], out.reason)
                save_trial(b, row["id"], out)
        if ready:
            results = runner.run_apply(adb, "dry_run", ids=ready, target=len(ready), workers=workers or plan().get("同时试填几个") or 2, allow_accounts=accounts,
                                       reviewer=lambda row, sheet: checks[row["id"]](row, sheet), still=untouched(before), on_result=save,
                                       descriptions={jid: b.get(jid)["jd"] or "" for jid in ready}, places={jid: b.get(jid)["location"] or "" for jid in ready})
            for row, out in results:
                save(row, out)
            if results:
                logging.info("每题答案和截图：%s", runner.write_review(results, "dry_run"))
        b.export()
        return {jid: b.get(jid)["trial"] for jid in ids}


def catch_up_one(b: board.Board, adb: DB, jid: str, reason: str) -> None:
    """出错时：EasonPilot 已经记了结果或“正在点提交”就按它的，否则算没投成。"""
    r = b.get(jid)
    a = adb.conn.execute("SELECT * FROM attempts WHERE job_id = ? AND mode = 'submit' ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    if a is not None and a["at"] >= r["status_at"] and a["status"] in RESULT:
        if a["status"] != "submitted":
            b.veto(jid, a["reason"] or "")
        write_back(b, jid, a["status"], a["reason"] or reason)
    else:
        write_back(b, jid, "failed", reason)


def brake(b: board.Board, start: int, unsure: set[str]) -> str:
    """还要不要接着投。每领一个以前查一次，看的是总表：同时开着两个投递时，一边出事两边都停。
    刚开始也查：两个对话都是一份开一个程序，一边刹车了，另一边再开也不能接着投。人查过原因的，用 --checked 开，
    以前的就不算了：start 是那时总表记录到第几条，unsure 是那时就没确认的。"""
    import manager
    if not b.conn.execute("SELECT 1 FROM log WHERE n > ? AND who = ? AND old = ?", (start, WHO, board.APPLYING)).fetchone():
        return ""
    if len(new := [r["company"] for r in b.rows(board.UNSURE) if r["id"] not in unsure]) >= manager.BRAKE:
        return f"{'、'.join(new)} 点了提交但没看到确认，先查邮箱"
    if manager.no_credit():
        return "大模型现在用不了（余额或用量用完）"
    if (n := manager.bad_streak(b)) >= manager.BRAKE:
        return f"最近连续 {n} 份没投成或没确认，先查原因"
    rows = b.conn.execute("SELECT new, reason FROM log WHERE who = ? AND old = ? AND instr(reason, ?) = 0 AND instr(reason, ?) = 0 AND at >= ? ORDER BY n DESC", (WHO, board.APPLYING, SITE_DOWN, HELD_BACK, f"{datetime.now() - timedelta(minutes=manager.REST):%Y-%m-%dT%H:%M:%S}")).fetchall()
    last = [r for r in rows if not not_for_him(r["reason"])][:UNFINISHED]
    if len(last) == UNFINISHED and all(r["new"] == board.NEW for r in last):
        return f"连续 {UNFINISHED} 份都没填完，多半是程序出了问题，先查原因"
    return ""


def run(mode: str, limit: int, only: str | None = None, headed: bool = False, chrome: tuple = (), systems: tuple = (), stopped: list | None = None, checked: bool = False) -> int:
    """投完（或试填完）现在所有待投的岗位，返回处理了几个。systems：只投这些招聘系统的。因为刹车停下的，原因放进 stopped。
    checked：上次刹车的原因人已经查过了，以前的不算，只看这次新出的。"""
    n, held, asked = 0, set(), None
    config.profile.cache_clear(), config.settings.cache_clear()  # --watch 开着的时候，简历可能刚核对好
    answers.extra_answers.cache_clear()  # 试填完接着投的时候，answers.yaml 可能刚改过
    site_limits()
    with closing(board.Board()) as b, closing(DB(config.DB_PATH)) as adb:
        if mode == "submit":
            catch_up(b, adb)
        start = b.conn.execute("SELECT COALESCE(MAX(n), 0) FROM log").fetchone()[0] if checked else 0
        unsure = {r["id"] for r in b.rows(board.UNSURE)} if checked else set()
        trial_queue = [] if mode == "submit" else [r for r in ([b.get(only)] if only else b.rows(board.QUEUED)) if r]
        while True:
            if mode == "submit":
                if why := brake(b, start, unsure):
                    if stopped is not None:
                        stopped.append(why)
                    print(f"停下，不接着投：{why}。剩下的 {b.counts()[board.QUEUED]} 个留在 待投，查清楚原因，再加 --checked 运行", flush=True)
                    break
                if n and not only and newest_code() > STARTED:  # 毛病 08:20 修好了，08:04 开的三路还在用旧程序，又撞上三次
                    print("程序更新了，这一路投完手上这份，换成新的再接着投", flush=True)
                    break
                if b.submitted_today() >= limit:
                    logging.info("今天已经投了 %d 个，到每日上限了，剩下的明天再投（改上限：--max）", limit)
                    break
                if asked is None or time.monotonic() - asked > 30:  # 等着轮到下一份的时候每两秒转一圈，不用每圈都问
                    if net := wait_online():
                        if net == "还断着":  # 不拿岗位去试；定时程序会再叫
                            logging.warning("网还断着，这一路先收工")
                            break
                        continue  # 等了一阵：刹车、名额、程序新不新，重新看一遍
                    asked = time.monotonic()
                job, mine = next_job(b, adb, only, held, limit, systems)
                if job is None and mine:
                    time.sleep(2)
                    continue
            else:
                job, mine = trial_queue.pop(0) if trial_queue and n < limit else None, None
            if job is None:
                break
            n += 1
            print(f"→ {job['company']} — {job['title']}", flush=True)
            try:
                print("  " + apply_one(b, adb, job, mode, headed, mine, chrome), flush=True)
            finally:
                if mine:
                    mine.release()  # 结果写进总表以后才放开，不然另一个投递会以为这份中断了
            held.add(job["id"])  # 一次运行里每个岗位只试一次
        if n:
            report.write_manual_list(adb)
            print("总表：" + "，".join(f"{s} {c}" for s in board.STATUSES if (c := b.counts()[s])))
        b.export()
        if mode == "submit" and n and board.refill_if_low(b):
            print("能自动投的岗位不多了，已经在后台去找新的")
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    how = ap.add_mutually_exclusive_group(required=True)
    how.add_argument("--trial", action="store_true", help="填到提交前停下，不提交")
    how.add_argument("--submit", action="store_true", help="真的提交")
    ap.add_argument("--id", help="只处理这个岗位")
    ap.add_argument("--only-ats", type=lambda s: tuple(x.strip().lower() for x in s.split(",") if x.strip()), default=(), metavar="ashby,oracle", help="只投这些招聘系统的，用逗号隔开")
    ap.add_argument("--max", type=int, help="一天最多提交多少个（默认看 EasonPilot 的 daily.max_submissions）")
    ap.add_argument("--headed", action="store_true", help="打开浏览器窗口，出现 CAPTCHA 或读不到邮箱验证码时由本人接手")
    ap.add_argument("--chrome", nargs="+", default=[], metavar="招聘系统", help="这些系统（例如 ashby）用普通 Chrome 窗口投，没人看着：弹了人机验证就跳过，不响铃")
    ap.add_argument("--checked", action="store_true", help="上次刹车（没确认、连着没投成）的原因已经查过了，接着投；没查过不要用")
    ap.add_argument("--watch", action="store_true", help="一直运行，每分钟看一次总表")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if a.watch and not a.submit:
        ap.error("--watch 要和 --submit 一起用")
    import manager  # 它要用到这个文件，所以用的时候才读
    limit = manager.only_today(a.max or config.settings()["daily"]["max_submissions"])
    with alone("试填" if a.trial else "Workday" if a.only_ats == ("workday",) else "本人点" if a.headed and a.id else "没人看" if a.chrome and a.id else "投递", "投递已经开满了" if a.submit else "已经有一批在试填了"):
        while True:
            stopped: list[str] = []
            try:
                if not run("submit" if a.submit else "dry_run", limit, a.id, a.headed, tuple(a.chrome), a.only_ats, stopped, a.checked) and not a.watch:
                    print("没有处理任何岗位：总表里没有 待投 的，或者今天到上限了")
            except runner.AlreadyRunning as e:
                print(e)
                if a.id and not a.watch:
                    sys.exit(FULL)
            if stopped:
                sys.exit(BRAKED)  # 一直开着的也停：要人查清楚再开，不能过一分钟自己接着投
            if not a.watch:
                break
            time.sleep(60)


if __name__ == "__main__":
    main()
