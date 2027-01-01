"""more_boards.py：去名单以外找公司和岗位。网站都是假的，不联网。"""
import json

import board_list
import boards
import find_jobs
import more_boards as m
import pytest
from jobagent import jd, rules
from test_board import b  # noqa: F401
from test_line import home  # noqa: F401

PLAN = {"Workday进得去的机房": ["wd12", "myworkdaysite"]}


def hit(number, title="Data Intern", company="Acme", **more):
    return {"external_id": number, "title": title, "company": company, "location": "Boston, MA", "posted_at": "2026-12-20T00:00:00Z", "closed_at": None, **more}


def test_its_numbers_become_the_employers_own_links():
    assert m.link("greenhouse", "acme:123") == "https://job-boards.greenhouse.io/acme/jobs/123"
    assert m.link("ashby", "Acme%20Co:9f-1") == "https://jobs.ashbyhq.com/Acme%20Co/9f-1" == m.link("ashby", "Acme Co:9f-1")
    one = "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/%s/job/546"
    assert m.posting(one % "CX_1") == m.posting(one % "CX_2001" + "/?utm=x") != "" and m.posting("https://acme.wd1.myworkdayjobs.com/C/job/NY/Data_R1") == ""
    assert m.link("oracle", "acme.fa.us2.oraclecloud.com/CX_1:54646") == "https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/54646"
    assert m.link("workday", "acme.wd12.myworkdayjobs.com/Careers:/job/NY/Data_R1") == "https://acme.wd12.myworkdayjobs.com/Careers/job/NY/Data_R1"
    assert m.link("workday", "wd1.myworkdaysite.com/rli/RLI_Careers:/job/IL/Data_R1") == "https://wd1.myworkdaysite.com/recruiting/rli/RLI_Careers/job/IL/Data_R1"


@pytest.mark.parametrize("url, site", [("https://acme.wd12.myworkdayjobs.com/en-US/Careers/job/NY/Data_R1", "acme.wd12.myworkdayjobs.com/Careers"),
                                       ("https://wd1.myworkdaysite.com/recruiting/rli/RLI_Careers/job/IL/Data_R1", "wd1.myworkdaysite.com/rli/RLI_Careers")])
def test_a_workday_page_is_written_one_way(url, site):
    assert m.page_of({"ats": "workday", "url": url}) == ("workday", site)
    api, start = m.lists(site)
    assert api.count("/wday/cxs/") == 1 and url.replace("/en-US", "").startswith(start + "/job/")


def test_only_the_data_centres_that_let_the_program_in():
    assert m.let_in("https://acme.wd12.myworkdayjobs.com/x/job/1", PLAN) and m.let_in("https://wd5.myworkdaysite.com/recruiting/a/b/job/1", PLAN)
    assert not m.let_in("https://acme.wd5.myworkdayjobs.com/x/job/1", PLAN) and not m.let_in("https://acme.wd1.myworkdayjobs.com/x/job/1", PLAN)


def test_both_questions_are_asked_page_by_page_and_each_job_comes_once():
    asked = []

    def get(site, url, body=None, **p):
        asked.append((p.get("seniority") or p.get("employment_type"), p["offset"]))
        return {"data": [hit(f"acme:{p['offset'] + i}") for i in range(100 if p["offset"] == 0 else 20)], "meta": {"total": 120}}
    assert len(list(m.search("greenhouse", None, get))) == 120 and asked == [("intern", 0), ("intern", 100), ("internship", 0), ("internship", 100)]


def test_too_many_to_page_through_are_asked_for_in_halves():
    asked = []

    def get(site, url, body=None, **p):
        asked.append((p.get("category"), p.get("category_exclude")))
        return {"data": [], "meta": {"total": 5 if any(k.startswith("category") for k in p) else 14000}}
    assert list(m.search("workday", None, get)) == [] and asked == [(None, None)] * 2 + [("other", None), (None, "other")] * 2


def test_an_answer_that_ignored_the_conditions_is_not_used():
    assert list(m.search("greenhouse", None, lambda *a, **p: {"data": [hit("acme:1")], "meta": {"total": 1, "ignored_params": ["countries"]}})) == []


def test_closed_ones_are_skipped():
    assert list(m.search("ashby", None, lambda *a, **p: {"data": [hit("acme:1", closed_at="2026-12-01")], "meta": {"total": 1}})) == []


def test_a_workday_list_is_read_until_a_page_has_no_internship():
    pages = {0: ["Data Intern"] * 20, 20: ["Internal Auditor"] * 20, 40: ["Data Intern"]}
    seen = []

    def get(site, url, body):
        seen.append(body["offset"])
        return {"total": 41, "jobPostings": [{"title": t, "externalPath": f"/job/NY/{t}_R{body['offset'] + i}", "locationsText": "3 Locations"} for i, t in enumerate(pages[body["offset"]])]}
    got = m.openings("wd1.myworkdaysite.com/rli/RLI", "RLI", get)
    assert len(got) == 20 and seen == [0, 20] and got[0]["url"].startswith("https://wd1.myworkdaysite.com/recruiting/rli/RLI/job/NY/") and m.openings("a.wd12.myworkdayjobs.com/C", "", lambda *a: None) is None


JD = "You will analyse data. Bachelor's or master's students welcome. Summer 2027."


def sites(**jobs):
    """假官网。jobs：岗位编号 → 正文；没有的是已经关了。"""
    def get(site, url, body=None, **p):
        jid = url.rsplit("/", 1)[-1]
        if site == "greenhouse":
            return {"title": "Data Intern", "content": jobs[jid], "location": {"name": "Boston, MA"}, "company_name": f"{url.split('/')[-3]} - Interns"} if jid in jobs else None
    return get


def found(*jobs, ats="greenhouse", source="freehire.me 公开职位搜索"):
    return [{"ats": ats, "company": c, "title": t, "url": u, "location": place, "posted": "", "us": place != "3 Locations", "from": source} for c, t, u, place in jobs]


def gh(name, jid, title="Data Intern", company=None):
    return company or name, title, f"https://job-boards.greenhouse.io/{name}/jobs/{jid}", "Boston, MA"


@pytest.fixture
def wants(b, home):  # noqa: F811
    return boards.Wants(b)


def test_new_ones_are_read_again_on_the_employers_site(wants):
    jobs = found(gh("newco", 1), gh("gone", 2), gh("college", 3), gh("autumn", 4), gh("newco", 5, "Sales Intern"), gh("doctor", 6), gh("newco", 7, "Data Analyst"))
    new, pages, why = m.sift(jobs, wants, PLAN, sites(**{"1": JD, "3": "Must be a rising senior.", "4": "Join us in Fall 2026.", "6": "You must be currently pursuing a PhD in physics."}))
    assert [j["url"].split("/")[3] for j in new] == ["newco"] and new[0]["jd"] and set(new[0]) == {"company", "title", "url", "location", "from", "jd"}
    assert why == {"新岗位": 1, "已经关了": 1, "正文不合": 3, "不合要求": 1}
    assert pages["greenhouse", "newco"] == {"company": "newco", "focus": True} and len(pages) == 5  # 不是实习的那条不算


def test_an_invitation_only_board_is_left_alone_and_names_are_cleaned(wants):
    new, pages, _ = m.sift(found(gh("dfo", 1, company="DFO Referrals"), gh("nlg", 2, company="National Life Group - Interns")), wants, PLAN, sites(**{"1": JD, "2": JD}))
    assert list(pages) == [("greenhouse", "nlg")] and pages["greenhouse", "nlg"]["company"] == "National Life Group"


def test_what_is_already_known_or_full_is_not_new(wants):
    wants.sent.update({"acme": 5, "招聘页 acme": 5})
    wants.seen.add(rules.job_id("https://job-boards.greenhouse.io/newco/jobs/1"))
    new, _, why = m.sift(found(gh("newco", 1), gh("acme", 2)), wants, PLAN, sites(**{"1": JD, "2": JD}))
    assert not new and why == {"已经有了": 1, "这家投满了": 1}


def test_when_a_site_refuses_it_is_not_asked_again(wants):
    asked = []

    def get(site, url, body=None, **p):
        asked.append(url)
        raise m.Stopped("greenhouse 返回 429")
    new, pages, why = m.sift(found(gh("a1", 1), gh("b1", 2)), wants, PLAN, get)
    assert not new and len(asked) == 1 and why == {"没能核对，下次再看": 2} and len(pages) == 2


def test_workday_texts_come_from_the_copy_never_from_the_employers_site(wants, monkeypatch):
    start = "https://wd1.myworkdaysite.com/recruiting/rli/RLI/job/"
    jobs = found(("RLI", "Data Intern", start + "Peoria-IL/Data_R1", "3 Locations"), ("RLI", "Data Science Intern", start + "Toronto/Data_R9", "3 Locations"), ("RLI", "Data Risk Intern", start + "x/Data_R5", "3 Locations"), ats="workday", source="Workday 公开的岗位列表")
    shut = found(("Else", "Data Intern", "https://else.wd5.myworkdayjobs.com/C/job/x/Data_R1", "3 Locations"), ats="workday", source="Workday 公开的岗位列表")
    monkeypatch.setattr(m.jd, "public_copy", lambda url, *a: jd.JobDetail(text=JD, via="freehire", location="Boston, MA") if url.endswith("R5") else None)

    def get(*a, **k):
        raise AssertionError("不该去问官网")
    new, pages, why = m.sift(jobs + shut, wants, PLAN, get)
    assert [(j["url"][-2:], j["location"], bool(j["jd"])) for j in new] == [("R1", "3 Locations", False), ("R5", "Boston, MA", True)]
    assert why == {"新岗位": 2, "不在美国": 1} and list(pages) == [("workday", "wd1.myworkdaysite.com/rli/RLI")]


@pytest.mark.parametrize("name, short", [("National Life Group - Interns", "National Life Group"), ("West Monroe Early Careers Portal", "West Monroe"), ("0001 RLI Insurance", "RLI Insurance"), ("Spaulding Ridge - Campus Recruiting", "Spaulding Ridge"),
                                         ("3M", "3M"), ("Interns", "Interns"), ("1848 Ventures", "1848 Ventures"), ("1000 - Acme", "Acme"), ("", "")])
def test_only_the_employers_name_is_kept(name, short):
    assert m.employer(name) == short


@pytest.mark.parametrize("text, no", [("Summer 2027 internship. Fall 2026 applications.", ""), ("Our Spring 2027 internship", "正文写的是 Spring 2027"), ("Currently pursuing a PhD or master's degree", ""),
                                      ("Must be currently enrolled in a Ph.D. program", "只收博士"), ("Rising seniors only", "正文只提本科生"), ("", "")])
def test_what_the_text_alone_rules_out(text, no):
    assert m.body_no(text) == no


@pytest.mark.parametrize("text, title, no", [
    ("Expected graduation date between Fall 2027 and Spring 2028.", "Data Analyst Intern", ""), ("Currently pursuing a degree and returning to school in Fall 2027", "Account Intern", ""),
    ("Must be enrolled in a degree-granting program during the Spring 2027 semester.", "Finance Intern", ""), ("Open to students with an expected Spring 2027 graduation date.", "Analytics Intern", ""),
    ("Students who have completed their first year of graduate studies by Spring 2027", "Risk Intern", ""), ("For Summer 2026, we are seeking interns", "Security Intern Summer 2027", ""),
    ("You are pursuing a degree. We are hiring for the Spring 2027 session.", "Marketing Intern", "正文写的是 Spring 2027"), ("seeking an intern for the Spring 2027 semester", "Legislative Intern", "正文写的是 Spring 2027"),
    ("Graduating in Fall 2027 is fine. Duration: Spring 2027 (January – May)", "A&R Intern", "正文写的是 Spring 2027")])
def test_when_somebody_graduates_is_not_when_the_internship_is(text, title, no):
    """“graduating between Fall 2027 and Spring 2028” 被当成秋季实习，公开搜索里丢过一批。"""
    assert m.body_no(text, title) == no


def test_the_list_grows_and_nothing_on_it_is_lost(home):  # noqa: F811
    boards.MORE.write_text(json.dumps([{"ats": "greenhouse", "board": "acme", "company": "Acme", "focus": False}]), encoding="utf-8")
    n = m.grow({("greenhouse", "Acme"): {"company": "ACME Careers", "focus": True}, ("ashby", "New"): {"company": "New", "focus": False}, ("workday", "w.wd12.myworkdayjobs.com/C"): {"company": "W", "focus": True}}, "试")
    rows = {(r["ats"], r["board"]): r for r in json.loads(boards.MORE.read_text())}
    assert n == 2 and len(rows) == 3 and rows["greenhouse", "acme"] == {"ats": "greenhouse", "board": "acme", "company": "Acme", "focus": True} and rows["ashby", "New"]["from"] == "试"
    assert set(boards.places([])) == {("greenhouse", "acme"), ("ashby", "New")}  # Workday 的由 more_boards.py 自己问，boards.py 不碰


def test_handing_in_puts_each_job_in_once_with_its_text(home, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(find_jobs, "CACHE", tmp_path / "cache")
    j = {"company": "NewCo", "title": "Data Intern", "url": "https://job-boards.greenhouse.io/newco/jobs/1", "location": "Boston, MA", "from": "试", "jd": JD}
    assert m.add([j]) == 1 and m.add([j]) == 0
    assert json.loads(find_jobs.WEB_JOBS.read_text()) == [{k: v for k, v in j.items() if k != "jd"}]
    assert json.loads((tmp_path / "cache" / f"{rules.job_id(j['url'])}.json").read_text())["jd"] == JD


def test_workday_pages_take_turns(home, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(m, "STATE", tmp_path / "wd.json")
    boards.MORE.write_text(json.dumps([{"ats": "workday", "board": f"wd1.myworkdaysite.com/t/{n}", "company": n, "focus": f} for n, f in (("a", False), ("b", True), ("c", False))]
                                      + [{"ats": "workday", "board": "x.wd5.myworkdayjobs.com/C", "company": "X", "focus": True}, {"ats": "ashby", "board": "z", "company": "Z", "focus": True}]), encoding="utf-8")
    first = m.workday_turn(PLAN, 2)
    assert [s["company"] for s in first] == ["b", "a"]  # wd5 不问
    list(m.look(1, first, lambda *a, **p: {"data": [], "meta": {"total": 0}, "jobPostings": []}))
    assert [s["company"] for s in m.workday_turn(PLAN, 2)] == ["c", "b"]


def test_one_refusal_leaves_the_other_source_working(home, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(m, "STATE", tmp_path / "wd.json")

    def get(site, url, body=None, **p):
        if site == "freehire":
            raise m.Stopped("freehire 返回 429")
        return {"total": 1, "jobPostings": [{"title": "Data Intern", "externalPath": "/job/x/D_R1"}]}
    assert [j["title"] for j in m.look(None, [{"board": "wd1.myworkdaysite.com/t/a", "company": "A"}], get)] == ["Data Intern"]


def test_names_are_checked_one_by_one():
    jobs = {"acme": [{"title": "Sales Intern", "location": "Boston, MA", "url": "u"}], "far": [{"title": "Data Intern", "location": "Warsaw, Poland", "url": "u"}], "none": []}
    assert m.check([("greenhouse", n) for n in jobs], lambda w: jobs[w[1]]) == {("greenhouse", "acme"): {"company": "acme", "focus": False}}


def test_refusals_stop_and_missing_pages_do_not(monkeypatch):
    class Reply:
        def __init__(self, code, headers=()):
            self.status_code, self.headers = code, dict(headers)

        def json(self):
            return {"ok": 1}
    monkeypatch.setattr(m, "NAP", dict.fromkeys(m.NAP, 0))
    for reply, want in ((Reply(200), {"ok": 1}), (Reply(404), None), (Reply(429, {"Retry-After": "60"}), "停"), (Reply(403), "停"), (Reply(200, {"cf-mitigated": "challenge"}), "停")):
        monkeypatch.setattr(m.http, "session", lambda retry_429=True, r=reply: type("S", (), {"get": lambda self, *a, **k: r})())
        if want == "停":
            with pytest.raises(m.Stopped):
                m.ask("greenhouse", "https://x")
        else:
            assert m.ask("greenhouse", "https://x") == want


def test_the_dataset_script_reads_the_same_list(home):  # noqa: F811
    """board_list.py 重写名单时，这里加的（数据集里没有的）不能丢。"""
    old = [{"ats": "greenhouse", "board": "newco", "company": "NewCo", "focus": True, "from": "more_boards.py"}]
    (m,) = board_list.build([], {}, old)
    assert m["board"] == "newco" and m["focus"] is True


def test_workday_jobs_kept_waiting_are_let_out_only_where_the_program_gets_in(wants, monkeypatch):
    row = lambda jid, url, **k: {"id": jid, "ats": "workday", "source": "coawp", "off_focus": False, "company": "Crowe", "title": "Risk Intern", "url": url, "location": "Chicago, IL", **k}  # noqa: E731
    monkeypatch.setattr(find_jobs, "load_jobs", lambda: [row("a", "https://crowe.wd12.myworkdayjobs.com/C/job/x/R1"), row("b", "https://crowe.wd5.myworkdayjobs.com/C/job/x/R2"), row("c", "https://crowe.wd12.myworkdayjobs.com/C/job/x/R3", off_focus=True),
                                                         row("d", "https://crowe.wd12.myworkdayjobs.com/C/job/x/R4"), row("e", "https://job-boards.greenhouse.io/c/jobs/5", ats="greenhouse")])
    wants.seen |= {"a", "b", "d"}
    wants.rows.append({"id": "d"})  # 已经在总表里
    assert [j["url"][-2:] for j in m.held_back(wants, PLAN)] == ["R1"] and "a" not in wants.seen and {"b", "d"} <= wants.seen


@pytest.mark.parametrize("title, bad", [("2027 Strategic Insights Summer Analyst (UMiami)", True), ("Summer Analyst (UT Austin)", True), ("SUNY Summer Intern (Finance)", True), ("Internship – IT Data & Analytics (Year-Round)", True),
                                        ("Finance Data Intern (Year-Roud, Immediate Start)", True), ("Data Intern (USA)", False), ("Data Intern (United States)", False), ("Data Science Intern (Summer 2027)", False)])
def test_one_school_only_and_not_in_summer(title, bad):
    assert bool(m.body_no("", title)) == bad


def test_the_employers_own_page_says_where_it_is(wants):
    def get(site, url, body=None, **p):
        return {"title": "Data Intern", "content": JD, "location": {"name": "Avenida das Nações Unidas, 12901"}, "company_name": "Newco"}
    assert m.sift(found(gh("newco", 1)), wants, PLAN, get)[2] == {"不合要求": 1}  # freehire 说在美国，官网写的是圣保罗


def test_the_three_systems_without_an_open_list_are_read_on_the_job_page(wants, monkeypatch):
    """Paylocity、Breezy、SuccessFactors：编号拼得出官网链接，正文到岗位页上读；同一个岗位换个网址写法也认得；公司名只写了网址的问网站自己。"""
    assert m.link("paylocity", "26dc:4755967") == "https://recruiting.paylocity.com/Recruiting/Jobs/Details/4755967"
    assert m.link("breezy", "acme:76adb286b4a5") == "https://acme.breezy.hr/p/76adb286b4a5"
    sf = m.link("successfactors", "careers.acme.com:1460543600")
    assert rules.detect_ats(sf) == "successfactors" and m.posting(sf) == m.posting("https://careers.acme.com/job/Boston-Data-Intern-MA-02110/1460543600/") != ""
    wants.pages.append(("https://careers.old.com/job/Old-Data-Intern/1111111111/", "Old Co"))
    texts = {"4": JD, "1460543600": JD, "2222222222": JD, "3333333333": ""}
    monkeypatch.setitem(m.NAP, "site", 0)
    monkeypatch.setattr(m.find_jobs, "read_job", lambda j: {**j, "jd": (t := texts.get(j["url"].split("?")[0].strip("/").rsplit("/", 1)[-1])) or "", "open": None if t == "" else t is not None, "problem": ""})
    monkeypatch.setattr(m, "site_name", lambda url: "Acme Electric")
    page = "https://recruiting.paylocity.com/Recruiting/Jobs/Details/"
    jobs = found(("Pay Co", "Data Intern", page + "4", "Main Office"), ("Shut Co", "Data Intern", page + "5", "Main Office"), ats="paylocity") + found(
        ("careers.acme.com", "Data Intern", sf, "Boston, MA, US"), ("careers.old.com", "Data Intern", m.link("successfactors", "careers.old.com:1111111111"), "Boston, MA, US"),
        ("careers.old.com", "Data Science Intern", m.link("successfactors", "careers.old.com:2222222222"), "Boston, MA, US"),
        ("careers.old.com", "Data Risk Intern", m.link("successfactors", "careers.old.com:3333333333"), "Boston, MA, US"),
        ("Far Co", "Data Intern", m.link("successfactors", "careers.far.com:2222222222"), "Milan, Mi, IT"), ats="successfactors")
    new, pages, why = m.sift(jobs, wants, PLAN)
    assert [j["company"] for j in new] == ["Pay Co", "Acme Electric", "Old Co"]
    assert why == {"新岗位": 3, "已经关了": 1, "已经有了": 1, "没能核对，下次再看": 1, "不合要求": 1}
    assert m.grow(pages, "x") == 0


def test_a_german_place_is_not_delaware_and_skillbridge_is_for_soldiers(monkeypatch):
    monkeypatch.setitem(m.NAP, "site", 0)
    monkeypatch.setattr(m.find_jobs, "read_job", lambda j: {**j, "jd": JD, "open": True, "problem": ""})
    where = lambda place: m.on_site({"ats": "successfactors", "company": "SAP", "title": "Data Intern", "url": "https://jobs.sap.com/job/x/1234567/", "location": place, "us": True})["us"]  # noqa: E731
    assert [where(p) for p in ("Winnenden, DE, 71364", "Milan, Mi", "Unterföhring (bei München), Bayern", "Houston, US, 77002", "CHEYENNE, WYOMING, USA", "Elk Grove Village, Illinois", "")] == [False, False, False, True, True, True, True]
    assert "军人" in m.body_no(JD, "QUALITY ANALYST SKILLBRIDGE INTERN") and "军人" in m.body_no(JD, "Analyst (SKILLBRDIGE Intern)") and not m.body_no(JD, "Data Intern")


def test_school_year_jobs_near_home_are_found_and_kept(wants):
    """地点一律换成 US，圣路易斯学期中的和 co-op 全被当成“不合要求”。"""
    def get(site, url, body=None, **p):
        if site == "freehire":
            return {"data": [hit("home:1", "Data Co-Op", "Home", source="greenhouse", location="Saint Louis, MO"), hit("park:2", "Data Co-Op", "Park", source="greenhouse", location="St. Louis Park, MN"),
                             hit("other:3", "Data Intern", "Other", source="jobvite", location="St. Louis, MO")]}
        return sites(**{"1": "You will analyse data 20 hours a week in Spring 2027. Master's students welcome."})(site, url, body, **p) | {"location": {"name": "Saint Louis, MO"}}
    near = list(m.around(get))
    assert [j["url"].split("/")[3] for j in near] == ["home"]
    assert [j["title"] for j in m.sift(near, wants, PLAN, get)[0]] in (["Data Co-Op"], ["Data Intern"])
    far = [{**near[0], "url": "https://job-boards.greenhouse.io/far/jobs/1", "company": "Far", "location": "Boston, MA"}]
    assert not m.sift(far, wants, PLAN, get)[0]


# 官网链接照编号自己拼（它的“去官网”地址 robots.txt 写明不许程序走）

KNOWN = m.shapes(["https://acme.csod.com/ux/ats/careersite/4/home/requisition/88?c=acme", "https://acme.csod.com/ux/ats/careersite/4/home/requisition/89?c=acme", "https://acme.csod.com/ux/ats/careersite/9/home?c=acme",
                  "https://acme.avature.net/en_US/careers/JobDetail/Data-Intern/12", "https://beta.avature.net/careers/FolderDetail/7", "https://careers.acme.com/job/boston/data-intern/3392/47436947264", None])


@pytest.mark.parametrize("system, number, url", [
    ("paycor", "8a7:8b1", "https://recruitingbypaycor.com/career/JobIntroduction.action?clientId=8a7&id=8b1"),
    ("applicantpro", "acme:4318668", "https://acme.applicantpro.com/jobs/4318668"),
    ("hrmdirect", "acme:12", "https://apply.clearcompany.com/acme?jobId=12"),
    ("taleo", "acme.taleo.net/ex:260008LF", "https://acme.taleo.net/careersection/ex/jobdetail.ftl?job=260008LF&lang=en"),
    ("teamtailor", "careers.acme.com:1", "https://careers.acme.com/jobs/1?ats=teamtailor"),
    ("teamtailor", "acme.na.teamtailor.com:1", "https://acme.na.teamtailor.com/jobs/1"),
    ("cornerstone", "acme:90", "https://acme.csod.com/ux/ats/careersite/4/home/requisition/90?c=acme"),
    ("cornerstone", "other:90", ""),  # 不知道是第几个招聘站，不猜
    ("avature", "acme.avature.net:13", "https://acme.avature.net/en_US/careers/JobDetail/13"),
    ("avature", "beta.avature.net:8", "https://beta.avature.net/careers/JobDetail/8"),
    ("avature", "gamma.avature.net:8", ""),
    ("phenom", "jobs.acme.com:ACMEUS123EXTERNALENUS", "https://jobs.acme.com/us/en/job/ACMEUS123EXTERNALENUS"),
    ("phenom", "jobs.acme.com:ACMEUS123EXTERNALENGLOBAL", "https://jobs.acme.com/global/en/job/ACMEUS123EXTERNALENGLOBAL"),
    ("phenom", "jobs.acme.com:123", ""),
    ("radancy", "careers.acme.com:47436947264", "https://careers.acme.com/job/boston/data-intern/3392/47436947264"),
    ("radancy", "careers.acme.com:1", ""), ("pinpoint", "acme:77", "")])
def test_the_employers_own_link_is_put_together_from_the_number(system, number, url):
    assert m.link(system, number, KNOWN) == url


def test_pinpoint_numbers_are_looked_up_on_the_firms_public_list():
    asked = []

    def get(site, url, body=None, **p):
        asked.append(url)
        if "postings.json" in url:
            return {"data": [{"id": "77", "url": "https://acme.pinpointhq.com/en/postings/ab-1"}, {"id": "78", "url": "https://acme.pinpointhq.com/en/postings/ab-2"}]}
        return {"data": [hit("acme:77", public_slug="s1"), hit("acme:78", public_slug="s2"), hit("acme:79", public_slug="s3")] if p.get("seniority") else [], "meta": {"total": 3}}
    assert [j["url"][-4:] for j in m.search("pinpoint", get=get)] == ["ab-1", "ab-2"]  # 名单上已经没有的不要
    assert sum("postings.json" in u for u in asked) == 1  # 一家只问一次


def test_the_redirect_address_is_never_asked(wants, monkeypatch):
    """先筛再读：不合要求的不去读。读转载；没有转载的到官网读，官网也读不到就下次再看。"""
    hits = [hit(f"acme.taleo.net/2:{n}", title=t, public_slug=f"s{n}", apply_url=f"https://freehire.me/api/v1/go/s{n}?src=web")
            for n, t in ((1, "Data Analyst Intern"), (2, "Registered Nurse Intern"), (3, "Data Scientist Intern"), (4, "Data Engineer Intern"))] + [hit("acme.taleo.net/2:5")]
    asked = []

    def get(site, url, body=None, **p):
        asked.append(url)
        return {"data": hits if p["source"] == "taleo" and p.get("seniority") and not p["offset"] else [], "meta": {"total": len(hits)}}
    found = list(m.search("taleo", get=get))
    assert [j["slug"] for j in found] == ["s1", "s2", "s3", "s4"]  # 没有转载编号的不要
    monkeypatch.setattr(m, "NAP", dict.fromkeys(m.NAP, 0))
    site = []
    monkeypatch.setattr(m.find_jobs, "read_job", lambda j: site.append(j["url"]) or {"open": None, "jd": JD if j["url"].split("job=")[1][0] == "1" else "", "location": "", "problem": "要浏览器"})
    copies = {"s3": {"description": " ".join([JD] * 8), "title": "Data Scientist Intern", "company": "Acme", "location": "Boston, MA"}}
    monkeypatch.setattr(m.http, "get_public_json", lambda url: asked.append(url) or {"data": copies.get(url.rsplit("/", 1)[1])})
    new, pages, why = m.sift(iter(found), wants, PLAN)
    assert [(j["title"], j["url"]) for j in new] == [("Data Analyst Intern", "https://acme.taleo.net/careersection/2/jobdetail.ftl?job=1&lang=en"), ("Data Scientist Intern", "https://acme.taleo.net/careersection/2/jobdetail.ftl?job=3&lang=en")]
    assert len(site) == 2 and why["没能核对，下次再看"] == 1 and not [u for u in asked if "/go/" in u]


def test_taleo_is_read_from_the_copy_because_its_own_page_is_only_a_menu(monkeypatch):
    j = {"ats": "taleo", "company": "Acme", "title": "Data Intern", "url": "https://acme.taleo.net/careersection/2/jobdetail.ftl?job=1", "slug": "s1", "location": "", "us": True, "from": "x"}
    monkeypatch.setattr(m, "NAP", dict.fromkeys(m.NAP, 0))
    monkeypatch.setattr(m.find_jobs, "read_job", lambda j: {"open": True, "jd": "Home Benefits Locations FAQs " * 60, "location": "", "problem": ""})
    monkeypatch.setattr(m.http, "get_public_json", lambda url: {"data": {"description": " ".join([JD] * 8), "location": "Boston, MA"}})
    assert m.read(j)["jd"].startswith("You will analyse") and m.read(j)["location"] == "Boston, MA"
    assert m.read({**j, "ats": "applicantpro"})["jd"].startswith("Home")  # 别的先看官网
    monkeypatch.setattr(m.http, "get_public_json", lambda url: {"data": None})
    assert m.read(j)["jd"].startswith("Home")  # 没有转载的照旧看官网；真的只有菜单，gate.py 会说没读到正文
    with pytest.raises(LookupError):  # Paycor 的 robots.txt 不许程序读：没有转载就下次再看
        m.read({**j, "ats": "paycor"})


def test_a_firms_code_from_the_big_list_is_not_taken_for_a_copy(monkeypatch):
    """big_list.walk 给每个岗位也写了 slug（公司代号），差点把 Greenhouse 的都拿去读转载。"""
    monkeypatch.setattr(m, "by_number", lambda j: 1 / 0)
    got = m.read({"ats": "greenhouse", "slug": "acme", "url": "https://job-boards.greenhouse.io/acme/jobs/1", "location": "Boston, MA", "company": "Acme", "title": "Data Intern"},
                 lambda site, url: {"title": "Data Intern", "content": JD, "location": {"name": "Boston, MA"}, "company_name": "Acme"})
    assert got["jd"]


def test_places_written_in_capitals_are_american_too():
    assert m._HERE.search("Wilmington, NC, UNITED STATES") and not m._HERE.search("Winnenden, DE, 71364")


def test_one_job_under_two_addresses_is_found_once(wants):
    """Phenom 的短编号和长编号、Dayforce 招聘页名字的大小写：总表里 Viega、某公司都有两种写法。"""
    same = lambda a, b: m.one_job(a) == m.one_job(b) != ""  # noqa: E731
    assert same("https://careers.acme.com/eu/en/job/18086?ats=phenom", "https://careers.acme.com/eu/en/job/VPRVGIUS18086EXTERNALENEU")
    assert same("https://jobs.dayforcehcm.com/en-US/Acme/AcmeCareers/jobs/107", "https://jobs.dayforcehcm.com/en-US/acme/acmecareers/jobs/107")
    assert not same("https://jobs.dayforcehcm.com/en-US/acme/x/jobs/107", "https://jobs.dayforcehcm.com/en-US/beta/x/jobs/107")
    assert m.one_job("https://acme.wd5.myworkdayjobs.com/en-US/job/18086") == "" == m.one_job("https://job-boards.greenhouse.io/acme/jobs/18086")
    two = [{"ats": "dayforce", "company": c, "title": "Data Intern", "url": f"https://jobs.dayforcehcm.com/en-US/{p}/jobs/{n}", "location": "Boston, MA", "us": True, "from": "x", "posted": ""}
           for c, p, n in (("Acme", "Acme/Careers", 1), ("Acme", "acme/careers", 1), ("Beta", "beta/careers", 2))]
    new, _, why = m.sift(two, wants, PLAN, reader=lambda j, get: {**j, "jd": JD})
    assert [j["company"] for j in new] == ["Acme", "Beta"] and why["已经有了"] == 1  # 两家共用一个网站，公司名不能串


def test_a_job_already_found_at_another_address_still_gets_on_the_board(monkeypatch):
    """网上找到的.json 里早有同一个岗位的另一个链接、还没进总表：放那一个进去，不能两个都进不去。"""
    put = []

    class B:
        def rows(self): return []
        def add(self, j): return put.append(j["id"]) or True
        def export(self): pass
    old = {"id": "old", "company": "Acme", "title": "Data Intern", "url": "https://acme.fa.us2.oraclecloud.com/x/sites/jobsearch/job/1", "source": "网上搜索"}
    other = {"id": "other", "company": "Beta", "title": "Data Intern", "url": "https://beta.fa.us2.oraclecloud.com/x/job/1", "source": "网上搜索"}
    monkeypatch.setattr(m.find_jobs, "load_jobs", list), monkeypatch.setattr(m.find_jobs, "pick", lambda jobs, cfg, on: {"其他": [old, other]})
    monkeypatch.setattr(m.find_jobs, "fill", lambda cands, *a: ([j for v in cands.values() for j in v], 0)), monkeypatch.setattr(m.find_jobs, "add_sites", lambda jobs: [])
    m.to_board(B(), [{"company": "Acme", "title": "Data Intern", "url": "https://acme.fa.us2.oraclecloud.com/x/sites/CX_1/job/1"}])
    assert put == ["old"]


def test_a_link_the_program_can_use_is_no_duplicate_of_one_it_cannot(b, home, monkeypatch):  # noqa: F811
    """洛克希德·马丁：总表里只有 eightfold 那个投不了的链接，SuccessFactors 上的同一个岗位要放得进来；投过的、投得了的照旧算已经有了。"""
    add = lambda jid, title, ats, status: (b.add({"id": jid, "company": "Acme", "title": title, "url": f"https://x.example/{jid}", "ats": ats, "location": "Boston, MA", "stage": "web", "jd": JD}), b.move(jid, status, "测试"))  # noqa: E731
    add("a", "Data Intern", "eightfold", boards.board.MANUAL), add("b", "Data Science Intern", "icims", boards.board.NEW)
    add("c", "Data Intern West", "eightfold", boards.board.DONE), add("d", "Data Intern East", "greenhouse", boards.board.NEW), add("e", "Data Intern North", "eightfold", boards.board.DROPPED)
    w = boards.Wants(b)
    j = lambda n, title: {"ats": "successfactors", "company": "Acme", "title": title, "url": f"https://jobs.acme.example/job/Boston-X-MA/123456780{n}/?ats=successfactors", "location": "Boston, MA, US", "us": True, "from": "测试", "posted": ""}  # noqa: E731
    new, _, why = m.sift([j(1, "Data Intern"), j(2, "Data Science Intern"), j(3, "Data Intern West"), j(4, "Data Intern East"), j(5, "Data Intern North")], w, PLAN, reader=lambda j, get: {**j, "jd": JD})
    assert [x["title"] for x in new] == ["Data Intern", "Data Science Intern"] and why["已经有了"] == 3
    again = {**j(6, "Data Intern"), "ats": "jazzhr", "url": "https://acme.applytojob.com/apply/jobs/details/x"}  # 换个链接还是投不了的
    assert w.why_not("Acme", j(7, "Data Intern")) == "已经有了" and boards.Wants(b).why_not("Acme", again) == "已经有了" and boards.Wants(b).why_not("Acme", j(7, "Data Intern")) == ""
    (home / "分类.yaml").write_text("分类: [{名称: 数据, 岗位名关键词: [data]}]\n", encoding="utf-8")
    monkeypatch.setattr(m.find_jobs, "CONFIG", home / "分类.yaml"), monkeypatch.setattr(m.find_jobs, "load_jobs", list), monkeypatch.setattr(m.find_jobs, "pick", lambda *a: {})
    assert m.to_board(b, new) == 2 and m.to_board(b, new) == 0
    got = [dict(r) for r in b.rows(boards.board.NEW) if r["ats"] == "successfactors"]
    assert len(got) == 2 and all(r["jd"] and r["category"] and r["location"] == "Boston, MA, US" for r in got) and b.get("a")["status"] == boards.board.MANUAL


def test_a_page_in_place_of_the_employers_name(wants):
    """公开搜索里 Taleo 的公司名是 “textron.taleo.net/textron_ur”：总表里因此有三个 Textron，每家最多几份会数错。"""
    assert m.called("textron.taleo.net/textron_ur", "https://textron.taleo.net/careersection/textron_ur/jobdetail.ftl?job=1", {"textron.taleo.net": "Textron Inc."}) == "Textron Inc."
    assert m.called("textron.taleo.net/private", "https://textron.taleo.net/careersection/private/jobdetail.ftl?job=1", {}) == "Textron"
    assert m.called("zoetis.wd5.myworkdayjobs.com/zoetis_intern", "https://zoetis.wd5.myworkdayjobs.com/zoetis_intern/job/1", {}) == "Zoetis" and m.called("Iron.io", "https://x.example/1", {}) == "Iron.io"
    wants.pages.append(("https://acme.taleo.net/careersection/2/jobdetail.ftl?job=5", "Acme Corp"))
    j = {"ats": "taleo", "company": "acme.taleo.net/2", "title": "Data Intern", "url": "https://acme.taleo.net/careersection/2/jobdetail.ftl?job=6&lang=en", "location": "Boston, MA", "us": True, "from": "测试", "posted": ""}
    new, _, _ = m.sift([j], wants, PLAN, reader=lambda j, get: {**j, "jd": JD})
    assert [x["company"] for x in new] == ["Acme Corp"]
