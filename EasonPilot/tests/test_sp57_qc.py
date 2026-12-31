"""Batch 48, looked at again by somebody else: pages that only look like a site out of order, dates a site writes its own way, and sentences beside a release
of those who tell. Fictional applicant, pages built here, no network."""
from datetime import datetime
from types import SimpleNamespace as NS

import pytest
from test_info_release import ASKS, RELEASE, stops, yes  # noqa: F401
from test_reuse import browser  # noqa: F401

from jobagent import config, history
from jobagent.apply import adapters, answers, runner

DOWN = "<h1>503 Service Unavailable</h1>"
SOON = "<p>Scheduled maintenance: this site will be down for maintenance on Sunday.</p>"


@pytest.fixture
def page(browser):  # noqa: F811
    p = browser.new_page()
    p.route("**/*", lambda r: r.abort())
    yield p
    p.close()


@pytest.mark.parametrize("html", [
    # slowed down or turned away, with a 503: never by itself again
    DOWN + "<p>Too many connections from your IP address. Please try again later.</p>", DOWN + "<p>You have exceeded the number of requests allowed.</p>",
    DOWN + "<p>Your request has been throttled.</p>", DOWN + "<p>Suspicious activity was detected from your network.</p>", DOWN + "<p>Your IP is not allowed to access this page.</p>",
    DOWN + "<p>Error 401 Unauthorized</p>", DOWN + "<p>Request unsuccessful. Incapsula incident ID: 1-2-3.</p>",
    # a check for a person that says nothing in words
    DOWN + "<iframe src='https://geo.captcha-delivery.com/captcha/?x=1'></iframe>", DOWN + "<iframe title='Widget containing a Cloudflare security challenge'></iframe>",
    DOWN + "<div class='cf-turnstile'></div>", DOWN + "<div id='px-captcha'></div>",
    # it works now
    "<p>We have sent you an email. Open the link in it to go on.</p>" + SOON, "<h1>This job is no longer available</h1><p>Notice: planned downtime on January 3, 2027.</p>",
    "<p>Our system was down for maintenance yesterday and is back.</p>",
    "<h1>Facilities Technician</h1><p>The service technician performing preventive maintenance reports to the lead.</p>",
    "<h1>Intern</h1><p>You will keep the application under maintenance.</p><button>Apply now</button>"])
def test_not_a_site_out_of_order(page, html):
    page.set_content(html)
    assert adapters.site_down(page) == ""


@pytest.mark.parametrize("html", [
    DOWN, "<h1>503 Service Temporarily Unavailable</h1><hr>nginx", "<h1>Error 503 Backend fetch failed</h1><p>Guru Meditation:</p>",
    "<h1>504 Gateway Timeout ERROR</h1><p>The request could not be satisfied. There might be too much traffic or a configuration error.</p>",
    "<p>Our careers site is temporarily unavailable while we perform scheduled maintenance.</p>", "<p>SAP SuccessFactors is currently unavailable due to scheduled maintenance.</p>",
    "<h1>Unexpected Downtime</h1><p>We are currently experiencing unexpected downtime. Your IP address is: 192.0.2.7</p>"])
def test_a_site_out_of_order(page, html):
    page.set_content(html)
    assert adapters.site_down(page)


def test_already_applied_stays_already_applied(page):
    quiet, a = NS(submit_clicked=False, part_sent=False, code_active=False, turned=""), adapters.Adapter()
    page.set_content("<h1>You applied for this job on December 20, 2026.</h1><p>This site is down for maintenance.</p>")
    for said in ("网站说已经投过", "这个岗位已经通过另一个链接投过（x），不重复投", "岗位已关闭或不再接受申请"):
        e = adapters.Skip(said)
        assert runner._site_was_down(page, a, quiet, e) is e
    page.set_content("<h1>503 Service Unavailable</h1><p>The page you requested could not be loaded.</p>")  # "closed" was read off this
    assert str(runner._site_was_down(page, a, quiet, adapters.Skip("岗位已关闭或不再接受申请"))).startswith("网站在维护")
    e = adapters.Skip("这个岗位已经通过另一个链接投过（x），不重复投")
    assert runner._site_was_down(page, a, quiet, e) is e


@pytest.mark.parametrize("now, meant, other", [
    ("01/05/2026", "2026-05", False), ("01/05/2026", "05/2026", False),  # the day first
    ("2026-04-30", "2026-05", False), ("4/30/2026", "2026-05-01", False), ("12/31/2025", "01/2026", False),  # midnight in another time zone
    ("2026-04-29", "2026-05", True), ("04/2026", "2026-05", True), ("06/01/2023", "2026-05", True), ("05/01/2025", "2026-05", True), ("2025", "2026", True),
    ("2026", "2026-05", False), ("May 2026", "2026-05", False), ("Present", "2026-05", False)])
def test_the_same_date_in_the_sites_own_way(now, meant, other):
    assert runner._other_date({"label": "Work Experience 1 — Start Date", "value": now}, meant) is other


@pytest.mark.parametrize("text", [
    "Information includes the results of my drug test. {}", "Background information means medical records and credit reports. {}",
    "{} “Background information” includes medical and drug test records.", "{} (The term information includes the results of physical examinations.)",
    "{} Drug test results are covered too.", "{} Claims arising from my employment are released as well.", "{} By signing I give up the same rights as to any other matter.",
    "{}\n- any injury suffered in a pre-employment test\n- any decision made by automated tools"])
def test_what_stands_beside_the_two_sentences_counts(yes, text):  # noqa: F811
    assert stops(text.format(f"{ASKS} {RELEASE}"))


def test_the_two_sentences_alone_still_pass(yes):  # noqa: F811
    assert not stops(f"I certify that the information in this application is true. Any offer depends on a background check. {ASKS} {RELEASE} My signature is binding.")


def test_one_application_is_told_once(monkeypatch, tmp_path):
    csv = tmp_path / "a.csv"
    csv.write_text("公司名称,岗位名称,申请时间,状态\nAcme,IT Intern - Summer 2027,2026-12-24 10:00,已提交\n", encoding="utf-8")
    monkeypatch.setattr(config, "APPLICATIONS_CSV", csv)
    monkeypatch.setattr(answers, "also_sent", {history.company_key("Acme"): [(datetime(2026, 12, 24, 10, 1), "IT Intern (Summer 2027)"), (datetime(2026, 12, 25), "Data Intern")]})
    assert answers.applied_note("Acme").count("IT Intern") == 1 and "Data Intern" in answers.applied_note("Acme")
