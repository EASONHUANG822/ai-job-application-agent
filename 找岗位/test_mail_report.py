"""邮件汇报：不联网，不读真实邮箱，不碰真实数据。"""
import plistlib
from datetime import datetime

import board
import mail_report
import pytest
from jobagent.db import DB
from test_board import b, job  # noqa: F401

NOW = datetime(2026, 12, 24, 9, 0)
SINCE = datetime(2026, 12, 23, 9, 0)


@pytest.fixture
def adb(tmp_path):
    db = DB(tmp_path / "jobs.db")
    yield db
    db.close()


def mail(db, n, kind, subject, received="2026-12-23T17:30:00-06:00", company="", sender="x@us.greenhouse-mail.io", **more):
    row = {"action": 0, "deadline": "", "link": "", "summary": "", "status": "closed", **more}
    db.conn.execute("INSERT INTO inbox_items (msg_id, received, sender, subject, company, kind, action, deadline, link, summary, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (n, received, sender, subject, company, kind, *(row[k] for k in ("action", "deadline", "link", "summary", "status"))))
    db.conn.commit()


def put(b, name, status, at="2026-12-23T17:28:00"):  # noqa: F811
    jid = job(b, name, status, "greenhouse")
    b.conn.execute("UPDATE jobs SET company = ?, title = 'Data Intern', status_at = ? WHERE id = ?", (name, at, jid))
    return jid


def test_report_says_what_to_do_what_was_sent_and_the_rest(b, adb):  # noqa: F811
    put(b, "Acme Robotics", board.DONE)
    mail(adb, "1", "assessment", "Assessment", company="Globex", action=1, status="open", deadline="2026-12-26", summary="完成测评", link="https://test.example/a")
    mail(adb, "2", "applied", "Thank you for applying to Acme Robotics")
    mail(adb, "3", "applied", "Thank you for applying to Initech")
    mail(adb, "4", "rejection", "Update", company="Hooli", summary="不再推进")
    mail(adb, "5", "other", "Weekly", sender="News <n@substack.com>")  # 和哪家的申请都没关系
    mail(adb, "6", "applied", "Thank you for applying to Umbrella", received="2026-12-20T10:00:00-06:00")  # 上次已经汇报过
    r = mail_report.report(adb, b, SINCE, NOW)
    (todo,), sent, (news,) = r[mail_report.TODO], r[mail_report.SENT], r[mail_report.NEWS]
    assert "Globex" in todo["text"] and "还有 2 天" in todo["note"] and todo["urgent"] and todo["link"]
    assert [x["text"].split(" ", 2)[2] for x in sent] == ["Acme Robotics — Data Intern", "Initech"] and sent[1]["note"] and not sent[0]["note"]
    assert "Hooli" in news["text"] and r["total"] == 3 and not r[mail_report.CHECK]
    text = mail_report.as_text(r)
    assert "邮箱里要你做的 1 件" in text and "Umbrella" in text.splitlines()[-1]  # 累计名单里仍然有


def test_mismatches_are_only_reported(b, adb):  # noqa: F811
    lost, stuck = put(b, "Lost Mail", board.DONE), put(b, "Stuck", board.MANUAL)
    put(b, "Just Now", board.DONE, "2026-12-24T08:30:00"), put(b, "Not Sent", board.FAILED), put(b, "Own", board.BY_HAND, "2026-12-23")
    mail(adb, "0", "applied", "Thank you for applying to Early", received="2026-12-01T10:00:00-06:00")
    mail(adb, "1", "applied", "Thank you for applying to Stuck")
    r = mail_report.report(adb, b, SINCE, NOW)
    assert [x["text"].split(" — ")[0] for x in r[mail_report.CHECK]] == ["Lost Mail", "Stuck"]
    assert "不要重投" in r[mail_report.CHECK][0]["text"] and "不要再投" in r[mail_report.CHECK][1]["text"]
    assert (b.get(lost)["status"], b.get(stuck)["status"]) == (board.DONE, board.MANUAL)  # 状态不动


def test_page_escapes_mail_text_and_drops_odd_links(b, adb):  # noqa: F811
    for n, link in (("1", "javascript:alert(1)"), ("2", 'https://ok.example/"><script>')):
        mail(adb, n, "task", f"Task {n}", company=f"<script>x{n}</script>", action=1, status="open", link=link)
    page = mail_report.as_html(mail_report.report(adb, b, SINCE, NOW, unread=["new@example.com"]))
    assert "<script>" not in page and "javascript:" not in page and "打开 ok.example" in page and "new@example.com" in page


def test_same_day_rerun_covers_the_same_time(tmp_path, monkeypatch):
    monkeypatch.setattr(mail_report, "OUT", tmp_path)
    first = mail_report.since_last(NOW.date())
    assert (datetime.now() - first).days == mail_report.FIRST_DAYS
    (tmp_path / "2026-12-23.md").write_text("昨天"), (tmp_path / "2026-12-24.md").write_text("今天早些时候")
    import os
    os.utime(tmp_path / "2026-12-23.md", (SINCE.timestamp(),) * 2)
    assert mail_report.since_last(NOW.date()) == SINCE


def test_schedule_only_runs_the_report(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(mail_report, "PLIST", tmp_path / "a.plist")
    monkeypatch.setattr(mail_report, "OUT", tmp_path / "out")
    monkeypatch.setattr(mail_report.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    mail_report.install()
    got = plistlib.loads((tmp_path / "a.plist").read_bytes())
    assert got["ProgramArguments"][-2:] == [str(mail_report.HERE / "mail_report.py"), "--daily"] and got["StartCalendarInterval"]["Hour"] == 9
    assert not any("submit" in str(c) for c in calls)


def test_totals_count_the_board_and_the_mail(b, adb):  # noqa: F811
    put(b, "Acme", board.DONE), put(b, "Own", board.BY_HAND, "2026-12-23"), put(b, "Not Sent", board.FAILED)
    mail(adb, "1", "applied", "Thank you for applying to Acme")
    mail(adb, "2", "rejection", "Update", company="Hooli")
    r = mail_report.report(adb, b, SINCE, NOW)
    assert [n for _, n, _ in r["totals"]] == [2, 1, 0, 1]
    assert "一共投了<b>2</b>" in mail_report.as_html(r)
    assert 'http-equiv="refresh"' in mail_report.as_html(r, live=True) and 'http-equiv="refresh"' not in mail_report.as_html(r)


def test_interviews_already_booked_come_first(b, adb):  # noqa: F811
    """约好的不再是待办，但要列在最上面，直到那天过去。"""
    mail(adb, "1", "completed", "You're scheduled for an interview with GLOBEX", company="GLOBEX", deadline="2026-12-25", summary="第一次的时间")
    mail(adb, "2", "completed", "Your interview with Globex is confirmed", company="Globex", deadline="2026-12-25", summary="面试改到 11:30", received="2026-12-23T20:00:00-06:00")
    mail(adb, "3", "completed", "Interview scheduled", company="Initech", deadline="2026-12-20", summary="已经过去的")
    mail(adb, "4", "completed", "Thank you for completing your assessment", company="Hooli", deadline="2026-12-28", summary="测评已完成")
    mail(adb, "5", "interview", "Virtual interview invitation", company="Umbrella", deadline="2026-12-30", summary="请点击链接预约线上面试", action=1, status="open")
    mail(adb, "6", "interview", "Interview scheduled", company="Acme", deadline="", summary="没写日期")
    r = mail_report.report(adb, b, SINCE, NOW)
    (meet,) = r[mail_report.MEET]
    assert "改到 11:30" in meet["text"] and "明天" in meet["note"] and meet["urgent"]
    text = mail_report.as_text(r)
    assert text.index(mail_report.MEET) < text.index("## " + mail_report.TODO) and "约好的面试 1 场" in mail_report.headline(r)
    assert mail_report.MEET in mail_report.as_html(r)


def test_nothing_booked_shows_no_empty_heading(b, adb):  # noqa: F811
    assert mail_report.MEET not in mail_report.as_text(mail_report.report(adb, b, SINCE, NOW))


def test_a_name_is_compared_with_each_firm_once(monkeypatch):
    said = []
    monkeypatch.setattr(mail_report, "_met", {}), monkeypatch.setattr(mail_report, "same_company", lambda a, b: said.append((a, b)) or b.startswith(a))
    assert mail_report._same_as("Acme", {"Acme Corp", "Beta"}) == {"Acme Corp"} and len(said) == 2
    assert mail_report._same_as("Acme", {"Acme Corp", "Beta", "Acme Labs"}) == {"Acme Corp", "Acme Labs"} and len(said) == 3
    assert mail_report._same_as("Acme", {"Beta"}) == set() and len(said) == 3
