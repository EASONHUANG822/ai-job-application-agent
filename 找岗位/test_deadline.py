"""读截止日期：例子是真实 JD 里出现过的写法，公司名去掉了。"""
from datetime import date

import board
import deadline
import panel
import pytest
from test_board import b, job  # noqa: F401

SEEN = date(2026, 12, 22)


@pytest.mark.parametrize("text,want", [
    ("Application Deadline: 01/08/2027 Position Overview", "2027-01-08"), ("Advert Closing Date: 18th December 2026 Please note", "2026-12-18"),
    ("Posting End Date: 1/1/27 Pay", "2027-01-01"), ("Application closes: Sunday, February 14th, 2027", "2027-02-14"),
    ("Posting closes 12/31/2026", "2026-12-31"), ("The application deadline: January 31st, 2027", "2027-01-31"),
    ("Application will close at 5 pm on January 29, 2027", "2027-01-29"), ("CLOSES ON Dec 31 2026", "2026-12-31"),
    ("Applications will be accepted until 11:59 p.m. ET on Monday, January 18th, 2027. Accepted interns", "2027-01-18"),
    ("closing the application window for this job opportunity on or before May 24, 2027", "2027-05-24"),
    ("时间：5–12月；截止2027-03-15", "2027-03-15"), ("2026-12-26 截止。", "2026-12-26"), ("Applications due January 15.", "2027-01-15"),
    # 不是截止日期的
    ("Deadline-driven, organized. Internship starts June 1, 2027", ""), ("Application Deadline: - Posted on: 24/11/2026", ""),
    ("Applications are reviewed weekly. The program runs June 1, 2027 to August 6, 2027", ""), ("Notification of Acceptance: April 5, 2027", ""),
    ("Applications close soon; interviews begin March 1, 2027", ""), ("Open until filled", ""), ("", "")])
def test_reads_only_real_deadlines(text, want):
    assert deadline.find(text, SEEN)[0] == want


def test_doubtful_source_is_marked_and_earliest_wins():
    assert deadline.find("第三方网站说 12 月 30 日截止，要核实。", SEEN) == ("2026-12-30", "要核实：12 月 30 日截止")
    assert deadline.find("Apply by March 1, 2027. Application deadline: February 1, 2027", SEEN)[0] == "2027-02-01"


def test_saved_and_sorted(b, monkeypatch):  # noqa: F811
    monkeypatch.setattr(panel, "running", lambda: [])
    late, soon, none, past = (job(b, n, board.NEW) for n in ("late", "soon", "none", "past"))
    for jid, jd, fit, at in ((late, "Application deadline: March 1, 2099", 50, 1), (soon, "Application deadline: March 1, 2098", None, 2),
                             (none, "Open until filled", 90, 4), (past, "", 70, 3)):
        year = {late: 2098, soon: 2097}.get(jid, 2026)
        b.conn.execute("UPDATE jobs SET jd = ?, fit = ?, found_at = ? WHERE id = ?", (jd, fit, f"{year}-12-2{at}T09:00:00", jid))
    assert deadline.update(b) == 2 and deadline.update(b) == 0
    b.conn.execute("UPDATE jobs SET deadline = '2020-01-01' WHERE id = ?", (past,))
    b.conn.execute("UPDATE jobs SET found_at = '2026-12-2' || (CASE id WHEN ? THEN 1 WHEN ? THEN 2 WHEN ? THEN 4 ELSE 3 END)", (late, soon, none))
    order = lambda how: [r["id"] for r in panel.show(b, "new", "", "", 0, "", how)["rows"]]  # noqa: E731
    assert order("deadline") == [soon, late, none, past]  # 没写的在后面，过期的最后，都不会隐藏
    assert order("fit") == [none, past, late, soon] and order("found") == [none, past, soon, late]
