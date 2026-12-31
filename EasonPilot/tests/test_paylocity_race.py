"""Paylocity's page of identity questions: the words over the list of races belong to nobody in the page's source."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import adapters
from jobagent.apply.forms import snapshot

RACES = """<div><label>What is your ethnic/racial identity?</label><div data-automation-id="ethnicityOptions-wrapper" type="dropdown-wrapper"><div>
  <div aria-expanded="false" aria-haspopup="listbox" aria-owns="l" id="ethnicityOptions-select-wrapper"><div><div id="ethnicityOptions-input-action-area">%s</div>
  <div><div class="input-select-input-single-value">%s</div><div><input aria-autocomplete="list" id="ethnicityOptions" type="text" value=""></div></div></div></div></div>
  <span>Select from the provided list or add your own</span></div></div>
<div type="dropdown-wrapper"><div><label for="pronounOptions"><span>What are your pronouns?<em>(optional)</em></span><div><div aria-haspopup="listbox">
  <div class="input-select-input-single-value">--</div><input aria-autocomplete="list" id="pronounOptions" type="text" value=""></div></div></label></div></div>"""


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def labels(page, *inside):
    page.set_content("<h2>Optional Identity Questions</h2>" + RACES % inside)
    return [f["label"] for f in snapshot(page).fields]


def test_the_words_before_the_list_are_its_question(page):
    assert labels(page, "", "Select an Item") == ["What is your ethnic/racial identity?", "What are your pronouns?(optional)"]
    assert not adapters._unread_questions(snapshot(page).fields)
    # the choice, once made, isn't the question either
    assert labels(page, "", "Prefer not to say")[0] == labels(page, "<span>Asian</span>", "")[0] == "What is your ethnic/racial identity?"


def test_a_label_of_something_else_is_left_alone(page):
    page.set_content('''<label for="city">City</label><div type="dropdown-wrapper"><div><div>Select an Item</div>
        <input aria-autocomplete="list" id="x" type="text"></div></div><input id="city">''')
    assert [f["label"] for f in snapshot(page).fields].count("City") == 1


def test_a_job_that_was_taken_down_is_closed_not_a_missing_form(page):
    """Paylocity leads it to /JobNotFound: the job was left to the applicant as one to be sent by hand."""
    from jobagent.apply.adapters import Adapter, Skip
    base = "https://recruiting.paylocity.com/Recruiting/Jobs/"

    def show(route):
        if route.request.url == base + "Details/1/acme":
            return route.fulfill(status=302, headers={"location": base + "JobNotFound"})
        route.fulfill(content_type="text/html", body="<h1>Sorry</h1><a href='#'>See all openings</a>" if "NotFound" in route.request.url else "<h1>Data Intern</h1><button>Apply</button>")
    page.route("https://recruiting.paylocity.com/**", show)
    try:
        with pytest.raises(Skip, match="岗位已关闭"):
            Adapter().open(page, {"url": base + "Details/1/acme"}, None, snapshot)
        page.goto(base + "Details/2/acme")
        assert not Adapter().is_closed(snapshot(page))
    finally:
        page.unroute("https://recruiting.paylocity.com/**")
    for path, closed in (("https://x.com/careers/job-expired", True), ("https://x.com/JobNotFound?id=3", True), ("https://x.com/jobs/closed-loop-engineer-intern", False), ("https://x.com/jobs/1", False),
                         ("https://x.com/job-closed/apply", False)):
        assert bool(adapters._CLOSED_AT.search(adapters.urlsplit(path).path)) is closed, path
