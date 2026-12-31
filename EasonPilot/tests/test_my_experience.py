"""Workday sections that an employer renamed "My Experience", the title every such step has anyway."""
from types import SimpleNamespace

import pytest

from jobagent.apply import forms
from jobagent.apply.adapters import _ENTRIES_JS, Workday
from jobagent.apply.audit import missing_entries


@pytest.fixture(scope="module")
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def _entry(n):
    drop = '<button type="button">Delete</button>' if n > 1 else ""
    return f"""<div><h4>My Experience {n}</h4>{drop}<label for="t{n}">Job Title*</label><input id="t{n}" value="Intern {n}" required>
      <label for="c{n}">Company*</label><input id="c{n}" value="Firm {n}" required></div>"""


PAGE = """<form id="f"><h2>My Experience</h2><h3>My Experience</h3><p>DRIVER CANDIDATES: Please record your past 10 years.</p>%s
  <button type="button">%s</button><h3>Resume/CV</h3><button type="button">Add</button><h3>Social Network URLs</h3></form>"""


def test_sysco_names_its_jobs_my_experience(page):
    page.set_content(PAGE % ("".join(map(_entry, (1, 2, 3))), "Add Another"))
    labels = [f["label"] for f in forms.snapshot(page, "#f").fields]
    assert labels[0] == "Work Experience 1 — Job Title" and labels[-1] == "Work Experience 3 — Company"
    workday = Workday.__new__(Workday)
    workday.root = "#f"
    assert workday._entries(page) == {"work": 3}  # the three the site read from the resume: none is added
    assert page.locator('[data-ja-add="work"]').all_inner_texts() == ["Add Another"]


def test_the_title_alone_is_no_section(page):
    """Everywhere else "My Experience" stands above the real sections."""
    page.set_content("""<form id="f"><h2>My Experience</h2><h3>Work Experience</h3><button type="button">Add</button>
      <h3>Education</h3><button type="button">Add</button><h3>Languages</h3><button type="button">Add</button></form>""")
    assert page.evaluate(_ENTRIES_JS, None) == {"work": 0, "edu": 0}
    assert page.locator("[data-ja-add]").count() == 2
    page.set_content('<form id="f"><h2>My Experience</h2><h3>Resume/CV</h3><button type="button">Add</button></form>')
    assert page.evaluate(_ENTRIES_JS, None) == {}


def _review(page, body):
    page.set_content(f"<body><h2>Review</h2>{body}</body>")
    workday = Workday.__new__(Workday)
    workday._targets = lambda ctx: {"work": 3, "edu": 2}
    return workday.check_before_submit(page, SimpleNamespace(sections={"work"}))


def test_the_review_page_counts_them_too(page):
    three = "<h3>My Experience</h3><h3>My Experience</h3>" + "".join(f"<h4>My Experience {n}</h4><p>Intern</p>" for n in (1, 2, 3))
    assert _review(page, three) == []
    assert _review(page, three.replace("<h4>My Experience 3</h4>", "")) == ["Review 页上Work Experience只有 2 段（简历上有 3 段）"]
    assert _review(page, "<h3>My Experience</h3><h3>Work Experience</h3>" + "".join(f"<h4>Work Experience {n}</h4>" for n in (1, 2, 3))) == []
    text = "My Experience\nMy Experience 1\nJob Title\nIntern\n"
    assert [p.field for p in missing_entries(text, {"work": 2})] == ["工作经历条数"]
    assert missing_entries("My Experience\nWork Experience\nWork Experience 1\nWork Experience 2\n", {"work": 2}) == []
