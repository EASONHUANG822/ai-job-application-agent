"""QC of batch 36: what must not get through. Local pages and a fictional applicant only."""

from types import SimpleNamespace

import pytest

from jobagent import config
from jobagent.apply import accounts, adapters, answers, forms
from jobagent.apply.ats_paycor import Paycor
from jobagent.apply.ats_successfactors import _CREATE
from jobagent.apply.ats_teamtailor import Teamtailor
from test_reuse import browser  # noqa: F401


@pytest.fixture
def page(browser):  # noqa: F811
    page = browser.new_page()
    yield page
    page.close()


@pytest.mark.parametrize("said, pay", [
    ("$20.00 USD and 40 hour week", {}), ("Pay range: $20 USD - 40 hours", {}), ("Salary: $25 USD to 30 interns", {}),
    ("Pay: $20.00 USD - 30.00 USD per hour", {"amount": "25", "per": "hour"}), ("$75K USD to 102K USD annually", {"amount": "88500", "per": "year"}),
    ("Pay Range: Undergraduate $23.15 USD - $29.18 USD Graduate $39.07 USD - $40.22 USD", {"amount": "40", "per": "hour"}),
    ("Pay Range: $200 USD - $250 USD per day", {}), ("Compensation: $25,000 USD - $30,000 USD sign-on bonus", {})])
def test_usd_between_the_figures(said, pay):
    assert answers.posted_pay(said) == pay


@pytest.mark.parametrize("label, said, typed", [
    ("Desired pay /hr", "$88500 per year", ""), ("Salary (per hr)", "$88500 per year", ""), ("Salary per mo.", "$88500 per year", ""), ("Desired Compensation Per Pay Period", "$88500 per year", ""),
    ("Salary Expectations ($K)", "$88500 per year", ""), ("Salary Expectations (in K)", "$88500 per year", ""), ("Salary Expectations", "$88.5k per year", ""), ("Salary Expectations", "$88K/year", ""),
    ("Desired Salary", "$1.5 million per year", ""), ("Desired Salary", "$88,500.00 per year", "88500"), ("Desired Wage", "$88500 per year", "88500"), ("Desired pay per hr", "$23 per hour", "23")])
def test_a_yearly_figure_only_where_it_belongs(label, said, typed):
    assert answers.bare_pay(label, said) == typed


def test_the_apartment_in_its_own_box_only():
    profile = {"contact": {"address": {"street": "123 Main St", "line2": "Apt 4B"}}}
    f = lambda i, label: {"id": i, "label": label, "kind": "text", "value": ""}  # noqa: E731
    got = lambda *fs: {k: it.value for k, it in answers._own_address(list(fs), profile).items()}  # noqa: E731
    for first, second in (("Address 1", "Address 2"), ("Address 1:", "Address 2:"), ("Street Address 1", "Street Address 2 (optional)")):
        assert got(f("1", first), f("2", second)) == {"1": "123 Main St", "2": "Apt 4B"}, first
    for other in ("Address 2 City", "Address 2 - State", "Address 2 Zip Code", "Address 2 (previous address)", "Street Address 2 years ago"):
        assert got(f("1", "Street Address"), f("2", other)) == {"1": "123 Main St, Apt 4B"}, other


@pytest.mark.parametrize("wide", [
    "Only recruiters managing jobs I apply to (and recruiters for similar jobs; not recommended)", "Only recruiters managing jobs I apply to (not recommended; also shares your profile with the talent community)",
    "Only recruiters in the companies I apply to (including affiliates worldwide - not recommended)", "Only recruiters managing jobs I apply to (future jobs too, limits your opportunities)",
    "Only recruiters managing jobs I apply to (not recommended) (and other group companies)", "All recruiters (choosing only jobs you apply to is not recommended)", "Any recruiter worldwide (only this option does not limit your chances)"])
def test_more_people_named_in_the_same_brackets(wide):
    assert not accounts.narrowest(wide)


@pytest.mark.parametrize("own", ["Only recruiters managing jobs I apply to (not recommended by the company)", "Only recruiters managing jobs I apply to (this limits your opportunities for future positions)",
                                 "Only L&P recruiters managing jobs I apply to (this section is not recommended and limits your chances of being considered for other L&P jobs)"])
def test_advice_in_brackets_changes_nothing(own):
    assert accounts.narrowest(own)


@pytest.mark.parametrize("staff", ["Current employee? %s", "<h3>Current Employees</h3><p>%s</p>", "Employees of CalPortland: %s", "Internal candidates please %s"])
def test_apply_here_for_the_staff_is_not_the_way_in(page, staff):
    link = "<a href='#' onclick=\"window.hit='%s'; return false\">Apply here</a>"
    page.set_content(f"<div>{staff % (link % 'staff')}</div><div>New Applicant? {link % 'new'}</div>")
    assert accounts._follow(page, _CREATE) and page.evaluate("window.hit") == "new"
    page.set_content(f"<div>{staff % (link % 'staff')}</div>")
    page.evaluate("window.hit = null")
    assert not accounts._follow(page, _CREATE) and page.evaluate("window.hit") is None
    page.set_content(f"<a href='#'>Current Employees Apply Here</a><div>Not a current employee? {link % 'new'}</div>")
    assert accounts._follow(page, _CREATE) and page.evaluate("window.hit") == "new"


BAR = """<h1>Data Intern</h1><button id=apply onclick='window.applied = 1'>Apply now</button><div id="truste-consent-track" role="dialog" style="position:fixed;left:0;right:0;bottom:0;height:120px;background:#eee;z-index:9">We use cookies. %s</div>
<script>window.hit = []; document.querySelectorAll('#truste-consent-track button').forEach((x) => x.addEventListener('click', () => { window.hit.push(x.id); if (x.id !== 'truste-show-consent') x.parentElement.style.display = 'none'; }));</script>"""
SETTINGS = '<button id="truste-consent-button">Accept All</button><button id="truste-show-consent">Cookies Settings</button>'
OVER = """<script>document.getElementById('truste-show-consent').addEventListener('click', () => { const o = document.createElement('div'); o.className = 'truste_box_overlay'; o.style.cssText = 'position:fixed;inset:0;background:#0008;z-index:99';
  o.innerHTML = '<iframe class="truste_popframe" style="width:600px;height:300px;background:#fff"></iframe>'; document.body.append(o); o.querySelector('iframe').srcdoc = `<h2>Cookie preferences</h2><a href="#" onclick="parent.hit.push('yes')">Accept All</a>%s`; });</script>"""


@pytest.mark.parametrize("no, said, hit", [("", False, ["truste-show-consent"]), ("""<a href="#" onclick="parent.hit.push('no')">Decline All</a>""", True, ["truste-show-consent", "no"])])
def test_settings_opened_for_nothing_are_put_away(page, no, said, hit):
    """The narrow bar was in nobody's way; the settings lay over the whole posting, and every further look took three seconds."""
    page.set_content(BAR % SETTINGS + OVER % no)
    assert adapters.deny_usercentrics(page) is said
    assert adapters.deny_usercentrics(page) is False and page.evaluate("window.hit") == hit, "once on a page"
    page.locator("#apply").click(timeout=700)
    assert page.evaluate("window.applied") == 1


@pytest.mark.parametrize("button, pressed", [
    ('<button id="truste-consent-close">Accept and close</button>', False), ('<button id="truste-consent-close" aria-label="Accept cookies and close">×</button>', False), ('<button id="truste-consent-required">Agree and Proceed</button>', False),
    ('<button id="truste-consent-required">Accept only required cookies</button>', True), ('<button id="truste-consent-required">Accept Required</button>', True), ('<button id="truste-consent-close" aria-label="Close">×</button>', True)])
def test_a_yes_under_another_name_is_not_pressed(page, button, pressed):
    page.set_content(BAR % button)
    assert adapters.deny_usercentrics(page) is pressed and bool(page.evaluate("window.hit")) is pressed


@pytest.mark.parametrize("text, errors, sent", [
    ("We appreciate your interest in joining the team and the effort you put into your application.", [], True), ("Due to the volume we are unable to contact every applicant. See our jobs.", [], True),
    ("Thank you for your application! If you have already applied before, we will use the newest one.", [], True), ("", [], False), ("  \n ", [], False), ("Acme Careers", ["Resume is required."], False),
    ("An error occurred while processing your request.", [], False), ("Something went wrong. Please try again.", [], False), ("Your session has expired.", [], False), ("Your application could not be submitted.", [], False),
    ("Your application has not been received.", [], False), ("Our records show you have already applied for this position.", [], False), ("Service Unavailable. The page is unavailable", [], False)])
def test_paycors_address_is_no_proof_when_the_page_says_otherwise(text, errors, sent):
    s = SimpleNamespace(text=text, url="https://recruitingbypaycor.com/career/ShowConfirmation.action", title="", fields=[], buttons=[], errors=errors, wizard=None)
    assert Paycor().is_success(s) is sent


AT = "https://careers.acme.com/jobs/708927-intern/applications/"


@pytest.mark.parametrize("link, pressed", [
    (f'<a href="{AT}verify_email/t">Complete application</a>', True), ('<a href="/en/jobs/708927-intern/applications/verify_email/t">Complete application</a>', True), ('<a href="../verify_email/t">Complete application</a>', True),
    ('<a href="https://careers.acme.com.evil.example/jobs/708927-intern/applications/verify_email/t">Complete application</a>', False), ('<a href="https://careers.acme.com@evil.example/jobs/708927-intern/applications/verify_email/t">Complete application</a>', False),
    ('<a href="https://evil.example/?u=https://careers.acme.com/jobs/708927-intern/applications/verify_email/t">Complete application</a>', False), (f'<a href="{AT}verify_email/../../../1-other/applications/new">Complete application</a>', False),
    ('<a href="/jobs/1-other/applications/verify_email/t">Complete application</a>', False), (f'<a href="{AT}new">Complete application</a>', False), ('<a href="javascript:void(0)">Complete application</a>', False),
    ('<span role="link">Complete application</span>', False), ('<a href="#" id=x>Complete application</a><script>Object.defineProperty(x, "href", {get() { throw new Error("gone"); }})</script>', False),
    (f'<a href="{AT}verify_email/t">Complete application</a><a href="{AT}verify_email/u">Complete application</a>', False)])
def test_only_this_postings_own_link_completes_it(page, monkeypatch, link, pressed):
    monkeypatch.setattr("jobagent.code_access.activation_mailbox", lambda address: SimpleNamespace(wait_for=lambda *args, **kw: AT + "confirm_email/t"))
    opened = []

    def serve(route):
        opened.append(route.request.url)
        route.fulfill(content_type="text/html", body="<h1>Confirm</h1>" + link if "/confirm_email/" in route.request.url else "<p>there</p>")
    page.route("**/*", serve)
    page.goto(AT + "email_verification_needed")
    assert Teamtailor().finish_by_mail(page, forms.snapshot(page, None), SimpleNamespace(profile=config.profile()), None)
    after = [u for u in opened[opened.index(AT + "confirm_email/t") + 1:] if "favicon" not in u]
    assert bool(after) is pressed and all("/jobs/708927-intern/applications/verify_email/t" in u for u in after)
