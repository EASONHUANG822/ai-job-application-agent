"""第 59 批质检：过了截止日期的也投、拒绝过程序的网站不再去。不联网，不碰真实数据。"""
import pytest
from test_board import b, job  # noqa: F401,I001 - 先导入：它把资料夹换成临时的
from test_manager import PLAN, put
from test_rounds import lane, r  # noqa: F401

import board
import manager
import real_site
from jobagent import config

PAST, CLOSED = "2026-12-01", "岗位已关闭或不再接受申请"
ids = lambda b, n=99, **plan: [x["id"] for x in manager.pick(b, {**PLAN, **plan}, n, "2026-12-23")]  # noqa: E731


def test_a_job_past_its_date_never_takes_the_place_of_another(b):  # noqa: F811
    """同一家的位置、今天的名额、同一个岗位的两条：都先给没过期的，哪怕过期的更合适、更新、试填也通过了。"""
    good = {"fit": 99, "sponsor": "A", "found_at": "2026-12-23", "trial": "12-22 10:00 试填完成", "deadline": PAST}
    old, fresh = put(b, "old", **good), put(b, "fresh", fit=10, found_at="2026-11-01")
    other = put(b, "other", fit=10, deadline="2026-12-23")  # 今天截止的不算过期
    assert ids(b) == [other, fresh, old] and ids(b, 2) == [other, fresh]
    b.conn.execute("UPDATE jobs SET company = 'Same' WHERE id IN (?, ?)", (old, fresh))
    assert ids(b) == [other, fresh]  # 同一家一次一个
    b.conn.execute("UPDATE jobs SET title = 'Data Intern', location = 'Austin, TX' WHERE id IN (?, ?)", (old, fresh))
    assert ids(b, 同一家公司一次最多=5) == [other, fresh]  # 同一个岗位只投没过期的那条


def test_one_that_turned_out_closed_is_not_picked_again(b):  # noqa: F811
    old = put(b, "old", deadline=PAST)
    b.move(old, board.QUEUED, "x"), b.move(old, board.APPLYING, "x"), b.move(old, board.FAILED, "投递 agent", CLOSED)
    assert ids(b) == [] and manager.queue(b, [old], who=manager.AUTO)[0] == []


@pytest.mark.parametrize("deadline, reason, n", [(PAST, CLOSED, 0), ("", CLOSED, 3), ("2999-01-01", CLOSED, 3), (PAST, "程序出错：x", 3)])
def test_closed_pages_past_their_date_do_not_stop_the_line(b, deadline, reason, n):  # noqa: F811
    """过期的都排在最后，一个接一个关着：不是程序出错，不能让几路投递一起停。别的关着照旧算：页面认错了，也是这个样子。"""
    for i in range(manager.BRAKE):
        b.move(put(b, f"f{i}", status=board.APPLYING, deadline=deadline), board.FAILED, "投递 agent", reason)
    assert manager.bad_streak(b) == n


def test_a_closed_one_in_between_neither_counts_nor_ends_the_count(b):  # noqa: F811
    for i, (deadline, reason) in enumerate([("", "程序出错：x"), (PAST, CLOSED), ("", "程序出错：x"), (PAST, CLOSED), ("", "程序出错：x")]):
        b.move(put(b, f"f{i}", status=board.APPLYING, deadline=deadline), board.FAILED, "投递 agent", reason)
    assert manager.bad_streak(b) == manager.BRAKE


@pytest.mark.parametrize("deadline, all_of_them", [(PAST, True), ("", False)])
def test_nor_the_lane_for_workday(r, tmp_path, monkeypatch, deadline, all_of_them):  # noqa: F811
    import test_rounds
    jobs = {f"w{i}": board.NEW for i in range(5)}
    monkeypatch.setattr(test_rounds.Board, "get", lambda self, jid: {"status": self.jobs[jid], "deadline": deadline, "reason": CLOSED, "status_at": "2026-12-31T10:00:00"})
    went, _, said = lane(monkeypatch, tmp_path, jobs, dict.fromkeys(jobs, board.FAILED))
    assert (len(went), said) == ((5, "投完") if all_of_them else (3, "歇一会儿"))


def test_the_list_by_system_gives_the_places_to_those_still_open(b, monkeypatch):  # noqa: F811
    monkeypatch.setattr(manager, "load_plan", lambda: {"不投的公司": [], "同一家公司一共最多": 2, "拿不准也投的岗位": []})
    monkeypatch.setattr(config, "settings", lambda: {"applying": {}})
    put(b, "p0", ats="paylocity", fit=99, deadline=PAST, company="Many")
    here = [put(b, f"p{i}", ats="paylocity", fit=10, company="Many") for i in (1, 2)] + [put(b, "p3", ats="paylocity", fit=10, deadline=PAST, company="One")]
    assert sorted(x["id"] for v in real_site.ways(b).values() for x, _ in v) == sorted(here)


DOOR = "https://shut.fa.ocs.oraclecloud.com/hcmUI/job/{}"


@pytest.mark.parametrize("ats, url, stays", [("oracle", DOOR.format(2), True), ("oracle", "https://open.fa.ocs.oraclecloud.com/hcmUI/job/3", False), ("greenhouse", "https://boards.greenhouse.io/acme/jobs/4", False)])
def test_only_the_same_door_is_shut(b, ats, url, stays):  # noqa: F811
    put(b, "first", ats="oracle", url=DOOR.format(1), status=board.MANUAL, reason="网站拒绝程序访问（403），没有绕过，只能自己投")
    put(b, "gh", ats="greenhouse", url="https://boards.greenhouse.io/acme/jobs/5", trial="12-23 20:12 试填没完成：网站拒绝程序访问（403），只能自己投")  # 大家共用一个网址的系统，不看
    one = put(b, "one", ats=ats, url=url)
    for cleared in (False, True):
        done, why = manager.queue(b, [one], who=manager.AUTO, cleared=cleared)
        assert bool(done) is not stays and (not stays or "拒绝过程序" in why[0])
        b.conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (board.NEW, one))
    assert manager.queue(b, [one])[0]  # 本人点名的照放
