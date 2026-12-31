"""“以前投过我们公司没有”：总表里这一家投过的、没确认的、本人投的都算，正在填的不算；同一家同时只领一份。不联网，不碰真实数据。"""
from datetime import datetime

import apply_jobs
import board
import manager
import pytest
from jobagent import config, history, shared
from jobagent.apply import answers
from test_board import b, fake, job  # noqa: F401


def other(b, name, company, status, at="2026-12-20T10:00:00", url=None, title="Audit Intern"):  # noqa: F811
    jid = job(b, name, status=board.NEW)
    b.conn.execute("UPDATE jobs SET company = ?, status = ?, status_at = ?, title = ?, url = COALESCE(?, url) WHERE id = ?", (company, status, at, title, url, jid))
    return jid


@pytest.mark.parametrize("status, at, want", [
    (board.DONE, "2026-12-20T10:00:00", (datetime(2026, 12, 20, 10), "Audit Intern")),
    (board.BY_HAND, "2026-12-05", (datetime(2026, 12, 5), "Audit Intern")),  # 他投递表里写的那天
    (board.BY_HAND, "", (None, "")), (board.BY_HAND, "2026-12-20T10:00:00", (datetime(2026, 12, 20, 10), "")),
    (board.UNSURE, "2026-12-20T10:00:00", (datetime(2026, 12, 20, 10), "")), (board.APPLYING, "2026-12-20T10:00:00", None),
    (board.NEW, "2026-12-20T10:00:00", None), (board.QUEUED, "2026-12-20T10:00:00", None), (board.FAILED, "2026-12-20T10:00:00", None),
    (board.MANUAL, "2026-12-20T10:00:00", None), (board.DROPPED, "2026-12-20T10:00:00", None)])
def test_which_ones_count(b, status, at, want):  # noqa: F811
    mine = job(b, "acme")
    other(b, "x1", "Acme, Inc.", status, at), other(b, "x2", "Globex", board.DONE)
    assert manager.sent_there(b, b.get(mine)) == ([want] if want else [])


def test_the_same_careers_page_is_the_same_employer(b):  # noqa: F811
    """某公司投过以后，写成某公司 Electronics 的那份还答 No。"""
    mine = other(b, "a1", "Samsung Electronics", board.NEW, url="https://sec.wd3.myworkdayjobs.com/en-US/Careers/job/x/Intern_R1")
    other(b, "a2", "Samsung", board.DONE, url="https://sec.wd3.myworkdayjobs.com/Careers/job/y/Intern_R2")
    other(b, "a3", "Samson", board.DONE, url="https://samson.wd3.myworkdayjobs.com/Careers/job/y/Intern_R2")
    assert [title for _, title in manager.sent_there(b, b.get(mine))] == ["Audit Intern"]


def test_the_day_it_was_sent_not_the_day_it_was_confirmed(b):  # noqa: F811
    mine, one = job(b, "acme"), other(b, "x1", "acme", board.APPLYING)
    b.move(one, board.UNSURE, "t"), b.move(one, board.DONE, "t")
    b.conn.execute("UPDATE log SET at = '2026-12-21T08:00:00' WHERE job_id = ? AND new = ?", (one, board.UNSURE))
    assert manager.sent_there(b, b.get(mine)) == [(datetime(2026, 12, 21, 8), "Audit Intern")]


def test_the_company_was_on_his_own_list(b):  # noqa: F811
    mine = job(b, "acme")
    assert manager.sent_there(b, b.get(mine)) == []
    b.conn.execute("UPDATE jobs SET applied_before = 1")
    assert manager.sent_there(b, b.get(mine)) == [(None, "")]


def test_the_engine_is_told_before_each_job(b, monkeypatch):  # noqa: F811
    mine, seen = job(b, "acme"), []
    other(b, "x1", "Acme Inc", board.DONE)

    def run_apply(db, mode, ids=None, **kw):
        seen.append((answers.applied_before("acme", ""), answers.applied_note("acme")))
        return [(db.get(ids[0]), apply_jobs.runner.Outcome("failed", "x", [], [], "u"))]
    monkeypatch.setattr(answers, "also_sent", {})
    monkeypatch.setattr(apply_jobs.runner, "run_apply", run_apply)
    apply_jobs.run("submit", 99)
    assert seen == [(True, "December 20, 2026: Audit Intern")] and b.get(mine)["status"] != board.DONE
    assert set(answers.also_sent) == {history.company_key("acme")}
    b.conn.execute("DELETE FROM jobs WHERE company = 'Acme Inc'")
    apply_jobs.rehearse([mine])
    assert seen[1] == (False, "")


SEC = "https://sec.wd3.myworkdayjobs.com/en-US/Careers/job/x/"


def test_one_application_per_employer_at_a_time_whatever_it_is_called(b, monkeypatch):  # noqa: F811
    """别的程序正在填某公司：先投别家，某公司 Electronics 等它完了再领；这中间不算“投空了”。"""
    twin, free, calls = job(b, "zz"), job(b, "free"), []
    b.conn.execute("UPDATE jobs SET company = 'Samsung Electronics', url = ? WHERE id = ?", (SEC + "Intern_R1", twin))
    busy, waited = apply_jobs.one_at_a_time({"company": "Samsung", "url": SEC + "Other_R2", "ats": "workday"}), []
    monkeypatch.setattr(apply_jobs.time, "sleep", lambda s: waited.append(s) or busy.release())
    fake(monkeypatch, {"Samsung Electronics": "submitted", "free": "submitted"}, calls)
    assert apply_jobs.run("submit", 9) == 2 and waited
    assert [r["job_id"] for r in b.conn.execute("SELECT job_id FROM log WHERE new = ? ORDER BY n", (board.APPLYING,))] == [free, twin]


def test_the_place_is_free_again_after_every_outcome(b, monkeypatch):  # noqa: F811
    for name, status in (("a1", "submitted"), ("a2", "blocked"), ("a3", "failed")):
        jid = job(b, name)
        fake(monkeypatch, {name: status}, [])
        apply_jobs.run("submit", 9)
        again = apply_jobs.one_at_a_time(b.get(jid))
        assert again, name
        again.release()


def test_nothing_is_kept_when_the_job_itself_cannot_be_had(b):  # noqa: F811
    jid = job(b, "acme")
    with apply_jobs.closing(apply_jobs.DB(config.DB_PATH)) as adb:
        other = shared.hold("job-" + jid)
        assert apply_jobs.next_job(b, adb, None, set()) == (None, True)
        other.release()
        assert (firm := apply_jobs.one_at_a_time(b.get(jid)))  # 没领成，这一家的位置也放开了
        firm.release()
        assert apply_jobs.next_job(b, adb, None, set(), limit=0) == (None, True)
        got, mine = apply_jobs.next_job(b, adb, None, set())
        assert got["id"] == jid and apply_jobs.one_at_a_time(b.get(jid)) is None
        mine.release()
