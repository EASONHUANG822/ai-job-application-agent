"""Ocean Spray calls the jobs "Job History" and its entries "Job History 1". A draft's three jobs, not seen as such, were entered
a second time. Made-up page."""
import re

import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import adapters, forms


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page()
        b.close()


ENTRY = '<div role="group" aria-labelledby="h{n}"><h4 id="h{n}">Job History {n}</h4><button>Delete</button><label>Job Title*<input id="t{n}" required value="{v}"></label></div>'


def html(jobs):
    rows = "".join(ENTRY.format(n=i + 1, v=v) for i, v in enumerate(jobs))
    return f'<h2>My Experience</h2><h3>Job History</h3>{rows}<button>{"Add Another" if jobs else "Add"}</button><h3>Education</h3><button>Add</button>'


@pytest.mark.parametrize("jobs", [[], ["Intern"], ["Intern", "Analyst", "Clerk"]])
def test_the_entries_are_counted(page, jobs):
    page.set_content(html(jobs))
    assert page.evaluate(adapters._ENTRIES_JS, None) == {"work": len(jobs), "edu": 0}
    assert page.locator('[data-ja-add="work"]').count() == 1


def test_the_last_one_can_be_deleted(page):
    page.set_content(html(["Intern", "Analyst"]))
    page.evaluate("document.querySelectorAll('button').forEach((b) => { if (b.innerText === 'Delete') b.onclick = () => b.parentElement.remove(); })")
    assert page.evaluate(adapters._ENTRIES_JS, "work") and page.evaluate(adapters._ENTRIES_JS, None)["work"] == 1


def test_their_boxes_are_named_like_everywhere_else(page):
    page.set_content(html(["Intern", "Analyst"]))
    assert [f["label"] for f in forms.snapshot(page, "body").fields if "Job Title" in f["label"]] == ["Work Experience 1 — Job Title", "Work Experience 2 — Job Title"]


@pytest.mark.parametrize("text, yes", [("Job History", True), ("Your Job History (Optional)", True), ("Job History at this company", False), ("Job Details", False), ("Job Alerts", False)])
def test_only_that_heading(text, yes):
    assert bool(re.fullmatch(forms.WORK_SECTION, text, re.I)) is yes
