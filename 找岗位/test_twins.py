"""同一个岗位只投一条。不联网，不碰真实数据，公司都是编的。"""
from test_board import b  # noqa: F401, I001  最先导入：它把资料夹换成临时的
from test_manager import PLAN, put

import apply_jobs
import board
import manager
import pytest
import rounds
import together
import twins

WD = "https://acme.wd1.myworkdayjobs.com/careers/job/Austin/Data-Intern_"
DAY = "https://jobs.dayforcehcm.com/en-US/{}/candidateportal/jobs/"
PAYCOM = "https://www.paycomonline.net/v4/ats/web.php/portal/{}/jobs/118204"
CSOD = "https://{}.csod.com/ux/ats/careersite/4/"
ORACLE = "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_3/job/"
TEXT = " ".join(f"duty{n} report{n % 7} team{n % 11}" for n in range(80))
OTHER = " ".join(f"audit{n} ledger{n % 5} close{n % 9}" for n in range(80))


def one(jid, company="Acme", title="Data Intern", location="Austin, TX", url="", jd=TEXT):
    return {"id": jid, "company": company, "title": title, "location": location, "url": url or f"https://boards.example/{jid}", "jd": jd}


def same(x, y):
    which = twins.groups([x, y])
    return which(x) == which(y)


HALF, MOSTLY = (" ".join(TEXT.split()[:n]) + " " + OTHER for n in (140, 200))  # 一多半、八成和 TEXT 一样


def test_a_portal_rewrote_the_posting():
    """州政府的招聘门户：公司名写的是门户，启事改写过一段。公司名在标题里，或者在正文里出现过两次，才算。"""
    its = {"company": "ACME", "title": "ACME Summer Program – Enterprise IT Internship", "jd": TEXT}
    portal = {"company": "State Jobs", "title": "ACME Summer Program – Enterprise IT Internship", "location": "Austin, Texas", "jd": HALF}
    assert same(one("x", **its), one("y", **portal))
    assert not same(one("x", **its), one("y", **portal | {"location": "Boston, MA"}))  # 城市对不上
    assert not same(one("x", **its), one("y", **portal | {"jd": OTHER}))  # 正文是另一回事
    assert not same(one("x", **its), one("y", **portal | {"title": "ACME Summer Program – Data Internship"}))
    plain_title = {"title": "Marketing Internship"}
    assert same(one("x", **its | plain_title), one("y", **portal | plain_title | {"jd": f"Acme builds. {HALF} Join ACME today"}))
    assert not same(one("x", **its | plain_title), one("y", **portal | plain_title))  # 正文里没有这家公司
    assert not same(one("x", **its | plain_title), one("y", **portal | plain_title | {"jd": f"We sell to Acme. {HALF}"}))  # 只提了一次：可能是客户
    its, portal = its | plain_title, portal | plain_title | {"jd": MOSTLY}  # 八成一样：公司名写成什么都算（GDIT 在总表里是全称）
    assert same(one("x", **its), one("y", **portal))
    assert not same(one("x", **its), one("y", **portal | {"title": "Marketing Internship II"}))
    assert not same(one("x", **its), one("y", **portal | {"location": "Boston, MA"}))


@pytest.mark.parametrize(("x", "y"), [
    ({}, {"title": "Data Intern - Austin, TX (Summer 2027)"}),  # 标题多了城市和季节
    ({"company": "Acme"}, {"company": "Acme Travel Stops"}),  # 公司名写法不同
    ({"title": "Research Intern"}, {"company": "Acme Group", "title": "Research Intern – Summer 2027", "location": "Dallas, TX; Austin, TX"}),
    ({"company": "Acme"}, {"company": "Beta Holdings", "location": "Remote"}),  # 母公司名下也挂了一条；没写城市的不算对不上
    ({"location": "Austin, TX"}, {"location": "Boston, MA"}),  # 同公司同标题，两个城市各挂一条
    ({"url": WD + "R1154684", "title": "Planning Intern"}, {"url": WD + "R1154684-1", "title": "Supply Chain Intern", "company": "acme.wd1.myworkdayjobs.com", "jd": OTHER}),  # 同一个编号
    ({"url": WD + "JR101591"}, {"url": "https://wd1.myworkdaysite.com/en-US/recruiting/acme/careers/job/Austin/Intern_JR101591/apply/applyManually?source=x", "title": "Quant Intern", "jd": ""}),
    ({"url": WD + "R1", "jd": "short"}, {"url": WD + "R2", "jd": "text"}),  # 正文太短，说不准：照旧按同公司同标题算
    ({"url": ORACLE + "14781", "title": "Analyst"}, {"url": ORACLE.replace("acme", "acme-dev5") + "14781/apply/email", "company": "ACMEBM", "title": "Service Intern", "jd": "short"}),  # 同一家的另一个网址
    ({"url": ORACLE + "171532", "title": "Quant Strats Summer Analyst"}, {"url": "https://careers.acme.com/roles/171532?type=students", "title": "Strategist Intern", "jd": OTHER}),  # 两个网站，同公司同编号
    ({"url": ORACLE + "210803936", "jd": "short"}, {"url": "https://jobs.beta.com/job/Data-Intern-Austin/210803936/", "company": "Beta"}),  # 编号和标题一样，有一条没正文
    ({"url": "https://careers.acme.com/gb/en/apply?jobSeqNo=ACMEGBJR101596EXTERNALENGB&step=1", "title": "Quant", "jd": ""}, {"url": WD + "JR101596", "title": "Strategy Intern"}),
    ({"url": CSOD.format("acme") + "requisition/90768/application?c=acme", "title": "Business Analytics Intern, Hair", "jd": ""}, {"url": CSOD.format("acme") + "home/requisition/90768?c=acme&source=x", "title": "Business Analytics Intern", "jd": ""}),
    ({"url": "https://acme.applytojob.com/apply/jobs/details/LjpaOqetOU", "title": "Full Stack Engineering Intern"},  # JazzHR 的两种链接
     {"url": "https://acme.applytojob.com/apply/LjpaOqetOU/Full-Stack-Engineering-Intern", "title": "Full Stack Engineer Intern", "jd": OTHER}),
    ({"url": "https://acme.clearcompany.com/careers/jobs/8b425b51-f476-aba3-c98b-5010c0a61973/apply?source=x", "title": "Software Engineer Intern"},
     {"url": "https://apply.clearcompany.com/acme?jobId=8B425B51-f476-aba3-c98b-5010c0a61973", "title": "Web Development Intern", "company": "Acme Development", "jd": OTHER}),
    ({"url": "https://careers.acme.com/jobs/619654-operations-analyst-intern", "title": "Operations Analyst Intern", "company": "Acme.com"},
     {"url": "https://careers.acme.com/jobs/619654-operations-analyst-intern?ats=teamtailor", "title": "Robot Operations Analyst Intern", "company": "Acme Robotics", "jd": OTHER}),  # 有的带记号，有的没带
    ({"url": DAY.format("acme") + "2977", "title": "Web Applications Intern"},
     {"url": DAY.format("ACME").replace("candidateportal", "CANDIDATEPORTAL") + "2977/apply", "title": "Web Applications - 2027 Marketing Intern", "company": "Acme Group", "jd": OTHER}),  # 编号只有四位，网址大小写不同
    ({"title": "Data Intern (Summer 2027)", "location": "纽约", "jd": "自己投的，没有正文"}, {"title": "Data Intern", "location": "New York, NY"}),  # 他自己投过的常常没正文
])
def test_the_same_job_is_recognised_however_it_is_listed(x, y):
    assert same(one("x", **x), one("y", **y)) and same(one("y", **y), one("x", **x))


@pytest.mark.parametrize(("x", "y"), [
    ({}, {"title": "Finance Intern"}),
    ({"company": "Acme"}, {"company": "Beta", "location": "Boston, MA"}),  # 别家的，城市也不同
    ({"company": "Acme"}, {"company": "Beta", "jd": OTHER}),
    ({"title": "Data Intern - Summer 2027"}, {"title": "Data Intern - Fall 2027"}),  # 季节不同
    ({"title": "Data Intern 2026"}, {"title": "Data Intern 2027"}),
    ({"url": WD + "R1112"}, {"url": WD + "R1156", "jd": OTHER}),  # 标题一样，编号和正文都不同：是两个岗位
    ({"url": WD + "R2026-5", "title": "A Intern"}, {"url": WD + "R2026-7", "title": "B Intern", "jd": OTHER}),  # 年份后面的数字不是多挂的那种 -1
    ({"url": WD + "R77123", "title": "A Intern"}, {"url": WD.replace("acme", "beta") + "R77123", "company": "Beta", "title": "B Intern"}),  # 两家公司正好用了同一个号
    ({"url": CSOD.format("acme") + "requisition/3731/application?c=acme", "title": "A Intern"}, {"url": CSOD.format("beta") + "requisition/3731/application?c=beta", "company": "Beta", "title": "B Intern", "jd": OTHER}),
    ({"url": WD + "R77", "jd": ""}, {"url": WD.replace("acme", "beta") + "R77", "company": "Beta", "jd": ""}),  # 编号太短，两家都可能有
    ({"url": DAY.format("acme") + "11697", "title": "A Intern"}, {"url": DAY.format("beta") + "11697", "company": "Beta", "title": "B Intern", "jd": OTHER}),  # 几家公司共用一个网址，编号各编各的
    ({"url": DAY.format("acme") + "2977", "title": "A Intern"}, {"url": DAY.format("acme") + "3025", "title": "B Intern", "jd": OTHER}),
    ({"url": DAY.format("acme") + "2977", "title": "A Intern"}, {"url": DAY.format("beta") + "2977", "company": "Beta", "title": "B Intern", "jd": OTHER}),
    ({"url": PAYCOM.format("AAA"), "title": "A Intern"}, {"url": PAYCOM.format("BBB"), "company": "Beta", "title": "B Intern", "jd": OTHER}),
    ({"url": WD + "R77123"}, {"url": WD.replace("acme", "beta") + "R77123", "company": "Beta", "jd": OTHER}),  # 标题也正好一样，正文不是一回事
    ({"title": "Summer Intern", "jd": ""}, {"title": "Summer Internship 2027"}),  # 标题里没有说是做什么的，又没正文：不敢说是同一个
])
def test_different_jobs_stay_different(x, y):
    assert not same(one("x", **x), one("y", **y))


def test_three_listings_are_one_job_and_unknown_ids_stand_alone():
    rows = [one("a"), one("b", location="Boston, MA"), one("c", company="Acme Group", title="Data Intern (Summer 2027)", location="Boston, MA")]
    which = twins.groups(rows)
    assert len({which(r) for r in rows}) == 1 and which({"id": "new"}) == "new"


def listed(b, name, **cols):  # noqa: F811
    return put(b, name, **{"company": "Acme", "title": "Data Intern", "location": "Austin, TX", "jd": TEXT, **cols})


def test_neither_line_picks_a_second_listing_of_a_job_that_went_out(b):  # noqa: F811
    listed(b, "sent", status=board.DONE)
    twin, other = listed(b, "twin", company="Acme Group", title="Data Intern (Summer 2027)"), listed(b, "other", company="Beta", title="Risk Intern", jd=OTHER)
    plan = {**PLAN, "同一家公司一共最多": 9, "同一家公司一次最多": 9}
    assert [r["id"] for r in manager.pick(b, plan, 9)] == [other] and manager.stock(b, plan) == 1
    b.conn.execute("UPDATE jobs SET ats = 'workday', url = ? || id WHERE id IN (?, ?)", (WD + "R", twin, other))
    plan["Workday进得去的机房"] = ["wd12"]
    assert [r["id"] for r in together.waiting(b, plan, "workday")] == [other]  # Workday 那两路以前完全不查
    b.conn.execute("DELETE FROM jobs WHERE status = ?", (board.DONE,))
    b.conn.execute("UPDATE jobs SET company = 'Acme Holdings', title = 'Data Intern', jd = ? WHERE id = ?", (TEXT, other))
    assert len(together.waiting(b, plan, "workday")) == 1  # 两条都还没投：名单里只列一条


def sending(b, monkeypatch):  # noqa: F811
    ran = []
    monkeypatch.setattr(apply_jobs.runner, "run_apply", lambda db, mode, ids=None, **kw: ran.append(ids[0]) or [(db.get(ids[0]), apply_jobs.runner.Outcome("submitted", "ok", [], [], "u"))])
    return ran


@pytest.mark.parametrize("before", [board.DONE, board.UNSURE, board.BY_HAND])
def test_the_entry_stops_a_second_listing_whatever_road_it_came_by(b, monkeypatch, before):  # noqa: F811
    sent, twin = listed(b, "sent", status=before), listed(b, "twin", company="Acme Group", title="Data Intern (Summer 2027)")
    ran = sending(b, monkeypatch)
    b.move(twin, board.QUEUED, "别的路")
    apply_jobs.run("submit", 9)
    now = b.get(twin)
    assert not ran and now["status"] == board.DROPPED and sent in now["reason"] and before in now["reason"]


def test_a_listing_waits_while_its_twin_is_being_sent(b, monkeypatch):  # noqa: F811
    first, twin = listed(b, "first"), listed(b, "twin", company="Acme Group")
    ran = sending(b, monkeypatch)
    monkeypatch.setattr(apply_jobs, "catch_up", lambda *a: None)  # 那一条是另一路正在投的，不是中断了的
    b.move(first, board.QUEUED, "别的路"), b.move(first, board.APPLYING, "别的路"), b.move(twin, board.QUEUED, "别的路")
    apply_jobs.run("submit", 9)
    assert not ran and b.get(twin)["status"] == board.QUEUED  # 那条要是没投成，这条还能投
    b.move(first, board.DONE, "别的路")
    apply_jobs.run("submit", 9)
    assert not ran and b.get(twin)["status"] == board.DROPPED


def test_two_queued_listings_send_one(b, monkeypatch):  # noqa: F811
    ids = [listed(b, "first"), listed(b, "twin", company="Acme Group")]
    ran = sending(b, monkeypatch)
    for jid in ids:
        b.move(jid, board.QUEUED, "别的路")
    apply_jobs.run("submit", 9)
    assert len(ran) == 1 and sorted(b.get(j)["status"] for j in ids) == sorted([board.DONE, board.DROPPED])


def test_he_can_still_send_it_after_reading_why(b, monkeypatch):  # noqa: F811
    sent, twin = listed(b, "sent", status=board.DONE), listed(b, "twin", company="Acme Group")
    ran = sending(b, monkeypatch)
    for n in range(2):  # 第一次拦下并写明是和哪一条重复；放回来再点一次，听他的
        assert b.user_move(twin, board.QUEUED) and sent != twin
        apply_jobs.run("submit", 9)
        assert len(ran) == n and b.get(twin)["status"] == (board.DONE if n else board.DROPPED)
        b.user_move(twin, board.NEW)


def test_a_dropped_listing_still_links_the_other_two(b):  # noqa: F811
    listed(b, "sent", status=board.DONE, title="Data Intern", url=WD + "R12345", location="Austin, TX")
    middle = listed(b, "middle", company="Acme Group", title="Data Intern", url=WD + "R12345-1", location="Austin, TX")
    last = listed(b, "last", company="Acme Group", title="Data Intern", location="Boston, MA", jd=OTHER)
    b.move(middle, board.DROPPED, "投递 agent", f"和 x（Acme，投递成功）{manager.SAME}")
    assert not manager.pick(b, {**PLAN, "同一家公司一共最多": 9}, 9) and manager.sent_twin(b, last)


def test_waiting_once_is_not_being_told(b, monkeypatch):  # noqa: F811
    """等过另一条一次，他并没见过“重复了”：他后来只说再投一次，照样先拦下来告诉他。"""
    first, twin = listed(b, "first"), listed(b, "twin", company="Acme Group")
    ran = sending(b, monkeypatch)
    monkeypatch.setattr(apply_jobs, "catch_up", lambda *a: None)
    b.move(first, board.QUEUED, "别的路"), b.move(first, board.APPLYING, "别的路"), b.move(twin, board.QUEUED, "别的路")
    apply_jobs.run("submit", 9)
    assert manager.SAME in b.get(twin)["reason"]
    b.move(first, board.DONE, "别的路"), b.move(twin, board.NEW, "别的路"), b.user_move(twin, board.QUEUED)
    apply_jobs.run("submit", 9)
    assert not ran and b.get(twin)["status"] == board.DROPPED


def test_his_yes_is_kept_when_the_site_was_resting(b, monkeypatch):  # noqa: F811
    listed(b, "sent", status=board.DONE)
    twin = listed(b, "twin", company="Acme Group")
    ran = sending(b, monkeypatch)
    b.user_move(twin, board.QUEUED)
    apply_jobs.run("submit", 9)  # 拦下，写明重复
    b.user_move(twin, board.NEW), b.user_move(twin, board.QUEUED)  # 他看了，还要投
    b.move(twin, board.APPLYING, "投递 agent"), b.move(twin, board.QUEUED, "投递 agent", "网站在休息")
    apply_jobs.run("submit", 9)
    assert ran == [twin]


@pytest.mark.parametrize("lane", ["rounds", "together"])
def test_waiting_for_a_twin_is_not_the_site_resting(b, monkeypatch, tmp_path, lane):  # noqa: F811
    """同一个岗位的另一条正在投，这条放回去等：那一路接着投下一家，不歇半小时。"""
    first, cols = listed(b, "first"), {"ats": "workday", "jd": OTHER}
    twin, more = listed(b, "twin", company="Acme Group", **{**cols, "jd": TEXT}, url=WD.replace("wd1", "wd12") + "R1234"), listed(b, "more", company="Beta", title="Risk Intern", **cols, url=WD.replace("acme.wd1", "beta.wd12") + "R9999")
    ran = sending(b, monkeypatch)
    monkeypatch.setattr(apply_jobs, "catch_up", lambda *a: None)
    b.move(first, board.QUEUED, "别的路"), b.move(first, board.APPLYING, "别的路")

    def send(jid):
        apply_jobs.run("submit", 99, jid, systems=("workday",))
        return type("P", (), {"wait": lambda self: 0, "returncode": 0})()

    if lane == "together":
        together.go([dict(b.get(twin)), dict(b.get(more))], run=lambda cmd: send(cmd[cmd.index("--id") + 1]), here=False)
    else:
        b.move(twin, board.QUEUED, "大总管"), b.move(more, board.QUEUED, "大总管")
        monkeypatch.setattr(rounds, "HERE", tmp_path), monkeypatch.setattr(rounds, "MARK", tmp_path / "no"), monkeypatch.setattr(rounds, "say", lambda *a: None)
        monkeypatch.setattr(rounds, "cleared", lambda: None), monkeypatch.setattr(rounds, "save", lambda **k: pytest.fail(f"歇了：{k}"))
        monkeypatch.setattr(manager, "load_plan", lambda: {**PLAN, "同一家公司一共最多": 9, "同一家公司一次最多": 9, "Workday进得去的机房": ["wd12"], "每天投几个": 99, "投之前给我看一眼名单": False})
        monkeypatch.setattr(rounds, "program", lambda name, *args: send(args[args.index("--id") + 1]))
        rounds.workday()
    assert ran == [more] and b.get(twin)["status"] in (board.QUEUED, board.NEW)
