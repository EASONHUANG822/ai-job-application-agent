"""大总管和总核对：不联网，不碰真实数据。"""

import os
from pathlib import Path
from types import SimpleNamespace

import apply_jobs
import board
import final_check
import manager
import pytest
from jobagent import config
from jobagent.apply import runner
from jobagent.db import DB
from test_board import b, fake, job  # noqa: F401

PLAN = {**manager.load_plan(), "每天投几个": 3, "分类": [], "实习时间": [], "不投的公司": [], "同一家公司一次最多": 1,
        "同一家公司一共最多": 1, "先停的系统": None, "Workday进得去的机房": None, "投要注册账号的网站": False, "拿不准也投的岗位": [], "备注": []}


def put(b, name, **cols):  # noqa: F811
    jid = job(b, name, cols.pop("status", board.NEW), cols.pop("ats", "greenhouse"))
    cols = {"advice": "建议投", "hard": '{"verdict": "符合", "problems": [], "key": "x"}', **cols}
    b.conn.execute(f"UPDATE jobs SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", (*cols.values(), jid))
    return jid


def test_plan_picks_by_the_rules_and_changes_nothing(b):  # noqa: F811
    old, new = put(b, "old", found_at="2026-12-01"), put(b, "new", found_at="2026-12-20")
    soon = put(b, "soon", found_at="2026-11-01", deadline="2026-12-25")
    past = put(b, "expired", found_at="2026-12-22", deadline="2026-12-01")  # 写着的截止过了也挑，排最后：页面还开着就投
    put(b, "ask", advice="先确认", hard='{"verdict": "拿不准", "problems": [], "key": "x"}'), put(b, "no", advice="不建议投"), put(b, "untagged", advice="")
    put(b, "before", applied_before=1), put(b, "wd", ats="workday"), put(b, "hand", ats="icims"), put(b, "gone", status=board.CLOSED), put(b, "stuck", trial="12-22 18:11 试填没完成：有必填题答不了")
    ids = lambda plan, n=9: [r["id"] for r in manager.pick(b, plan, n, "2026-12-23")]  # noqa: E731
    assert ids(PLAN) == [soon, new, old, past] and ids(PLAN, 1) == [soon]
    assert ids({**PLAN, "不投的公司": ["NEW"]}) == [soon, old, past] and ids({**PLAN, "分类": ["量化"]}) == []
    assert len(ids({**PLAN, "投要注册账号的网站": True})) == 5
    b.conn.execute("UPDATE jobs SET company = 'Same' WHERE id IN (?, ?)", (old, new))
    assert ids(PLAN) == [soon, new, past]  # 同一家一次只投一个
    b.conn.execute("UPDATE jobs SET ats = 'other' WHERE id = ?", (new,))
    b.conn.execute("UPDATE jobs SET company = id")
    assert ids(PLAN) == [soon, old, new, past]  # 投成功过的招聘系统排在前面
    assert not b.rows(board.QUEUED)


def test_a_site_that_let_us_in_counts_as_automatic(b, monkeypatch):  # noqa: F811
    # Oracle 每家公司自己定：某公司让程序进，某公司返回 403
    monkeypatch.setattr(board, "_UNSUPPORTED", {"oracle"})
    monkeypatch.setattr(board, "_LET_IN", {"open.fa.ocs.oraclecloud.com"})
    yes, no = (put(b, n, ats="oracle", url=f"https://{n}.fa.ocs.oraclecloud.com/hcmUI/job/1") for n in ("open", "shut"))
    assert [r["id"] for r in manager.pick(b, PLAN, 9, "2026-12-23")] == [yes]
    assert board.how_to_apply("oracle", b.get(yes)["url"]) == "auto" and board.how_to_apply("oracle") == "manual"
    assert board.how_to_apply("oracle", b.get(no)["url"]) == "manual"


def test_queue_takes_only_new_jobs_the_agent_can_send(b):  # noqa: F811
    a, hand, dropped = put(b, "a"), put(b, "hand", ats="icims"), put(b, "x", status=board.DROPPED)
    unread, bad = put(b, "unread", hard=""), put(b, "bad", hard='{"verdict": "不符合", "problems": [{"why": "只收本科生"}]}')
    assert not {unread, bad} & {r["id"] for r in manager.pick(b, PLAN, 9, "2026-12-23")}
    done, not_done = manager.queue(b, [a, a, hand, dropped, "nope", unread, bad])
    assert len(done) == 1 and len(not_done) == 5 and "只收本科生" in not_done[-1] and b.get(hand)["status"] == board.NEW
    assert b.conn.execute("SELECT who FROM log ORDER BY n DESC LIMIT 1").fetchone()[0] == manager.WHO


def test_streak_breaks_on_anything_unclear(b, monkeypatch):  # noqa: F811
    monkeypatch.setattr("panel.running", lambda: [])
    for name, result in (("a", "submitted"), ("b", "unconfirmed"), ("c", "submitted"), ("d", "submitted")):
        job(b, name)
        fake(monkeypatch, {name: result})
        apply_jobs.run("submit", 99, checked=True)
    assert manager.clean_streak(b) == 2 and "连续 2 份" in manager.brief(b, PLAN)


class LLM:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    def json_chat(self, system, user, max_tokens):
        self.asked.append((system, user))
        return self.reply


def sheet(file, **kw):
    return {"url": "https://x", "page_title": "Data Intern", "text": "", "files": [{"label": "Resume", "what": "resume", "file": file}],
            "fields": [{"label": "Why us?", "kind": "textarea", "value": "I love Globex", "required": True}], **kw}


def test_final_check_sees_the_posting_and_blocks_only_definite_mistakes(b):  # noqa: F811
    jid = put(b, "Acme", jd="Must be graduating in 2028")
    adb = DB(config.DB_PATH)
    row = adb.get(jid)
    adb.close()
    name = runner.resolve_file(config.profile(), row, "resume", "").name
    llm = LLM({"stop": ["Why us? 写成了 Globex"], "notes": ["薪资留空"]})
    assert final_check.check(dict(b.get(jid)), row, sheet(name), llm) == (["Why us? 写成了 Globex"], ["薪资留空"])
    assert "graduating in 2028" in llm.asked[0][1] and "I love Globex" in llm.asked[0][1]
    none = LLM({})
    assert "应该是" in final_check.check(dict(b.get(jid)), row, sheet("Other.pdf"), none)[0][0] and not none.asked
    assert final_check.check(dict(b.get(jid)), row, sheet("x", files=[]), none)[0] == ["没有看到上传了简历"]
    with pytest.raises(ValueError):  # 没给结论不算通过
        final_check.check(dict(b.get(jid)), row, sheet(name), none)


def test_blocked_by_the_final_check_goes_back_to_be_fixed(b, monkeypatch):  # noqa: F811
    jid = job(b, "co")

    def run_apply(db, mode, ids=None, reviewer=None, **kw):
        assert callable(reviewer)
        row, qa = db.get(ids[0]), [{"label": runner.REVIEW_LABEL, "kind": "audit", "value": "公司名写错了", "basis": "audit", "error": None}]
        out = runner.Outcome("blocked", "总核对 agent 发现问题，没有提交：公司名写错了", qa, [], "u")
        runner._record(db, row, out, mode)
        return [(row, out)]
    monkeypatch.setattr(runner, "run_apply", run_apply)
    apply_jobs.run("submit", 9)
    r = b.get(jid)
    assert r["status"] == board.NEW and "公司名写错了" in r["trial"] and "有问题：公司名写错了" in r["final_check"] and b.submitted_today() == 0


def test_past_applications_are_checked_from_their_record(b, capsys):  # noqa: F811
    jid = job(b, "co", board.DONE)
    adb = DB(config.DB_PATH)
    qa = [{"label": "Resume", "kind": "file", "value": "resume", "basis": "fact", "error": None, "nth": 0},
          {"label": "City", "kind": "text", "value": "wrong", "basis": "fact", "error": None, "nth": 0},
          {"label": "City", "kind": "text", "value": "right", "basis": "fact", "error": None, "nth": 0}]
    adb.add_attempt(jid, "submit", "submitted", "", qa, [], "u")
    adb.commit()
    llm = LLM({"stop": [], "notes": []})
    assert final_check.past(b, adb, llm=llm) == 0 and "right" in llm.asked[0][1] and "wrong" not in llm.asked[0][1]
    assert b.get(jid)["final_check"].endswith("通过") and b.get(jid)["status"] == board.DONE
    adb.close()


def test_a_statement_sent_along_is_read_again_from_its_file(b, tmp_path, monkeypatch):  # noqa: F811
    """启事要的短文：回头核对时也看得到全文；文件没了就说读不到，不当成没传。"""
    from jobagent.apply import statement
    jid, adb = job(b, "co", board.DONE), DB(config.DB_PATH)
    qa = [{"label": "Import Resume", "kind": "file", "value": "resume", "basis": "fact", "error": None, "nth": 0},
          {"label": "Additional Documents", "kind": "file", "value": "statement", "basis": "启事要求另附的短文", "error": None, "nth": 0}]
    adb.add_attempt(jid, "submit", "submitted", "", qa, [], "u")
    adb.commit()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    path = tmp_path / "cover_letters" / jid / "Alex_Rivera_Statement.docx"
    path.parent.mkdir(parents=True)
    statement.save_docx(path, ["Alex Rivera"], ["I hope to learn how camper feedback is reviewed."])
    llm = LLM({"stop": [], "notes": []})
    assert final_check.past(b, adb, llm=llm) == 0 and "I hope to learn how camper feedback is reviewed." in llm.asked[0][1] and path.name in llm.asked[0][1]
    path.unlink()
    assert final_check.past(b, adb, llm=llm) == 1 and "读不到它的正文" in b.get(jid)["final_check"] and len(llm.asked) == 1
    adb.close()


def test_companies_already_sent_to_are_not_picked_again(b):  # noqa: F811
    put(b, "sent", status=board.DONE), put(b, "maybe", status=board.UNSURE)
    again, maybe, other = put(b, "s2"), put(b, "m2"), put(b, "other")
    b.conn.execute("UPDATE jobs SET company = 'Sent' WHERE id = ?", (again,))
    b.conn.execute("UPDATE jobs SET company = 'maybe' WHERE id = ?", (maybe,))
    b.conn.execute("UPDATE jobs SET title = 'BI Intern' WHERE id IN (?, ?)", (again, maybe))
    assert [r["id"] for r in manager.pick(b, PLAN, 9)] == [other]
    assert len(manager.pick(b, {**PLAN, "同一家公司一共最多": 3}, 9)) == 3


def test_rehearsal_fills_many_and_submits_none(b, monkeypatch, tmp_path):  # noqa: F811
    good, stuck, bad = put(b, "good"), put(b, "stuck"), put(b, "bad")

    def run_apply(db, mode, ids=None, workers=None, reviewer=None, **kw):
        assert mode == "dry_run" and set(ids) == {good, stuck, bad} and callable(reviewer)
        out = {good: runner.Outcome("dry_run", ""), stuck: runner.Outcome("blocked", "有必填题答不了：Any  friends here?；Why?（可在 config/answers.yaml 补充答案后重新排队）"),
               bad: runner.Outcome("blocked", "总核对 agent 发现问题", [{"label": runner.REVIEW_LABEL, "kind": "audit", "value": "学校错了", "basis": "audit", "error": None}])}
        return [(db.get(i), out[i]) for i in ids]
    monkeypatch.setattr(runner, "run_apply", run_apply)
    monkeypatch.setattr(runner, "write_review", lambda *a: "x")
    monkeypatch.setattr(apply_jobs, "HERE", tmp_path)  # 不和正在运行的投递抢锁
    apply_jobs.rehearse([good, stuck, bad])
    assert [r["id"] for r in manager.pick(b, PLAN, 9, trial="ok")] == [good] and not manager.pick(b, PLAN, 9, trial="none")
    assert {b.get(i)["status"] for i in (good, stuck, bad)} == {board.NEW} and b.submitted_today() == 0
    b.conn.execute("UPDATE jobs SET trial = '12-22 试填没完成：有必填题答不了：any friends here?（可在 config/answers.yaml 补充）' WHERE id = ?", (bad,))
    assert [(q, len(who)) for q, who in manager.questions(b)] == [("Any  friends here?", 2), ("Why?", 1)]


def test_auto_runs_without_a_list_but_stops_when_things_go_wrong(b):  # noqa: F811
    off = {**PLAN, "投之前给我看一眼名单": False}
    assert manager.auto_block(b, {**PLAN, "投之前给我看一眼名单": True}) and not manager.auto_block(b, off)
    for k, new in enumerate([board.FAILED] * manager.BRAKE):
        jid = put(b, f"f{k}", status=board.APPLYING)
        assert not manager.auto_block(b, off)
        b.move(jid, new, "投递 agent")
    assert "先查原因" in manager.auto_block(b, off)
    b.move(put(b, "hand", status=board.APPLYING), board.MANUAL, "投递 agent")  # 停在提交前的，不算出错，也不算好了
    assert "先查原因" in manager.auto_block(b, off)
    b.move(put(b, "good", status=board.APPLYING), board.DONE, "投递 agent")
    assert not manager.auto_block(b, off)
    put(b, "u", status=board.UNSURE), put(b, "u2", status=board.UNSURE)
    assert not manager.auto_block(b, off)  # 一两份放一边，别的接着投
    put(b, "u3", status=board.UNSURE)
    assert "没确认" in manager.auto_block(b, off)


@pytest.mark.parametrize("outcomes, sent", [
    (["failed"] * 5, 3),                                     # 连着三份没投成就停
    (["failed", "failed", "submitted", "failed", "failed"], 5),  # 中间投成一份，重新数
    (["submitted", "unconfirmed", "submitted"], 3),  # 一份没看到确认：放一边、不重投，别的接着投
    (["unconfirmed"] * 5, 3),                                # 攒到三份没确认就停，先查邮箱
    (["blocked"] * 5, 5)])                                   # 停在提交前的不算出错，不到 6 份不停
def test_a_batch_stops_midway_when_things_go_wrong(b, monkeypatch, outcomes, sent):  # noqa: F811
    names = [f"co{k}" for k in range(len(outcomes))]
    ids, calls = [job(b, n) for n in names], []
    fake(monkeypatch, dict(zip(names, outcomes)), calls)
    b.conn.execute("UPDATE jobs SET trial = '12-23 试填完成，没有提交'")  # 以前填通过的，这次没投成才算出错
    apply_jobs.run("submit", 99)
    assert len(calls) == sent and [b.get(i)["status"] for i in ids[sent:]] == [board.QUEUED] * (len(ids) - sent)


def test_a_form_that_needs_references_goes_to_the_applicant():
    """没有推荐人，必须填的标“需手动投”，不再问。First Financial 和 Self-Help 还是退回了“新找到”，同公司别的岗位跟着等。"""
    left = lambda reason: not apply_jobs.unfinished(SimpleNamespace(status="blocked", reason="有必填题答不了：" + reason))  # noqa: E731
    assert left("Please list three professional references with their contact information. Do not include relatives.")
    assert left("4. Reference #1 (Supervisor): Please provide the name, job title, phone number") and left("Name（要一位推荐人）")
    assert not left("Candidate Acknowledgement … offers are conditional on satisfactory responses to reference requests, background screening")
    assert not left("Please provide your start date; I authorize you to call my references") and not left("What is your preferred reference number?")


SAID = "没填完，没有提交：总核对 agent 发现问题，没有提交："
CITIZEN = "硬性条件不符合：该职位因安全许可要求必须是美国公民，而申请人是中国籍F-1学生，不满足。（页面原句：“This position requires U.S. citizenship.”）"
MIAMI = "职位硬性要求不符：招聘信息写明候选人必须常住迈阿密且不接受搬迁，而申请人现居圣路易斯。"


@pytest.mark.parametrize("why, unfit", [
    (SAID + CITIZEN, True), (SAID + MIAMI, True), (SAID + CITIZEN + "；" + CITIZEN, True), (SAID + "总核对 agent 发现问题，没有提交：" + MIAMI, True),
    (SAID + "职位要求写明必须持有有效驾照（Valid driver's license required），而申请人没有驾照，不符合这项硬性要求。", True),
    (SAID + "页面职位标题写明这是 2027 年 1 月至 6 月的全职实习，而申请人只能在 5 月中旬至 8 月下旬工作，时间明显不符。", True),
    # 填错了的、夹着一条填错的，照旧算
    (SAID + MIAMI + "；推荐人一栏填的是申请人本人的姓名，应清空。", False),
    (SAID + "硕士的 Field of Study 选成了“Business and Social Skills”，与实际专业 Business Analytics 不符。", False),
    (SAID + "“What is your preferred schedule?”漏勾 Part-Time，而该职位是每周 20 小时的兼职，与岗位要求不符。", False),
    (SAID + "成绩单问题答了“Yes”，但上传文件只有简历，与事实不符，而且职位要求申请时必须上传成绩单。", False),
    (SAID + "没有看到上传了简历", False), ("没填完，没有提交：有必填题答不了：是否满足硬性要求", False), ("", False)])
def test_what_the_last_check_says_about_the_job_not_the_form(why, unfit):
    assert apply_jobs.not_for_him(why) is unfit


def test_jobs_he_does_not_qualify_for_dont_stop_the_batch(b, monkeypatch):  # noqa: F811
    """总核对说要公民、要常住本地的：程序没坏，不算进“连着 6 份没填完”；但也不能替真的没填完的断开连续。"""
    from jobagent.apply.runner import Outcome
    whys = {f"co{k}": "总核对 agent 发现问题，没有提交：" + (CITIZEN if k % 2 else MIAMI) for k in range(8)}
    for n in whys:
        job(b, n)
    monkeypatch.setattr(apply_jobs.runner, "run_apply", lambda db, mode, ids=None, **kw: [(r := db.get(ids[0]), Outcome("blocked", whys[r["company"]], [], [], "u"))])
    assert apply_jobs.run("submit", 99) == 8 and b.counts()[board.NEW] == 8
    whys |= {f"bad{k}": "网页一直在重画这一页，没有填完" if k % 2 == 0 else "总核对 agent 发现问题，没有提交：" + CITIZEN for k in range(14)}
    for n in list(whys)[8:]:
        job(b, n)
    stopped = []
    apply_jobs.run("submit", 99, stopped=stopped)
    assert "连续 6 份" in stopped[0] and b.counts()[board.QUEUED] >= 1


def test_six_unfinished_in_a_row_stop_the_batch(b, monkeypatch):  # noqa: F811
    """连着 6 份都没填完，多半是程序坏了：停下，免得把剩下的好岗位都记成没填完。"""
    names, calls = [f"co{k}" for k in range(8)], []
    ids = [job(b, n) for n in names]
    fake(monkeypatch, dict.fromkeys(names, "failed"), calls)
    apply_jobs.run("submit", 99)
    assert len(calls) == 6 and [b.get(i)["status"] for i in ids] == [board.NEW] * 6 + [board.QUEUED] * 2


def test_unclear_jobs_are_picked_only_when_listed_in_the_plan(b):  # noqa: F811
    ask, no = '{"verdict": "拿不准", "problems": [], "key": "x"}', '{"verdict": "不符合", "problems": [], "key": "x"}'
    yes, other, bad = (put(b, n, advice="先确认", hard=h) for n, h in (("yes", ask), ("other", ask), ("bad", no)))
    plan = {**PLAN, "拿不准也投的岗位": [yes, bad]}
    assert [r["id"] for r in manager.pick(b, plan, 9)] == [yes] and not manager.pick(b, {**PLAN, "拿不准也投的岗位": None}, 9) and other


def test_stock_counts_only_what_can_really_be_sent(b, monkeypatch):  # noqa: F811
    soft = put(b, "soft", advice="先确认")  # 没写季节这类，硬性条件符合：照投
    assert [r["id"] for r in manager.pick(b, PLAN, 9)] == [soft]
    put(b, "fresh", advice="", hard=""), put(b, "stuck", trial="12-23 试填没完成：x"), put(b, "hand", ats="icims"), put(b, "bad", advice="不建议投")
    put(b, "ask", advice="先确认", hard='{"verdict": "拿不准", "problems": [], "key": "x"}'), put(b, "before", applied_before=1)
    twin, done = put(b, "twin"), put(b, "done", status=board.DONE)
    b.conn.execute("UPDATE jobs SET company = 'soft' WHERE id = ?", (twin,))  # 同一家的第二个，投了第一个就不投了
    put(b, "again"), b.conn.execute("UPDATE jobs SET company = 'done' WHERE company = 'again'")
    monkeypatch.setattr(manager, "load_plan", lambda: PLAN)
    assert manager.stock(b, PLAN) == b.ammo() == 2 and done  # soft 一家，fresh 还没写标签


def test_stock_leaves_out_what_waits_for_him_and_oracle_doors_not_tried(b):  # noqa: F811
    """写着 240，马上能投的只有 23，公开榜单那一步一直被跳过。"""
    done, at = "12-28 20:00 试填完成，没有提交", "https://{}.fa.us2.oraclecloud.com/hcmUI/job/{}"
    gh = put(b, "gh")
    put(b, "click", ats="bamboohr", trial=done)  # 只差他点一下
    put(b, "asked", trial="12-28 试填没完成：表上有有约束力的条款"), put(b, "sister")  # 同一家的表，整家在等他
    b.conn.execute("UPDATE jobs SET company = 'Bound', title = title || id WHERE company IN ('asked', 'sister')")
    put(b, "let-in", ats="oracle", status=board.DONE, url=at.format("good", 1))
    good, new = put(b, "good", ats="oracle", url=at.format("good", 2)), put(b, "new", ats="oracle", url=at.format("new", 3))
    put(b, "good-queued", ats="oracle", status=board.QUEUED, url=at.format("good", 4)), put(b, "new-queued", ats="oracle", status=board.QUEUED, url=at.format("other", 5))
    assert manager.stock(b, PLAN) == 3 == manager.ready(b, PLAN)  # gh、good、good-queued
    assert [r["id"] for r in manager.pick(b, PLAN, 9, trial="go")][-1] == new and {gh, good} < {r["id"] for r in manager.pick(b, PLAN, 9, trial="go")}  # 没去过的照样去试，排最后


def test_a_firm_whose_form_was_reached_is_a_known_door(b):  # noqa: F811
    """几家公司让程序进去了，只是没填完：先投它们，再去试没去过的公司。"""
    at = "https://{}.fa.us2.oraclecloud.com/hcmUI/job/{}"
    put(b, "new", ats="oracle", url=at.format("new", 1), fit=99)
    put(b, "broke", ats="oracle", trial="12-29 01:33 试填没完成：浏览器操作出错：Locator.click", url=at.format("dell", 1))
    fixed = put(b, "fixed", ats="oracle", url=at.format("dell", 2), fit=1)
    put(b, "no", ats="oracle", trial="12-29 试填没完成：网站拒绝了这次操作（403）", url=at.format("no", 1))
    put(b, "code", ats="oracle", trial="12-29 试填没完成：没有收到能唯一对上这家公司的验证码", url=at.format("code", 1))
    put(b, "both", ats="oracle", trial="12-29 试填没完成：浏览器操作出错：Locator.click: Timeout 6000ms exceeded.", url=at.format("no", 2))
    shut, known = manager.doors(b)
    assert shut == {"no.fa.us2.oraclecloud.com"} and known == {"dell.fa.us2.oraclecloud.com"}
    assert [r["id"] for r in manager.pick(b, PLAN, 9, trial="go")][0] == fixed and manager.ready(b, PLAN) == 1


def test_better_jobs_go_first_after_deadlines(b):  # noqa: F811
    weak, good, unknown, sponsor = put(b, "weak", fit=30), put(b, "good", fit=90, ats="other"), put(b, "unknown", fit=None), put(b, "sponsor", fit=80, sponsor="A")
    soon, later = put(b, "soon", fit=10, deadline="2026-12-28"), put(b, "later", fit=10, deadline="2027-01-05")
    ready = put(b, "ready", fit=10, trial="12-23 试填完成，没有提交", final_check="12-23 通过")
    assert [r["id"] for r in manager.pick(b, PLAN, 9, "2026-12-23")] == [soon, ready, sponsor, good, unknown, weak, later]


def test_a_blocked_system_rests_until_its_time(b):  # noqa: F811
    gh, _ = put(b, "gh"), put(b, "ash", ats="ashby")
    plan = {**PLAN, "先停的系统": {"ashby": "2026-12-23 22:15"}}
    assert manager.paused(plan, manager.datetime(2026, 12, 23, 22, 14)) == {"ashby"} and not manager.paused(plan, manager.datetime(2026, 12, 23, 22, 16))
    plan["先停的系统"]["ashby"] = "2999-01-01 00:00"
    assert [r["id"] for r in manager.pick(b, plan, 9)] == [gh]


def test_a_door_that_was_shut_is_not_tried_again_from_the_queue(b):  # noqa: F811
    """Westfield（Oracle）拒绝过程序，又被排进待投，整个 Oracle 白歇一小时。本人点名的照放。"""
    url = "https://shut.fa.ocs.oraclecloud.com/hcmUI/job/{}"
    put(b, "before", ats="oracle", url=url.format(1), trial="12-23 20:12 试填没完成：网站拒绝程序访问（403），只能自己投")
    again, other = put(b, "again", ats="oracle", url=url.format(2)), put(b, "other", ats="oracle", url="https://open.fa.ocs.oraclecloud.com/hcmUI/job/3")
    done, not_done = manager.queue(b, [again, other], who=manager.AUTO, cleared=True)
    assert len(done) == 1 and len(not_done) == 1 and "拒绝过程序" in not_done[0] and b.get(again)["status"] == board.NEW
    assert manager.queue(b, [again], cleared=True)[0] and b.get(again)["status"] == board.QUEUED


def test_what_only_waits_for_his_click_is_not_ready(b):  # noqa: F811
    """试填到底的 BambooHR、JazzHR 要他本人点“我是真人”，自动投不碰，不能算进“马上能投”。"""
    done = "12-28 20:00 试填完成，没有提交"
    put(b, "gh"), put(b, "gh2", trial=done, company="Two"), put(b, "bam", ats="bamboohr", trial=done, company="Three"), put(b, "jazz", ats="jazzhr", trial=done, company="Four")
    put(b, "queued", ats="workday", company="Five", status=board.QUEUED)
    assert len(manager.pick(b, PLAN, 9, trial="go")) == 4 and manager.ready(b, PLAN) == 3


def test_three_jobs_per_company_counting_the_ones_already_sent(b):  # noqa: F811
    jobs = [put(b, f"j{i}", found_at=f"2026-12-{20 - i}") for i in range(4)]
    put(b, "sent", status=board.DONE), put(b, "mine", status=board.BY_HAND)
    b.conn.execute("UPDATE jobs SET company = 'Acme', title = 'Data Intern ' || id")
    plan = {**PLAN, "同一家公司一共最多": 3, "同一家公司一次最多": 9}
    assert [r["id"] for r in manager.pick(b, plan, 9)] == jobs[:1] and manager.stock(b, plan) == 1  # 已经投了两个，只剩一个名额
    b.conn.execute("UPDATE jobs SET company = 'Else', applied_before = 1 WHERE status = ?", (board.NEW,))
    assert len(manager.pick(b, plan, 9)) == 2 == manager.stock(b, plan) and not manager.pick(b, PLAN, 9)  # 本人名单里投过的算一个


def test_only_workday_sites_that_let_the_program_in_are_picked(b):  # noqa: F811
    """wd12 和 myworkdaysite 每次都进得去，wd1、wd3、wd5 每次都要真人验证：先投进得去的，别一开头就撞墙、整个系统歇两小时。"""
    plan = {**PLAN, "投要注册账号的网站": True, "Workday进得去的机房": ["wd12", "myworkdaysite"]}
    at = {n: put(b, n, ats="workday", url=f"https://{h}/x/job/{n}_R1") for n, h in (("crowe", "crowe.wd12.myworkdayjobs.com"), ("rli", "wd1.myworkdaysite.com"), ("ge", "ge.wd1.myworkdayjobs.com"), ("nv", "nvidia.wd5.myworkdayjobs.com"))}
    gh = put(b, "gh")
    assert {r["id"] for r in manager.pick(b, plan, 9)} == {at["crowe"], at["rli"], gh}
    assert {r["id"] for r in manager.pick(b, {**plan, "Workday进得去的机房": None}, 9)} == {*at.values(), gh}  # 没写就都投，和以前一样


def test_workday_is_rehearsed_only_when_accounts_are_allowed(b, monkeypatch, tmp_path):  # noqa: F811
    wd, other = put(b, "wd", ats="workday"), put(b, "odd", ats="other")
    on = {**PLAN, "投要注册账号的网站": True}
    assert [r["id"] for r in manager.pick(b, on, 9, trial="none")] == [wd] and not manager.pick(b, PLAN, 9, trial="none")
    seen = {}
    monkeypatch.setattr(runner, "run_apply", lambda db, mode, **kw: seen.update(kw, mode=mode) or [])
    monkeypatch.setattr(apply_jobs, "HERE", tmp_path)
    apply_jobs.rehearse([wd], accounts=True)
    assert seen["allow_accounts"] is True and seen["mode"] == "dry_run"
    apply_jobs.rehearse([wd])
    assert seen["allow_accounts"] is False


def test_the_same_job_listed_in_two_cities_is_sent_once(b):  # noqa: F811
    # 某公司的 Data Science Intern 在纽约和旧金山各挂一条，内容一样
    sent, twin, other, one, two = put(b, "ny", status=board.DONE), put(b, "sf"), put(b, "ml"), put(b, "a1"), put(b, "a2")
    b.conn.execute("UPDATE jobs SET company = 'Lyft', title = 'Data Science Intern, Algorithms (SF/NYC)' WHERE id IN (?, ?)", (sent, twin))
    b.conn.execute("UPDATE jobs SET company = 'Lyft', title = 'ML Intern' WHERE id = ?", (other,))
    b.conn.execute("UPDATE jobs SET company = 'Acme' WHERE id IN (?, ?)", (one, two))
    plan = {**PLAN, "同一家公司一共最多": 3, "同一家公司一次最多": 9}
    got = [r["id"] for r in manager.pick(b, plan, 9)]
    assert twin not in got and other in got and len({one, two} & set(got)) == 1 and len(got) == 2
    assert manager.stock(b, plan) == 2


def test_one_company_written_two_ways_is_one_company(b):  # noqa: F811
    # 某公司的同一个岗位投了两次：另一条的公司名多了“LP”
    sent, twin, other = put(b, "s1", status=board.DONE), put(b, "s2"), put(b, "s3")
    b.conn.execute("UPDATE jobs SET company = 'Stevens Capital Management', title = 'Quant Intern' WHERE id = ?", (sent,))
    b.conn.execute("UPDATE jobs SET company = 'Stevens Capital Management LP', title = 'Quant Intern' WHERE id = ?", (twin,))
    b.conn.execute("UPDATE jobs SET company = 'Hubbell Incorporated / Hubbell Utility Solutions' WHERE id = ?", (other,))
    plan = {**PLAN, "同一家公司一共最多": 3, "同一家公司一次最多": 9}
    assert [r["id"] for r in manager.pick(b, plan, 9)] == [other]
    assert manager.pick(b, {**plan, "不投的公司": ["Hubbell"]}, 9) == []


def test_one_careers_page_is_one_company(b):  # noqa: F811
    # 某公司投了 2 个，某公司投了 1 个，是同一个 Greenhouse 页面：已经满 3 个
    ids = [put(b, f"p{n}", status=board.DONE if n < 3 else board.NEW) for n in range(4)]
    for n, jid in enumerate(ids):
        b.conn.execute("UPDATE jobs SET company = ?, title = title || id, url = ? WHERE id = ?", ("Acme Chips" if n % 2 else "Acme", f"https://job-boards.greenhouse.io/acmechips/jobs/{n}", jid))
    plan = {**PLAN, "同一家公司一共最多": 3, "同一家公司一次最多": 9}
    assert manager.pick(b, plan, 9) == [] and manager.stock(b, plan) == 0
    assert [r["id"] for r in manager.pick(b, {**plan, "同一家公司一共最多": 4}, 9)] == [ids[3]]
    for url in ("https://job-boards.greenhouse.io/embed/job_app?for=acme&token=1", "https://job-boards.eu.greenhouse.io/acme/jobs/1", "https://jobs.ashbyhq.com/Acme/1-2"):
        assert manager.employer({"company": "X Inc", "url": url}) == {"x", "招聘页 acme"}
    assert manager.employer({"company": "X", "url": "https://x.wd1.myworkdayjobs.com/a"}) == manager.employer({"company": "X", "url": "https://wd5.myworkdaysite.com/recruiting/x/jobs/job/1"}) == {"x", "招聘页 workday x"}
    # 几家公司 Group；网址只有招聘系统自己的，不算
    assert manager.employer({"company": "X", "url": "https://jobs.dayforcehcm.com/en-US/ibx/candidateportal/jobs/1"}) == manager.employer({"company": "X", "url": "https://jobs.dayforcehcm.com/IBX/CANDIDATEPORTAL/jobs/2"}) == {"x", "招聘页 dayforce ibx"}
    assert manager.employer({"company": "X", "url": "https://jobs.dayforcehcm.com/en-US"}) == {"x"}
    # 公司自己的招聘网站：几家公司是同一家；招聘系统自己的网址大家共用，不算
    assert manager.employer({"company": "X", "ats": "successfactors", "url": "https://careers.x.com/job/1/"}) == {"x", "网站 careers.x.com"}
    assert manager.employer({"company": "X", "ats": "icims", "url": "https://x.icims.com/jobs/1/job"}) == {"x"}
    assert manager.employer({"company": "X", "ats": "clearcompany", "url": "https://apply.clearcompany.com/x?jobId=1"}) == {"x"}
    assert manager.employer({"company": "X", "ats": "taleo", "url": "https://x.taleo.net/careersection/2/jobdetail.ftl?job=1"}) == {"x", "招聘页 x.taleo.net"}
    assert manager.employer({"company": "X", "ats": "taleobe", "url": "https://phf.tbe.taleo.net/phf02/ats/careers/v2/viewRequisition?org=X"}) == {"x"}  # 好几家合用的网站


def test_one_employer_under_two_names_counts_once(b):  # noqa: F811
    """美光写成 Micron 和 Micron Technology，Workday 上投了 8 个；另一个网站上的 Micron 也要算在一起。"""
    at = {"Micron": "https://micron.wd1.myworkdayjobs.com/external/job/A/One_JR1{}", "Micron Technology": "https://micron.wd1.myworkdayjobs.com/External/job/B/Two_JR2{}"}
    for n, name in enumerate(["Micron", "Micron Technology", "Micron Technology"]):
        jid = put(b, f"m{n}", status=board.DONE)
        b.conn.execute("UPDATE jobs SET company = ?, title = title || id, url = ? WHERE id = ?", (name, at[name].format(n), jid))
    left = put(b, "m9")
    plan = {**PLAN, "同一家公司一次最多": 9}
    for name, url in (("Micron", "https://micron.eightfold.ai/careers/job/77"), ("micron.wd1", at["Micron"].format(9)), ("Micron Technology", "https://jobs.example.com/77")):
        b.conn.execute("UPDATE jobs SET company = ?, title = 'Pricing Intern', url = ? WHERE id = ?", (name, url, left))
        assert manager.pick(b, {**plan, "同一家公司一共最多": 3}, 9) == [], name
        assert [r["id"] for r in manager.pick(b, {**plan, "同一家公司一共最多": 4}, 9)] == [left], name
    b.conn.execute("UPDATE jobs SET company = 'Macro', url = 'https://macro.wd1.myworkdayjobs.com/e/job/A/Three_JR3' WHERE id = ?", (left,))
    assert [r["id"] for r in manager.pick(b, {**plan, "同一家公司一共最多": 3}, 9)] == [left]


MICRON, OTHER = "https://micron.wd1.myworkdayjobs.com/e/job/A/One_JR1{}", "https://sunoco.wd1.myworkdayjobs.com/e/job/A/One_JR2{}"


@pytest.mark.parametrize(("sent", "new", "picked"), [
    ([("Micron", MICRON), ("Micron Technology", MICRON)], [("Micron", "https://micron.eightfold.ai/careers/job/7{}"), ("Micron Technology", "https://boards.greenhouse.io/mt/jobs/7{}")], 1),
    ([("Micron", MICRON), ("Micron", MICRON), ("Sunoco", OTHER)], [("Sunoco", MICRON)], 0)])
def test_one_round_counts_the_employer_not_the_name(b, sent, new, picked):  # noqa: F811
    """同一轮里换个叫法、换个网站也不能多挑；新岗位把两家连起来的，两家投过的加在一起。"""
    for n, (name, url) in enumerate([*sent, *new]):
        jid = put(b, f"r{n}", **({"status": board.DONE} if n < len(sent) else {}))
        b.conn.execute("UPDATE jobs SET company = ?, title = title || id, url = ? WHERE id = ?", (name, url.format(n), jid))
    assert len(manager.pick(b, {**PLAN, "同一家公司一次最多": 9, "同一家公司一共最多": 3}, 9)) == picked


def test_lever_waits_for_the_person():
    # 放开过一次：某公司点提交弹出找图片的验证，本人也点不过去
    assert board.how_to_apply("lever", "https://jobs.lever.co/acme/1") == "manual" and "lever" not in manager.CAN_REHEARSE


def test_new_jobs_on_proven_sites_go_straight_to_submit(b):  # noqa: F811
    fresh, ready, stuck, other = put(b, "fresh"), put(b, "ready", trial="12-23 试填完成，没有提交", final_check="12-23 通过"), put(b, "stuck", trial="12-23 试填没完成：x"), put(b, "other", ats="other")
    assert {r["id"] for r in manager.pick(b, PLAN, 9, trial="go")} == {fresh, ready}
    assert manager.stock(b, PLAN) == 2  # 还没打通的网站不算库存


def test_a_limit_for_today_only_ends_by_itself(tmp_path, monkeypatch):
    """本人只给今天定的上限：今天按小的算，日期过了自动恢复，--max 也不能超过。"""
    from datetime import date, timedelta
    path = tmp_path / "plan.yaml"
    monkeypatch.setattr(manager, "PLAN", path)
    for day, want in ((date.today(), 65), (date.today() - timedelta(days=1), 100)):
        path.write_text(f"每天投几个: 100\n只管今天: {{日期: {day}, 最多投: 65}}\n", encoding="utf-8")
        assert (manager.load_plan()["每天投几个"], manager.only_today(100), manager.only_today(3)) == (want, want, 3)
    path.write_text("每天投几个: 100\n", encoding="utf-8")
    assert manager.load_plan()["每天投几个"] == 100


def test_refill_looks_beyond_the_known_boards_first(monkeypatch, tmp_path):
    """补货也看公开职位搜索里新出的。"""
    ran = []
    monkeypatch.setattr(manager.subprocess, "run", lambda cmd, **k: ran.append(cmd[2:]) or type("R", (), {"returncode": 0})())
    monkeypatch.setattr(manager.board.Board, "ammo", lambda self: 10_000), monkeypatch.setattr(manager, "WHOLE", tmp_path / "whole")
    monkeypatch.setattr(manager, "new_data", lambda: False), monkeypatch.setattr(manager, "SITEMAPS", tmp_path / "官网目录"), manager.SITEMAPS.touch()
    left = [500]
    monkeypatch.setattr(manager, "ready", lambda b, plan=None: left[0])
    assert manager._refill() == 0
    names = [Path(c[0]).name for c in ran]
    assert names == ["boards.py", "more_boards.py", "fronts.py", "find_jobs.py", "tag.py", "big_list.py", "ask_ahead.py"] and ran[1][1:] == ["--fresh"] and ran[2][1:] == []
    left[0] = 5  # 不够 200：整个翻一遍，四小时内只翻一次
    assert manager._refill() == 0 and ran[8][1:] == ["--sites", "0"] and ran[9][1:] == ["--whole"] and manager._refill() == 0 and ran[15][1:] == ["--fresh"]
    ran.clear(), os.utime(manager.SITEMAPS, (0, 0))  # 公司官网的公开目录一天看一遍，排在配简历前面
    assert manager._refill() == 0 and manager._refill() == 0
    names = [Path(c[0]).name for c in ran]
    assert names.count("sitemaps.py") == 1 and names.index("sitemaps.py") < names.index("tag.py")


def test_the_public_data_set_is_read_once_when_a_new_one_is_out(monkeypatch, tmp_path):
    """公开职位数据集每天早上换新的、一次下载 1.6 GB：新的出来才读，一份只读一次，读不成也等下一份；排在配简历前面，当天找到的当天就能投。
    原来过了零点就读，读到的一直是前一天那份。"""
    import time
    from datetime import UTC, datetime
    ran, read, out = [], tmp_path / "数据集", [time.time() - 3600]

    def ask(url, **k):
        if out[0] is None:
            raise manager.requests.ConnectionError
        return type("R", (), {"json": lambda self: {"generated_at": datetime.fromtimestamp(out[0], UTC).isoformat()}})()
    monkeypatch.setattr(manager.requests, "get", ask)
    monkeypatch.setattr(manager.subprocess, "run", lambda cmd, **k: ran.append(Path(cmd[2]).name) or type("R", (), {"returncode": int("dataset" in cmd[2])})())
    monkeypatch.setattr(manager.board.Board, "ammo", lambda self: 10_000), monkeypatch.setattr(manager, "WHOLE", tmp_path / "whole")
    monkeypatch.setattr(manager, "DATASET", read), monkeypatch.setattr(manager, "ready", lambda b, plan=None: 500), monkeypatch.setattr(manager, "SITEMAPS", tmp_path / "官网目录")
    assert manager._refill() == 0 and ran.count("dataset.py") == 1 and ran.index("dataset.py") < ran.index("tag.py")
    assert manager._refill() == 0 and ran.count("dataset.py") == 1
    out[0] = time.time() + 60  # 同一天又出了一份
    assert manager._refill() == 0 and ran.count("dataset.py") == 2
    out[0] = None  # 问不到：照一天一次
    assert manager._refill() == 0 and ran.count("dataset.py") == 2
    os.utime(read, (time.time() - 90000,) * 2)
    assert manager._refill() == 0 and ran.count("dataset.py") == 3


def test_a_firm_that_stopped_us_is_not_tried_again_with_its_other_jobs():
    """INITECH 的同一条款撞了 4 次、某公司的同一题 3 次：条款撞一次、答不了的题撞两次，这家别的岗位就等着；试填通过的照投。"""
    class B:
        def __init__(self, *rows): self.all = rows
        def rows(self, *status): return [r for r in self.all if r["status"] in status]
    row = lambda who, trial="", status=board.NEW, reason="": {"company": who, "url": f"https://careers.{who.lower()}.com/job/x/1", "ats": "successfactors", "status": status, "trial": trial, "reason": reason}  # noqa: E731
    q = "12-25 05:21 试填没完成：有必填题答不了：Supervisor Name"
    got = manager.stuck(B(row("INITECH", "试填没完成：总核对 agent 发现问题：声明里有约束力的条款，要你同意才能签"), row("Once", q), row("Compass", q), row("Compass", q), row("Ferrara"),
                          row("Hawaii", status=board.MANUAL, reason="表单里有“我是真人”的勾选框，只能你本人点"), row("Done", status=board.DONE, reason="声明里有约束力的条款")))
    assert {manager.name_key(x) for x in ("INITECH", "Compass", "Hawaii")} <= got and not {manager.name_key(x) for x in ("Once", "Ferrara", "Done")} & got


@pytest.mark.parametrize("stops, held", [
    (["页面上没有找到申请表", "页面上没有找到申请表"], True), (["提交前总核对没通过：Start Year 2026", "提交前总核对没通过：Start Year 2022"], True),  # 只差数字
    (["页面上没有找到申请表"], False), (["页面上没有找到申请表", "点了下一步但一直停在同一页"], False),
    (["页面上没有找到申请表", None, "页面上没有找到申请表"], False), (["页面上没有找到申请表", "页面上没有找到申请表", None], False),  # None：投成了
    (["页面上没有找到申请表", "提交时出现人机验证", "页面上没有找到申请表"], True),  # 碰巧的不算，也不断开
    (["岗位已关闭或不再接受申请"] * 2, False), (["网站在维护，过几个小时程序自己再试"] * 2, False), (["总核对 agent 发现问题，没有提交：职位硬性要求不符"] * 2, False)])
def test_two_in_a_row_at_the_same_place_hold_the_rest_of_the_firm(b, stops, held):  # noqa: F811
    """同一家连着两份停在同一页、同一个报错：别的岗位先不投。清掉 trial 就放开。"""
    from datetime import datetime, timedelta
    for k, why in enumerate(stops):
        at = datetime.now() - timedelta(hours=9 - k)
        jid = put(b, f"x{k}", company="Acme", title=f"Risk Intern {'abc'[k]}", status=board.NEW if why else board.DONE, trial=f"{at:%m-%d %H:%M} 试填没完成：{why}" if why else "")
        b.conn.execute("UPDATE jobs SET status_at = ? WHERE id = ?", (f"{at:%Y-%m-%dT%H:%M:%S}", jid))
    more, free = put(b, "x9", company="Acme"), put(b, "free")
    plan = {**PLAN, "同一家公司一共最多": 5}
    assert {r["id"] for r in manager.pick(b, plan, 9)} == ({free} if held else {more, free})
    b.conn.execute("UPDATE jobs SET trial = '' WHERE id != ?", (more,))
    assert not manager.stuck(b)


NOBODY = "Elm Labs does not sponsor or hire candidates who require sponsorship in any form, including those that have OPT or CPT status."
STOPPED = "{} 试填没完成：总核对 agent 发现问题，没有提交：硬性条件不符合：公司不收持 CPT 的人。（页面原句：“{}”）"


@pytest.mark.parametrize("first, second, jd, held", [
    (NOBODY, NOBODY.replace("OPT or", "OPT  or"), "", True), (NOBODY, "Due to the nature of our work, " + NOBODY, "", True),
    (NOBODY, "Must be a U.S. citizen.", "", False),                                   # 引的话不一样：各管各的
    ("Must be a U.S. citizen.", "Must be a U.S. citizen. Must live in Ohio.", "", False),   # 短的一句包在另一句里，不算同一句
    (NOBODY, NOBODY, f"About us. {NOBODY} Apply now.", False)])                       # 正文里就有：那两个岗位自己的条件，别的岗位照它自己的正文判
def test_a_firm_that_says_it_takes_nobody_like_him_is_left_alone(b, monkeypatch, first, second, jd, held):  # noqa: F811
    """MITRE：三份连着被同一句公司原话拦下，那句只印在官网上，存的正文里没有。其余的先不投，汇报里写出来；改成“不投”的那两份也算数。"""
    monkeypatch.setattr("panel.running", lambda: [])
    a = put(b, "a", company="Elm Labs", trial=STOPPED.format("12-29 03:54", first), jd=jd)
    c = put(b, "c", company="Elm Labs", trial=STOPPED.format("12-30 23:28", second), jd=jd, status=board.DROPPED)
    more, free = put(b, "more", company="Elm Labs", jd="Work with data."), put(b, "free")
    plan = {**PLAN, "同一家公司一共最多": 5}
    assert {r["id"] for r in manager.pick(b, plan, 9)} == ({free} if held else {more, free})
    told = manager.brief(b, PLAN)
    assert ("整家先不投的 1 家" in told and "2 份被这句拦下，还有 1 个没投的跟着停" in told and "Elm Labs does not sponsor" in told) if held else "整家先不投" not in told
    if held:
        assert {x["jobs"] == sorted([a, c]) for x in manager.says_no(b).values()} == {True}
        b.conn.execute("UPDATE jobs SET status = ?, status_at = '2099-01-01T00:00:00' WHERE id = ?", (board.DONE, free))
        assert manager.says_no(b)   # 别家投成的不算
        b.conn.execute("UPDATE jobs SET company = 'Elm Labs' WHERE id = ?", (free,))
        assert not manager.says_no(b)   # 这家后来投成过：不是谁都不收
        b.conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (board.NEW, free))
        b.conn.execute("UPDATE jobs SET trial = '' WHERE id = ?", (a,))
        assert not manager.stuck(b)   # 清掉一份的 trial 就放开


def test_a_firm_with_two_names_is_told_once(b, monkeypatch):  # noqa: F811
    """MITRE 列了两行：一行按公司名认，一行按招聘页认，抄下来的原话一长一短。"""
    monkeypatch.setattr("panel.running", lambda: [])
    page = "https://elm.wd5.myworkdayjobs.com/Careers/job/"
    for jid, name, quote in (("a", "Elm", NOBODY), ("c", "Elm Labs", "Due to the nature of our work, " + NOBODY), ("d", "Elm Labs", NOBODY)):
        put(b, jid, company=name, url=page + jid, trial=STOPPED.format("12-30 23:28", quote))
    put(b, "more", company="Elm Labs", url=page + "more")
    assert len(manager.says_no(b)) == 2 and len({x["quote"] for x in manager.says_no(b).values()}) == 2
    told = manager.brief(b, PLAN)
    assert "整家先不投的 1 家" in told and "3 份被这句拦下，还有 1 个没投的跟着停" in told


def test_one_job_with_two_reasons_is_one_stop(b):  # noqa: F811
    put(b, "a", company="Elm Labs", trial=STOPPED.format("12-29 03:54", NOBODY) + "；" + STOPPED.format("", NOBODY))
    assert not manager.says_no(b)


def test_after_some_days_one_is_tried_again(b):  # noqa: F811
    from datetime import datetime, timedelta
    for k in range(2):
        put(b, f"x{k}", company="Acme", trial=f"{datetime.now() - timedelta(days=5 - k):%m-%d %H:%M} 试填没完成：页面上没有找到申请表")
    assert not manager.stuck(b)
    b.conn.execute("UPDATE jobs SET trial = ? WHERE company = 'Acme'", (f"{datetime.now() - timedelta(days=2):%m-%d %H:%M} 试填没完成：页面上没有找到申请表",))
    assert manager.stuck(b)


def test_a_site_under_maintenance_is_tried_again_some_hours_later(b):  # noqa: F811
    from datetime import datetime
    shut, stuck = put(b, "shut", trial="12-25 21:27 试填没完成：网站在维护，过几个小时程序自己再试"), put(b, "stuck", trial="12-25 21:27 试填没完成：有必填题答不了")
    assert manager.after_maintenance(b, datetime(2026, 12, 25, 23, 0)) == 0
    assert manager.after_maintenance(b, datetime(2026, 12, 26, 3, 30)) == 1
    assert b.get(shut)["trial"] == "" and b.get(stuck)["trial"]
    b.conn.execute("UPDATE jobs SET trial = '12-31 22:00 试填没完成：网站在维护' WHERE id = ?", (shut,))
    assert manager.after_maintenance(b, datetime(2027, 1, 1, 5, 0)) == 1


def test_a_site_that_broke_down_is_tried_again_after_three_hours_and_twice_a_day_at_most(b, monkeypatch):  # noqa: F811
    """以前记成“没有找到申请表”，再也不投。"""
    from datetime import datetime, timedelta
    now, why = datetime.now(), "网站在维护或者临时宕机（503 Service Unavailable），没有提交，过几个小时程序自己再试"
    jid = job(b, "acme")
    monkeypatch.setattr(apply_jobs.runner, "run_apply", lambda db, mode, ids=None, **kw: [(db.get(ids[0]), apply_jobs.runner.Outcome("failed", why, [], [], "u"))])
    for again in (1, 1, 0):  # 投了三次，前两次之后放回去
        b.move(jid, board.QUEUED, "t")
        apply_jobs.run("submit", 99)
        assert b.get(jid)["status"] == board.NEW and "试填没完成：网站在维护" in b.get(jid)["trial"]
        assert manager.after_maintenance(b, now + timedelta(hours=2)) == 0
        assert manager.after_maintenance(b, now + timedelta(hours=4)) == again and (b.get(jid)["trial"] == "") is bool(again)
    assert manager.after_maintenance(b, now + timedelta(hours=26)) == 1  # 第二天再试


def test_sites_under_maintenance_dont_stop_the_line(b, monkeypatch):  # noqa: F811
    """网站维护不是程序坏了：不算进“连着没填完”，试填通过过的也放回去等着再投。"""
    names = [f"co{k}" for k in range(8)]
    ids = [job(b, n) for n in names]
    b.conn.execute("UPDATE jobs SET trial = '12-23 试填完成，没有提交' WHERE id = ?", (ids[0],))
    monkeypatch.setattr(apply_jobs.runner, "run_apply", lambda db, mode, ids=None, **kw: [(db.get(ids[0]), apply_jobs.runner.Outcome("failed", "网站在维护，过几个小时程序自己再试", [], [], "u"))])
    apply_jobs.run("submit", 99)
    assert {b.get(i)["status"] for i in ids} == {board.NEW} and all("试填没完成：网站在维护" in b.get(i)["trial"] for i in ids)


def test_the_employers_own_site_with_a_greenhouse_job_tells_who_it_is():
    """某公司投满 5 份以后，同一个网站上来的岗位写着某公司 Holdings, LLC，当成了另一家。"""
    who = lambda company, url: manager.employer({"company": company, "url": url, "ats": "greenhouse"})  # noqa: E731
    assert who("Acme Entertainment", "https://acmeentertainment.com/job/1?gh_jid=1") & who("Acme Entertainment Holdings, LLC", "https://www.acmeentertainment.com/job/2?gh_jid=2")
    assert who("Oak", "https://www.oakhealth.com/jobs/?gh_jid=3") & who("Oak Health", "https://www.oakhealth.com/jobs/?gh_jid=4")
    # 好几家合用的网站、不是 Greenhouse 岗位的网址：不算
    assert not who("Acme", "https://app.careerhub.com/job/1?gh_jid=1") & who("Other", "https://app.careerhub.com/job/2?gh_jid=2")
    assert who("Acme", "https://www.acme.com/job/1") == {"acme"} and who("Acme", "https://boards.greenhouse.io/acme/jobs/1?gh_jid=1") == {"acme", "招聘页 acme"}
