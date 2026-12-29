"""投递表导入，和夏季 / 日常的判断：不联网，不碰真实数据。"""
import board
import panel
import pytest
import season
import sheet
from jobagent import config, history
from test_board import b, job  # noqa: F401


@pytest.mark.parametrize("title,jd,listed,want", [
    ("Data Intern - Summer 2027", "", [], "夏季实习"),
    ("Finance Intern (Year-Round)", "Full-time in the summer of 2027.", [], "日常实习"),
    ("Data Intern — Spring & Summer 2027", "", [], "夏季实习"),
    ("Risk Analyst, Summer 2027 (Co-op/Internship)", "", [], "夏季实习"),
    ("Data Intern", "10-15 hours/week during the school year and 30+ during the summer", ["Summer 2027"], "日常实习"),
    ("Data Intern", "Available for Summer 2027, with the potential to extend the internship part-time during the school year.", [], "夏季实习"),
    ("Data Intern", "available full-time from May or June until mid December.", ["Summer 2027", "Fall 2027"], "日常实习"),
    ("Data Intern", "The program runs June 7 – August 13, 2027.", [], "夏季实习"),
    ("Data Intern", "Internships generally run May through August. Co-op opportunities may run May through December.", [], "夏季实习"),  # An employer
    ("Data Intern", "starting on 3/2/27 with a maximum of 25 hours per week", [], "日常实习"),
    ("Data Intern", "This is a 37.5 hours per week role.", [], "时间没写明"),
    ("Data Intern", "Graduated within the past 12 months; apply once within a 6-month period.", [], "时间没写明"),
    ("Data Intern", "Write SQL.", ["Summer 2027"], "夏季实习"),
    ("Data Intern", "Write SQL.", ["Spring 2027", "Summer 2027"], "时间没写明"),
    ("Data Intern", "", ["N/A"], "时间没写明"),
    ("Data Intern", "Continue through the entire Summer term, full-time. On CPT, many students are limited to part-time during the academic year.", [], "夏季实习"),
    ("Data Intern", "there may be opportunities for full-time students to work as part-time interns during the school year in some countries.", [], "时间没写明"),
    ("Data Intern", "Hours Per Week: 40. Internships projected to be less than 20 hours per week are not eligible for medical benefits.", [], "时间没写明"),
    ("Data Intern", "dates are flexible, with an opportunity for PT during the school year and FT during the summer.", [], "夏季实习"),
    ("Data Intern", "This is a part-time internship of 8-16 hours per week.", [], "日常实习"),
    # 写明这份工作是兼职的；说以前兼过职、全职兼职都招、可以商量的不算
    ("Program Intern", "This is a part-time, in-person position at three schools.", [], "日常实习"),
    ("Marketing Intern", "Arrangement: Onsite Type: Part-Time Internship (Unpaid)", [], "日常实习"),
    ("Business Intern", "Foster’s & Co. | San Antonio, TX Part-Time Position ABOUT FOSTER’S: we offer shared workspace", [], "日常实习"),
    ("Business Intern", "Our staff hold a full-time job or OK part-time jobs too.", [], "时间没写明"),
    ("Business Intern", "This is a full-time internship. There is NO part-time position available.", [], "时间没写明"),
    ("Business Intern", "FULL-TIME OR part-time position", [], "时间没写明"),
    ("Data Intern", "*Employment Type* Part time *Shift* Day", [], "日常实习"),
    ("Data Intern", "We are searching for an unpaid part-time Information Systems Department Intern.", [], "日常实习"),
    ("Data Intern", "Paid internship. Part-time schedule with flexibility for classes.", [], "日常实习"),
    ("Data Intern", "This is a part-time position for the summer of 2027.", [], "夏季实习"),
    ("Data Intern", "Preferred: prior internship, part-time role, or project experience.", [], "时间没写明"),
    ("Data Intern", "Type: Part-time or full-time.", [], "时间没写明"),
    # 全职兼职都招的，哪种写法、哪个在前都不算；说的不是这份工作的也不算
    ("Data Intern", "Employment Type: Part-time, Full-time", [], "时间没写明"),
    ("Data Intern", "Job Type: Part Time | Full Time", [], "时间没写明"),
    ("Data Intern", "This is a part-time or full-time internship.", [], "时间没写明"),
    ("Data Intern", "This part-time or full-time position reports to the CFO.", [], "时间没写明"),
    ("Data Intern", "This is not a part-time internship.", [], "时间没写明"),
    ("Data Intern", "Full-time for 10 weeks. After it, there is a part-time role for top interns.", [], "时间没写明"),
    ("Data Intern", "Two years of part-time work or internship.", [], "时间没写明"),
    ("Data Intern", "FLSA status: Part-time employees are not eligible.", [], "时间没写明"),
    ("Data Intern", "Worked a full-time or part-time job while attending college.", [], "时间没写明"),
    ("Data Intern", "With the flexibility to consider a part-time schedule.", [], "时间没写明"),
    # 春季学期只是面试、修够学分的时间，开学后可能有兼职；真在春季学期上班的照旧
    ("Data Intern", "INTERVIEWS WILL BEGIN EARLY SPRING 2027 SEMESTER. Duration: 8 weeks, in office, full-time, summer 2027", [], "夏季实习"),
    ("Data Intern", "Full Time – Summer 2027. Must have completed 30 credit hours by the end of the spring 2027 semester.", [], "夏季实习"),
    ("Data Intern", "Join us in Summer 2027. Part-time opportunities during the academic year may be available upon return.", [], "夏季实习"),
    ("Data Intern", "This internship runs through the spring 2027 semester.", [], "日常实习"),
    ("Data Intern", "Interviews for the Spring 2027 internship will be held in December.", [], "日常实习"),
    ("Finance Intern", "Projects start in May 2027. There is potential for part-time work during the school year, with flexibility for remote work during the school year.", [], "夏季实习"),   # Menasha
    ("Finance Intern", "This is a summer internship with the potential of being extended. Able to work 20 hours a week during the school year.", [], "夏季实习"),   # Oshkosh
    ("Finance Intern", "This is an opportunity to work 20 hours a week during the school year.", [], "日常实习"),
    ("Data Intern", "The internship concludes at the end of the Spring 2027 semester.", [], "日常实习"),
    ("Data Intern", "Interns work during the school year. Interviews take place in the spring.", [], "日常实习"),
    ("Data Intern", "This is a part-time opportunity during the academic year; housing may be available.", [], "日常实习"),
    # 临时工、季节工、写着做几个月的，没写暑期就和日常实习一样
    ("Temporary Intern - Information Technology - Buffalo Valley, FT Day", "Answer the help desk.", [], "日常实习"),
    ("IT Intern- 6 Month Temporary Role, No Benefits", "Answer the help desk.", [], "日常实习"),
    ("Seasonal Operations Intern", "Answer the help desk.", ["Spring 2027", "Summer 2027"], "日常实习"),
    ("Seasonal Operations Intern", "Join us for the summer of 2027.", [], "夏季实习"),
    ("Temporary Data Intern", "Write SQL.", ["Summer 2027"], "夏季实习"),
    ("Temporary Summer Data Intern", "Write SQL.", [], "夏季实习"),
    ("Temporary Data Intern", "", [], "时间没写明"),  # JD 还没读到，读到了再说
    ("Data Intern (3 months)", "Write SQL.", [], "时间没写明"), ("Four-Month Data Internship", "Write SQL.", [], "时间没写明"),  # 三四个月就是一个暑假
    ("Data Intern - 10 Month", "Write SQL.", [], "日常实习"),
    ("Spatiotemporal Dynamics Intern", "Write SQL for 3 months of data.", [], "时间没写明")])
def test_season(title, jd, listed, want):
    assert season.classify(title, jd, listed)[0] == want


def row(company, title, url, tab="2027暑期实习", state="已投递", rejected=""):
    return {"company": company, "title": title, "url": url, "need": "SQL", "place": "St. Louis, MO；混合", "note": "", "site": "",
            "state": state, "rejected": rejected, "tab": tab, "term": sheet.TABS[tab], "row": 2}


@pytest.mark.parametrize("cell,title,when", [
    ("Analyst 2027（Job ID 386；待核实）", "Analyst 2027", "待核实"), ("Intern（105756；10–12周）", "Intern", "10–12周"),
    ("Analytics (Hybrid)：2027-06-15至08-19", "Analytics (Hybrid)", "2027-06-15至08-19"), ("BI Intern；2月–11月（10个月）；每周20小时", "BI Intern", "2月–11月（10个月）；每周20小时"),
    ("Data Quality Intern (Full Time)（4504169）；预计5月", "Data Quality Intern (Full Time)", "预计5月")])
def test_splits_the_cell(cell, title, when):
    got = sheet.tidy(row("Acme（待核实）", cell, "https://x.com/1"))
    assert (got["company"], got["title"], got["when"], got["location"]) == ("Acme", title, when, "St. Louis, MO")


def test_import_marks_applied_once(b):  # noqa: F811
    known, other = job(b, "Known", board.NEW), job(b, "Acme", board.NEW)
    url = b.get(known)["url"]
    jobs = [row("Known", "Data Intern", url.upper().replace("HTTPS", "https")),
            row("Acme（待核实）", "BI Intern（74177）；兼职", "https://careers.acme.com/9", "圣路易斯日常实习", "已提交（2026-12-21）")]
    assert sheet.add(b, jobs)["新加"] == 1 and len(b.rows()) == 3
    r = b.get(known)
    assert (r["status"], r["term"], r["status_at"], r["title"]) == (board.BY_HAND, "夏季实习", "", "Data Intern")  # 不当成今天投的
    new = next(r for r in b.rows(board.BY_HAND) if r["id"] != known)
    assert (new["company"], new["title"], new["term"], new["status_at"]) == ("Acme", "BI Intern", "日常实习", "2026-12-21")
    assert b.get(other)["status"] == board.NEW and b.get(other)["applied_before"] == 1  # 同一家的另一个岗位只提示
    assert b.conn.execute("SELECT DISTINCT who FROM log WHERE new = ?", (board.BY_HAND,)).fetchall()[0][0] == sheet.WHO
    hist = history.load(config.APPLICATIONS_CSV)
    assert hist.blocking_status("https://careers.acme.com/9", "Acme", "BI Intern") == history.SUBMITTED
    before = config.APPLICATIONS_CSV.read_text(encoding="utf-8-sig")

    jobs[0]["rejected"] = "被拒"
    assert sheet.add(b, jobs) == {"新加": 0, "原来就有，改了状态": 0, "已经记过": 2}  # 再运行一次：不重复，只补上被拒
    assert b.get(known)["reason"].endswith("被拒") and len(b.rows()) == 3 and config.APPLICATIONS_CSV.read_text(encoding="utf-8-sig") == before
    season.update(b)
    assert b.get(new["id"])["term"] == "日常实习" and b.get(new["id"])["term_why"].startswith(season.BY_SHEET)  # 以本人放的表为准
    import manager
    plan = manager.load_plan()
    assert manager.stock(b, {**plan, "同一家公司一共最多": 3}) == 1 and manager.stock(b, {**plan, "同一家公司一共最多": 1}) == 0  # 投满了的公司不算库存


def test_import_leaves_agent_results_alone(b):  # noqa: F811
    for name, status in (("One", board.APPLYING), ("Two", board.DONE)):
        jid = job(b, name)
        b.move(jid, status, "投递 agent", "原来的结果")
        sheet.add(b, [row(name, "Data Intern", b.get(jid)["url"])])
        assert (b.get(jid)["status"], b.get(jid)["reason"]) == (status, "原来的结果")


def test_panel_filters_by_season(b, monkeypatch):  # noqa: F811
    monkeypatch.setattr(panel, "running", lambda: [])
    ids = [job(b, f"c{i}", board.NEW) for i in range(3)]
    b.conn.execute("UPDATE jobs SET term = '夏季实习'")
    b.conn.execute("UPDATE jobs SET term = '日常实习' WHERE id = ?", (ids[1],))
    got = panel.show(b, "new", "", "", 0, "日常实习")
    assert [r["id"] for r in got["rows"]] == [ids[1]] and got["terms"] == {"夏季实习": 2, "日常实习": 1, "时间没写明": 0}


def test_open_ones_wait_for_the_person(b, monkeypatch):  # noqa: F811
    import find_jobs
    from jobagent import screen
    known = b.get(job(b, "Known", board.NEW))
    b.conn.execute("UPDATE jobs SET jd = 'same text', location = 'St. Louis, MO' WHERE id = ?", (known["id"],))
    listing = "https://jobs.acme.org/careers"
    pages = {"https://x.com/open": ("Analyze data. " * 20, True), "https://x.com/closed": ("", False), "https://x.com/moved": ("same text", True)}
    asked = []

    def read_job(j):
        asked.append(j["url"])
        return {**j, "jd": pages[j["url"]][0], "open": pages[j["url"]][1], "problem": ""}
    monkeypatch.setattr(find_jobs, "read_job", read_job)
    monkeypatch.setattr(find_jobs, "read_in_browser", lambda jobs: None)
    monkeypatch.setattr(screen, "screen", lambda *a, **k: screen.ScreenResult("eligible", "合适", {"resume_pick": {"key": "SDE", "why": "写代码"}}))
    jobs = [row("Open Co", "BI Intern (R260032860); 2027-06-07至08-13", "https://x.com/open", state="未投递") | {"note": "可打开，截止2026-12-26；未提交"},
            row("Closed Co", "BI Intern", "https://x.com/closed", state="未投递"), row("Known Inc", "Info Intern", "https://x.com/moved", state="未投递"),
            row("Known", "Data Intern", "", state=""), row("No Link", "BI Intern", "", state="未投递"),
            row("Acme", "Finance Intern", listing, state="未投递"), row("Acme", "Service Intern", listing, state="未投递"),
            row("Delta", "Actuarial Intern", "https://x.com/delta", state="本次未提交；既往待核对"), row("Done Co", "BI Intern", "https://x.com/done")]
    got = {k: len(v) for k, v in sheet.add_open(b, jobs, llm=object()).items()}
    assert got == {"新加": 3, "总表里已经有": 2, "已关闭": 1, "没有链接": 1} and listing not in asked  # 列表页不当成 JD 去读
    rows = {(r["company"], r["title"]): r for r in b.rows()}
    r = rows["Open Co", "BI Intern"]
    assert (r["status"], r["stage"], r["resume_key"], r["note"], r["term"]) == (board.NEW, "eligible", "SDE", "2026-12-26 截止。合适", "夏季实习")
    assert rows["Closed Co", "BI Intern"]["status"] == board.CLOSED and ("Delta", "Actuarial Intern") not in rows and ("Done Co", "BI Intern") not in rows
    one, two = rows["Acme", "Finance Intern"], rows["Acme", "Service Intern"]
    assert one["id"] != two["id"] and board.how_to_apply(one["ats"]) == "manual"
    assert b.user_move(one["id"], board.QUEUED) and b.get(one["id"])["status"] == board.MANUAL  # 投递 agent 不会去碰列表页
    assert len(b.rows(board.QUEUED)) == 0 and len(sheet.add_open(b, jobs, llm=object())["总表里已经有"]) >= 4 and len(b.rows()) == 5

    sheet.add(b, [row("Acme", "Service Intern", listing)])  # 后来自己投了：改的是它，不是同一个链接的另一个
    assert b.get(two["id"])["status"] == board.BY_HAND and b.get(one["id"])["status"] == board.MANUAL and len(b.rows()) == 5


def test_same_requisition_is_the_same_job(b):  # noqa: F811
    jid = job(b, "Midwest Bank Centre", board.NEW)
    b.conn.execute("UPDATE jobs SET jd = 'Product Intern Req #529 St. Louis' WHERE id = ?", (jid,))
    got = sheet.add_open(b, [row("Midwest BankCentre", "Summer Program – Product Intern（Req 529）；10周", "https://x.com/529", state="未投递")], llm=object())
    assert len(got["总表里已经有"]) == 1 and len(b.rows()) == 1


def test_recheck_does_not_read_a_listing_page_as_a_jd(b, monkeypatch):  # noqa: F811
    import find_jobs
    one, two = job(b, "One", board.NEW, ats="list"), job(b, "Two", board.NEW)
    b.conn.execute("UPDATE jobs SET checked_at = '2020-01-01T00:00:00'")
    read = []
    monkeypatch.setattr(find_jobs, "read_job", lambda j: read.append(j["id"]) or {**j, "open": None})
    assert find_jobs.recheck(b, 0) == (1, 0) and read == [two] and one not in read
