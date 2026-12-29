import threading
import time
from contextlib import closing

from test_board import b  # noqa: F401  （先换成临时的资料夹，再导入别的）
from test_manager import put

import board
import manager
import together

PLAN = {**manager.load_plan(), "Workday进得去的机房": ["wd12"], "同一家公司一共最多": 1, "拿不准也投的岗位": []}


def test_only_what_his_click_can_open_is_listed(b):  # noqa: F811
    wall = "表单里有“我是真人”的勾选框，只能你本人点"
    sf = put(b, "Acme", ats="successfactors", status=board.MANUAL, reason=wall)
    wd = put(b, "Globex", ats="workday", url="https://globex.wd5.myworkdayjobs.com/x")
    put(b, "Inside", ats="workday", url="https://inside.wd12.myworkdayjobs.com/x")  # 自动投就行
    put(b, "Puzzle", ats="jobvite", status=board.MANUAL, reason=wall), put(b, "Essay", ats="ashby", status=board.MANUAL, reason="自己写")
    put(b, "Sent", ats="greenhouse", status=board.DONE)
    put(b, "Sent too", company="Sent", ats="successfactors", status=board.MANUAL, reason=wall)  # 这家已经投满
    assert [r["id"] for r in together.waiting(b, PLAN)] == [sf, wd] and [r["id"] for r in together.waiting(b, PLAN, "workday")] == [wd]


def test_it_stops_when_nobody_clicks_and_puts_back_what_was_not_opened(b):  # noqa: F811
    ids = [put(b, n, ats=a, status=board.MANUAL, reason="人机验证") for n, a in (("one", "dayforce"), ("two", "successfactors"), ("three", "successfactors"))]
    ids.insert(1, put(b, "four", ats="dayforce", status=board.MANUAL, reason="人机验证"))  # dayforce 在休息：它的第二家不再去试
    jobs, ran = [dict(b.get(i)) for i in ids], []

    def run(cmd):
        ran.append(cmd[-1])
        assert "--headed" in cmd and "--submit" in cmd and b.get(cmd[-1])["status"] == board.QUEUED
        if cmd[-1] == ids[2]:
            b.move(ids[2], board.MANUAL, "投递 agent", "人机验证 2 分钟内没有完成，申请没有提交", only_from=(board.QUEUED,))
    together.go(jobs, run)
    assert ran == [ids[0], ids[2]] and [b.get(i)["status"] for i in ids] == [board.MANUAL] * 4 and b.get(ids[0])["reason"] == "人机验证"


def test_a_question_only_he_can_answer_stops_the_rest_of_that_company_for_this_run(b):  # noqa: F811
    url = "https://x.wd5.myworkdayjobs.com/"
    ids = [put(b, f"job{n}", company=c, ats="workday", url=url + str(n)) for n, c in enumerate(("Acme", "Acme", "Globex", "Initech"))]
    jobs, ran = [dict(b.get(i)) for i in ids], []
    b.conn.execute("UPDATE jobs SET trial='12-25 14:35 等本人答：学校批准' WHERE id=?", (ids[3],))  # 名单列好以后才标的

    def run(cmd):
        ran.append(cmd[-1])
        b.move(cmd[-1], board.NEW, "投递 agent", "没填完", only_from=(board.QUEUED,))
        if cmd[-1] == ids[0]:
            b.conn.execute("UPDATE jobs SET trial='试填没完成：有必填题答不了：GPA' WHERE id=?", (ids[0],))
    together.go(jobs, run)
    assert ran == [ids[0], ids[2]]


def test_a_company_whose_login_failed_is_left_alone(b):  # noqa: F811
    put(b, "Bank 1", company="Bank", ats="workday", url="https://bank.wd5.myworkdayjobs.com/1", status=board.MANUAL, reason="Workday 登录/注册多次没有成功（密码可能不符合该公司要求），请手动投")
    put(b, "Bank 2", company="Bank", ats="workday", url="https://bank.wd5.myworkdayjobs.com/2")
    ok = put(b, "Globex", ats="workday", url="https://globex.wd5.myworkdayjobs.com/x")
    assert [r["id"] for r in together.waiting(b, PLAN)] == [ok]


def test_a_job_the_checks_turned_down_waits_until_somebody_says_what_was_fixed(b, monkeypatch):  # noqa: F811
    """否决两次，第三次放行就交了。两道核对都算；换个链接、重新试填、点名投，都不能绕过去。"""
    import apply_jobs
    url, no = "https://x.wd5.myworkdayjobs.com/", "提交前总核对没通过，没有提交：学校填错"
    first, other = put(b, "first", ats="workday", url=url + "1"), put(b, "other", ats="workday", url="https://y.wd5.myworkdayjobs.com/2")
    twin = put(b, "twin", company=b.get(first)["company"], title=b.get(first)["title"], ats="workday", url=url + "3")
    b.veto(first, "页面打不开"), b.veto(first, no), b.veto(first, no)
    assert b.vetoed(first) == no and b.all_vetoed() == {first} and b.conn.execute("SELECT COUNT(*) FROM vetoes").fetchone()[0] == 1
    assert [r["id"] for r in together.waiting(b, PLAN)] == [other]
    ran = []
    together.go([dict(b.get(first))], lambda cmd: ran.append(cmd))
    monkeypatch.setattr(apply_jobs.runner, "run_apply", lambda *a, **kw: ran.append(kw) or [])
    apply_jobs.rehearse([first])
    b.move(first, board.QUEUED, "别的路")
    apply_jobs.run("submit", 9)
    assert not ran and b.get(first)["status"] == board.NEW and no in b.get(first)["trial"]
    assert b.release(first, "学校改用别名匹配") and not b.vetoed(first) and b.get(first)["trial"] == ""
    assert {other} < {r["id"] for r in together.waiting(b, PLAN)} and twin


def test_what_he_wants_sent_himself_goes_out_in_spite_of_a_veto(b):  # noqa: F811
    jid = put(b, "his")
    b.veto(jid, "总核对 agent 发现问题，没有提交：x")
    assert not manager.queue(b, [jid], who=manager.AUTO, cleared=True)[0] and "x" in manager.queue(b, [jid])[1][0] and b.vetoed(jid)  # 程序排的不算
    assert b.user_move(jid, board.QUEUED) and not b.vetoed(jid)


def test_jobs_held_back_dont_stop_the_line(b, monkeypatch):  # noqa: F811
    import apply_jobs
    ids, ran = [put(b, f"co{n}") for n in range(8)], []
    for jid in ids[:7]:
        b.veto(jid, "总核对 agent 发现问题，没有提交：x")
    for jid in ids:
        b.move(jid, board.QUEUED, "别的路")
    monkeypatch.setattr(apply_jobs.runner, "run_apply", lambda db, mode, ids=None, **kw: ran.append(ids[0]) or [(db.get(ids[0]), apply_jobs.runner.Outcome("submitted", "ok", [], [], "u"))])
    apply_jobs.run("submit", 99)
    assert ran == [ids[7]]


def test_nobody_at_the_window_is_known_by_every_wording():
    for said in ("人机验证 5 分钟内没有完成，申请没有提交", "5 分钟内没有过真人验证，没有投", "5 分钟内没有点“我是真人”，申请没有提交", "5 分钟内没有点登录页的“我是真人”"):
        assert together.AWAY.search(said)
    assert not together.AWAY.search("Acme 的验证邮件 3 分钟内没有收到")


def settle(jid, status, reason=""):
    with closing(board.Board()) as own:  # 每一路是另一个线程，各开各的
        own.move(jid, status, "投递 agent", reason, only_from=(board.QUEUED,))


def test_several_are_filled_at_once_but_never_two_of_one_company_or_of_a_site_that_takes_one(b):  # noqa: F811
    """六路同时填：同一家公司、Workday 同一时间只有一份；全都投到，每个只投一次。"""
    want = (("Acme", "bamboohr"), ("Acme", "bamboohr"), ("Globex", "jazzhr"), ("Initech", "workday"), ("Umbrella", "workday"), ("Hooli", "dayforce"))
    jobs = [dict(b.get(put(b, f"job{n}", company=c, ats=a, url=f"https://{c}.wd5.myworkdayjobs.com/{n}"))) for n, (c, a) in enumerate(want)]
    lock, busy, most, ran = threading.Lock(), [], [], []

    def run(cmd):
        r = next(j for j in jobs if j["id"] == cmd[-1])
        with lock:
            clash = [x["title"] for x in busy if x["company"] == r["company"] or x["ats"] == r["ats"] == "workday"]
            busy.append(r), most.append(len(busy)), ran.append((r["id"], clash))
        time.sleep(0.15)
        with lock:
            busy.remove(r)
        settle(r["id"], board.DONE)
    together.go(jobs, run, lanes=6)
    assert sorted(ran) == sorted((j["id"], []) for j in jobs) and max(most) >= 3


def test_no_lane_queues_for_a_system_that_is_full(b):  # noqa: F811
    """网站限速同一个系统最多 4 份：第五路不去干等，投别的系统。"""
    jobs = [dict(b.get(put(b, f"job{n}", company=f"Co{n}", ats="bamboohr" if n < 8 else "dayforce"))) for n in range(10)]
    lock, busy, seen = threading.Lock(), [], []

    def run(cmd):
        r = next(j for j in jobs if j["id"] == cmd[-1])
        with lock:
            busy.append(r["ats"]), seen.append(tuple(busy))
        time.sleep(0.15)
        with lock:
            busy.remove(r["ats"])
        settle(r["id"], board.DONE)
    together.go(jobs, run, lanes=6)
    assert len(seen) == 10 and max(x.count("bamboohr") for x in seen) == 4 and "dayforce" in seen[5]


def test_when_nobody_clicks_no_lane_takes_another_one(b):  # noqa: F811
    jobs, ran = [dict(b.get(put(b, f"co{n}", ats="bamboohr"))) for n in range(8)], []

    def run(cmd):
        ran.append(cmd[-1])
        time.sleep(0.1)
        settle(cmd[-1], board.MANUAL, "5 分钟内没有点“我是真人”，申请没有提交")
    together.go(jobs, run, lanes=3)
    assert len(ran) == 3 and all(b.get(j)["status"] == board.MANUAL for j in ran)
    assert {r["id"] for r in together.waiting(b, {**PLAN, "同一家公司一共最多": 5})} == {j["id"] for j in jobs}  # 都还在名单里


def test_the_window_that_did_not_come_forward_counts_as_nobody_there(b):  # noqa: F811
    import apply_jobs
    from jobagent.apply import person
    assert together.AWAY.search(person.AWAY) and apply_jobs.ONLY_PERSON.search(person.AWAY) and together.NEEDS_HIM.search(person.AWAY)
