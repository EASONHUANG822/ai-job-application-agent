"""A site that is out of order for the moment: "Unexpected Downtime … 503 Service Unavailable" was called a
missing form, and those jobs were never tried again. Fictional applicant, pages built here."""
import pytest
from playwright.sync_api import Error as PlaywrightError
from test_frozen_after_next import LikeWorkday, Steps
from test_reuse import LLM, Site, _own_cache, browser, fill  # noqa: F401

from jobagent.apply import adapters, runner

APPLICANTPRO = """<div><h1>Unexpected Downtime</h1><p>We are currently experiencing unexpected downtime,</p><p>and we are working to bring the site up as quickly
 as possible.</p><h2>503 Service Unavailable</h2><p>Support ID: <b>5bd4bc1b-2db3-4d78-bae9-67793f8bddad</b></p><p>Your IP address is: 192.0.2.7</p>
 <p>The web server reported a Service Unavailable error.</p><p>Thank you for your patience!</p></div>"""
LAST = "网站在维护或者临时宕机"  # manager.after_maintenance and apply_jobs.SITE_DOWN know it by the first words


@pytest.fixture
def page(browser):  # noqa: F811
    p = browser.new_page()
    yield p
    p.close()


@pytest.mark.parametrize("html, down", [
    (APPLICANTPRO, True),
    ("<center><h1>502 Bad Gateway</h1></center><hr><center>nginx</center>", True),
    ("<h1>504 Gateway Time-out</h1><p>The server didn't respond in time.</p>", True),
    ("<h1>Service Unavailable</h1><hr><p>HTTP Error 503. The service is unavailable.</p>", True),
    ("<h1>Service Unavailable (503)</h1>", True),
    ("<h1>We’ll be back soon</h1><p>Our careers site is currently undergoing scheduled maintenance.</p>", True),
    ("<p>The application is unavailable due to planned system maintenance.</p>", True),
    ("<p>This site is down for maintenance.</p>", True),
    # turned away or slowed down: as before, never by itself again
    ("<h1>403 Forbidden</h1>", False),
    ("<h1>Access Denied</h1><p>503 Service Unavailable</p>", False),
    ("<h1>429 Too Many Requests</h1>", False),
    ("<h1>503 Service Unavailable</h1><p>Rate limit exceeded, slow down.</p>", False),
    ("<h1>503 Service Unavailable</h1><p>To discuss automated access please contact us.</p>", False),
    ("<h1>503 Service Unavailable</h1><p>Checking your browser before you go on.</p>", False),
    ("<p>We'll be right back... Sorry for the inconvenience!</p><p>Additional security check is required</p><p>I am human</p>", False),  # Teva
    # a page that works
    ("<h1>Maintenance Intern</h1><p>Our site is under maintenance contracts with three firms.</p>" + "<p>You will plan scheduled maintenance and outages.</p>" * 20, False),
    ("<h1>Data Intern</h1><p>Suite 503, Saint Louis</p>", False),
    ("<h1>This job is no longer available</h1>", False),
    ("<h1>503 Service Unavailable</h1><form><label for=n>Name</label><input id=n></form>", False),
    ("", False),
])
def test_a_page_that_says_the_site_is_out_of_order(page, html, down):
    page.set_content(html)
    assert bool(adapters.site_down(page)) is down, adapters.site_down(page)


class Down(Site):
    def __init__(self, html=APPLICANTPRO):
        self.html = html


class Generic(Down):
    name, root = "generic", None


@pytest.mark.parametrize("adapter", [Down, Generic])
def test_the_job_is_put_down_as_the_sites_trouble(fill, monkeypatch, adapter):  # noqa: F811
    monkeypatch.setattr(runner, "_until_form", lambda *a: None)
    out, _ = fill(adapter(), LLM(), mode="submit")
    assert out.status == "failed" and out.reason.startswith(LAST) and "503" in out.reason and "没有提交" in out.reason and not out.turned


def test_also_when_a_button_was_waited_for_on_that_page(fill):  # noqa: F811
    class Waits(Down):
        def open(self, page, row, ctx, snapshot):
            super().open(page, row, ctx, snapshot)
            page.click("text=Apply now", timeout=300)
    out, _ = fill(Waits(), LLM(), mode="submit")
    assert out.status == "failed" and out.reason.startswith(LAST)


def test_a_refusal_and_a_missing_form_are_told_as_before(fill, monkeypatch):  # noqa: F811
    monkeypatch.setattr(runner, "_until_form", lambda *a: None)
    out, _ = fill(Down("<h1>403 Forbidden</h1>"), LLM(), mode="submit")
    assert out.status == "blocked" and out.reason.startswith("网站拒绝访问")
    out, _ = fill(Down("<h1>Careers</h1><p>Nothing here.</p>"), LLM(), mode="submit")
    assert out.status == "failed" and out.reason.startswith("页面上没有找到申请表")


@pytest.mark.parametrize("adapter, status", [(Steps, "unconfirmed"), (LikeWorkday, "failed")])
def test_out_of_order_right_after_next(fill, monkeypatch, adapter, status):  # noqa: F811
    """On some sites that press sends the application (American Farm Bureau): never filled a second time there."""
    monkeypatch.setattr(runner, "_until_form", lambda *a: None)
    monkeypatch.setattr(runner, "press_through", lambda page, button: page.set_content(APPLICANTPRO))
    out, _ = fill(adapter(), LLM(), mode="submit")
    assert out.status == status and "503" in out.reason and out.reason.startswith(LAST) is (status == "failed"), out.reason
    assert ("查邮箱" in out.reason) is (status == "unconfirmed")


def test_once_submit_was_pressed_nothing_is_put_back(page):
    from types import SimpleNamespace as NS
    page.set_content(APPLICANTPRO)
    quiet = dict(submit_clicked=False, part_sent=False, code_active=False, turned="")
    e, a = adapters.Failed("页面上没有找到申请表"), adapters.Adapter()
    assert str(runner._site_was_down(page, a, NS(**quiet), e)).startswith(LAST)
    for pressed in ("submit_clicked", "part_sent", "code_active"):
        assert runner._site_was_down(page, a, NS(**quiet | {pressed: True}), e) is e
    for other in (adapters.Unconfirmed("x"), adapters.Walled("x"), adapters.Failed("网站在维护，过几个小时程序自己再试"), PlaywrightError("x")):
        assert (runner._site_was_down(page, a, NS(**quiet), other) is other) is not isinstance(other, PlaywrightError)
