"""JD readers for sites whose job pages are JavaScript shells, and what happens when no reader gets the JD."""
import pytest

from jobagent import http, jd

LONG = "<p>" + "Build and ship features with the team. " * 20 + "</p>"


@pytest.fixture
def fake_json(monkeypatch):
    """Answer http.get_json from a {url-substring: payload} map and record the URLs asked for."""
    asked, replies = [], {}

    def get_json(url, **kw):
        asked.append(url)
        for key, payload in replies.items():
            if key in url:
                return payload
        raise AssertionError(f"unexpected URL {url}")

    def no_page(url, **kw):  # the generic page reader must not be needed
        raise AssertionError(f"generic reader used for {url}")

    monkeypatch.setattr(http, "get_json", get_json)
    monkeypatch.setattr(http, "get_text", no_page)
    return asked, replies


def test_workable_reads_the_public_job_api(fake_json):
    asked, replies = fake_json
    replies["/api/v2/accounts/bask-health-1/jobs/E81C7F7D3B"] = {
        "description": LONG, "requirements": "<ul><li>Currently pursuing a CS degree</li></ul>", "benefits": "",
        "location": {"city": "", "region": None, "country": "United States"}, "workplace": "remote"}
    d = jd.fetch_detail("https://apply.workable.com/bask-health-1/j/E81C7F7D3B/", "other", "Bask")
    assert d is not None and d.via == "workable"
    assert "Currently pursuing a CS degree" in d.text and d.location == "Remote (United States)"
    assert asked == ["https://apply.workable.com/api/v2/accounts/bask-health-1/jobs/E81C7F7D3B"]


def test_bamboohr_reads_the_careers_detail_json(fake_json):
    asked, replies = fake_json
    replies["surepoint.bamboohr.com/careers/109/detail"] = {"result": {"jobOpening": {
        "description": LONG, "locationType": "0",
        "location": {"city": "Manhattan", "state": "Kansas", "addressCountry": "United States"}}}}
    d = jd.fetch_detail("https://surepoint.bamboohr.com/careers/109/", "other", "SurePoint")
    assert d is not None and d.via == "bamboohr" and d.location == "Manhattan, Kansas, United States"
    assert asked == ["https://surepoint.bamboohr.com/careers/109/detail"]


def test_dover_reads_the_application_portal_job(fake_json):
    asked, replies = fake_json
    jid = "a984ef07-3cd6-488b-9c66-ac95b6feb640"
    replies[f"/inbound/application-portal-job/{jid}"] = {
        "user_provided_description": LONG, "visa_support": True,
        "locations": [{"location_type": "REMOTE", "location_option": {"display_name": "United States"}},
                      {"location_type": "IN_OFFICE", "location_option": {"display_name": "Boston, MA"}}]}
    d = jd.fetch_detail(f"https://app.dover.io/apply/job/{jid}/", "other", "Rivet")
    assert d is not None and d.via == "dover"
    assert d.location == "Remote (United States); Boston, MA"
    assert "Visa sponsorship offered: yes" in d.text
    assert asked == [f"https://app.dover.com/api/v1/inbound/application-portal-job/{jid}"]


def test_other_hosts_still_use_the_page_reader(monkeypatch):
    seen = []
    monkeypatch.setattr(http, "get_text", lambda url, **kw: seen.append(url) or "<html></html>")
    assert jd.fetch_detail("https://careers.example.com/jobs/42", "other", "Example") is None
    assert seen == ["https://careers.example.com/jobs/42"]


def test_unread_jd_is_tried_unscreened(monkeypatch):
    from jobagent import screen as sc
    monkeypatch.setattr(sc, "fetch_detail", lambda url, ats, company: None)
    row = {"url": "https://careers-example.icims.com/jobs/1/job", "ats": "icims", "company": "Example"}
    res = sc.screen(row, llm=None, profile={}, term="Summer 2027", jd_max_chars=1000)   # the LLM is never asked
    assert res.stage == "eligible" and res.reason == sc.JD_UNREAD and res.data == {"jd_missing": True}


def test_fit_scoring_leaves_unread_jds_alone():
    import json
    from jobagent import pipeline

    class FakeDB:
        def rows(self, where="1", params=(), **kw):
            return [{"screen_json": json.dumps({"jd_missing": True}), "company": "Example", "title": "SWE Intern"}]
    assert pipeline.score_fit(FakeDB(), llm=None) == 0   # nothing fetched, no LLM built


def test_workday_is_read_from_a_public_copy_of_the_same_posting(monkeypatch):
    """Workday answered every request with a bot check; only the same site and requisition number is the same posting."""
    from jobagent import http, jd
    text = "Analyst internship. " * 40
    copies = [{"external_id": "acme.wd1.myworkdayjobs.com/Careers:/job/Toronto/Risk-Analyst_R200", "description": "wrong " * 200},
              {"external_id": "acme.wd1.myworkdayjobs.com/Careers:/job/Boston/Risk-Analyst_R100-1", "description": text, "location": "Boston"}]
    monkeypatch.setattr(http, "get_public_json", lambda url, **kw: {"data": copies})

    def refused(*a, **kw):
        raise http.RateLimited("Workday 要人机验证，程序不读")
    monkeypatch.setattr(http, "get_json", refused)
    monkeypatch.setattr(http, "get_text", refused)
    url = "https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/Boston/Risk-Analyst_R100"
    d = jd.fetch_detail(url, "workday", "Acme")
    assert d.via == "freehire" and d.location == "Boston" and d.text.startswith("Analyst internship")
    copies[1]["closed_at"] = "2026-12-20T00:00:00Z"
    with pytest.raises(http.RateLimited):  # closed or absent: ask the employer's site, which refuses
        jd.fetch_detail(url, "workday", "Acme")


def test_copies_are_matched_by_site_and_number():
    from jobagent.jd import _posting_key as key
    assert key("https://careers-bocusa.icims.com/jobs/4081/risk-intern/job") == key("bocusa:4081") == ({"bocusa"}, "4081")
    assert key("https://jobs.acme.com/jobs/39005?icims=1") == key("jobs.acme.com:39005") != key("jobs.other.com:39005")
    assert key("https://acme.com/careers") is None


TEXT = "Analyst internship. " * 40


@pytest.fixture
def freehire(monkeypatch):
    """A pretend freehire.me: {path: rows, or one posting}. Records what was asked."""
    pages, asked = {}, []
    monkeypatch.setattr(jd, "_slugs", {}), monkeypatch.setattr(jd, "_closed", {})

    def get(url, params=None, **kw):
        path = url.removeprefix(jd.FREEHIRE)
        asked.append((path, params or {}))
        if path == "/agent/jobs/search" and (params or {}).get("company_slug"):
            path += "?" + params["company_slug"]
        got = pages.get(path, [])
        return {"data": got[(params or {}).get("offset", 0):] if path.endswith("closed-jobs") else got}
    monkeypatch.setattr(http, "get_public_json", get)
    return pages, asked


@pytest.mark.parametrize("url, company, copy", [
    ("https://careers-sig.icims.com/jobs/10820/job?mobile=true", "SIG", {"external_id": "careers.sig.com:10820"}),  # iCIMS and the employer's own page share the number
    ("https://career-schwab.icims.com/jobs/126255/job", "Charles Schwab", {"external_id": "career-schwab.icims.com:126255"}),
    ("https://campus-americas.icims.com/jobs/26246/ai%2c-u.s./job", "Atlassian", {"external_id": "atlassian:26246", "company": "Atlassian"}),
    ("https://wd3.myworkdaysite.com/recruiting/brevanhoward/BH/job/New-York/Trading_JR101583", "Brevan Howard", {"external_id": "careers.brevanhoward.com:BHABHAGBJR101583EXTERNALENGB"}),
    ("https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210774038", "JP Morgan Chase", {"external_id": "jpmc.fa.oraclecloud.com/cx_1001:210774038"}),
    ("https://job-boards.greenhouse.io/robinhood/jobs/8123238", "Robinhood", {"external_id": "robinhood:8123238"}),
    ("https://www.hudsonrivertrading.com/careers/job/?gh_jid=7964062", "Hudson River Trading", {"external_id": "wehrtyou:7964062", "company": "Hudson River Trading"}),
    ("https://ats.rippling.com/studyfetch/jobs/ae12be8f-32a4-469f-8d71-452c8409a92a", "StudyFetch", {"external_id": "studyfetch:ae12be8f-32a4-469f-8d71-452c8409a92a"}),
    ("https://career5.successfactors.eu/sfcareer/jobreqcareer?jobId=66864&company=kerry", "Kerry", {"external_id": "jobs.kerry.com:66864"}),
])
def test_the_same_posting_is_recognised_on_every_system(url, company, copy):
    assert jd._is_copy(jd._posting_key(url), company, copy)
    assert not jd._is_copy(jd._posting_key(url), "Somebody Else", {"external_id": "jobs.somebodyelse.com:" + copy["external_id"].split(":")[-1], "company": "Another Employer"})


def test_two_employers_on_one_workday_address_are_not_mixed_up():
    a, b = (f"https://wd1.myworkdaysite.com/recruiting/{t}/Site/job/NY/Intern_JR1318" for t in ("snapchat", "drivenbrands"))
    assert jd._posting_key(a) != jd._posting_key(b)
    assert not jd._is_copy(jd._posting_key("https://a.com/jobs/12345"), "Acme", {"external_id": "acme:123456", "company": "Acme"})


def test_a_posting_folded_under_another_city_is_found(freehire):
    """One internship in six offices, one of them searchable; the others are "copies" of that card."""
    pages, asked = freehire
    card = lambda slug, req, city: {"public_slug": slug, "company": "M&T Bank", "company_slug": "mt", "title": f"2027 Commercial Credit Internship - {city}", "location": f"{city}, NY",  # noqa: E731
                                    "external_id": f"mtb.wd5.myworkdayjobs.com/Campus:/job/{city}/Credit-Internship_{req}", "description": TEXT}
    pages["/agent/jobs/search"] = pages["/agent/jobs/search?mt"] = [card("rich", "R92488", "Richmond")]
    pages["/jobs/rich/copies"] = [{"public_slug": "rich", "location": "Richmond, VA"}, {"public_slug": "radnor", "location": "Radnor, PA"}, {"public_slug": "boston", "location": "Boston, MA"}]
    pages["/jobs/boston"], pages["/jobs/radnor"] = card("boston", "R92477", "Boston"), card("radnor", "R92478", "Radnor")
    d = jd.public_copy("https://mtb.wd5.myworkdayjobs.com/Campus/job/Boston-MA/2027-Commercial-Credit-Internship_R92477", "M&T Bank", "2027 Commercial Credit Internship - Boston")
    assert d.text.startswith("Analyst internship") and d.location == "Boston, NY"
    assert "/jobs/radnor" not in [p for p, _ in asked]  # the city in our link comes first
    assert jd.public_copy("https://mtb.wd5.myworkdayjobs.com/Campus/job/Boston-MA/2027-Commercial-Credit-Internship_R99999", "M&T Bank") is None


def test_the_day_an_employer_took_a_posting_down(freehire):
    pages, _ = freehire
    pages["/companies"] = [{"slug": "nissan", "name": "Nissan"}, {"slug": "nissan-parts", "name": "Other Parts"}]
    pages["/companies/nissan/closed-jobs"] = [{"external_id": "alliance.wd3.myworkdayjobs.com/nissanjobs:/job/franklin/Finance-Intern_R00214", "closed_at": "2026-12-24T07:00:00Z", "description": TEXT}]
    url = "https://alliance.wd3.myworkdayjobs.com/nissanjobs/job/franklin/finance-intern_r00214"
    assert jd.public_copy(url, "Nissan") is None and jd.copy_closed(url, "Nissan")[0] == "2026-12-24"
    assert jd.copy_closed(url, "Nissan")[1].text.startswith("Analyst internship")
    assert jd.copy_closed(url.replace("r00214", "r00215"), "Nissan") == ("", None)  # not noted: nobody knows
