"""Breezy (ats_breezy.py): the row it makes up from a line of the resume goes, the real ones stay.
A local copy of its rows with a fictional applicant."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import resume
from jobagent.apply import ats_breezy, forms
from jobagent.apply.adapters import adapter_for

DATA = {"experience": [{"company": "Acme"}, {"company": "Globex"}], "education": [{"school": "State University"}, {"school": "City College"}]}
PAGE = """<h2>Experience</h2><h3>Work History</h3><ul id=candidatePosition></ul><a href="#">Add Position</a><h3>Education</h3><ul id=candidateSchool></ul><a href="#">Add Education</a>
<script>const NAME = {candidatePosition: 'company_name', candidateSchool: 'school_name'};
function put(model, names) { document.getElementById(model).innerHTML = names.map((n) => `<li><div><input type=text ng-model="${model}.${NAME[model]}" value="${n}"></div><input type=text ng-model="${model}.x" value=what>
  <textarea></textarea><input type=date><p><a href="" onclick="event.preventDefault(); if (!window.stuck) setTimeout(() => this.closest('li').remove(), 300)"><span>Delete</span></a></p></li>`).join(''); }
put('candidatePosition', ['ACME', 'Globex Inc']); put('candidateSchool', ['STATE UNIVERSITY, SCHOOL OF BUSINESS', 'City College', 'STEM extension']);</script>"""


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(PAGE)
        yield page
        browser.close()


CTX = SimpleNamespace(row={"id": "1", "company": "Acme", "resume": "X"}, resume_pdf=None, qa=[])
left = lambda page, model: page.locator(f"#{model} li div input").evaluate_all("es => es.map(e => e.value)")  # noqa: E731


def test_the_row_the_site_made_up_goes(page):
    a = adapter_for("breezy", "https://acme.breezy.hr/p/1")
    assert isinstance(a, ats_breezy.Breezy)
    assert "STEM extension" in a.check(page, forms.snapshot(page, a.root), CTX)[0]
    assert a.prepare(page, CTX)
    assert left(page, "candidateSchool") == ["STATE UNIVERSITY, SCHOOL OF BUSINESS", "City College"]
    assert left(page, "candidatePosition") == ["ACME", "Globex Inc"]
    assert a.check(page, forms.snapshot(page, a.root), CTX) == [] and not a.prepare(page, CTX)


def test_a_misread_name_is_kept_to_be_put_right(page):
    page.evaluate("put('candidateSchool', ['Business Analytics', 'City College'])")  # as many rows as schools: none is too many
    assert not ats_breezy.Breezy().prepare(page, CTX)
    page.evaluate("put('candidateSchool', ['Business Analytics', 'City College', 'STEM extension', ''])")
    assert ats_breezy.Breezy().prepare(page, CTX)
    assert left(page, "candidateSchool") == ["Business Analytics", "City College"]


def test_a_row_that_won_t_go_is_said(page):
    page.evaluate("window.stuck = true")
    with pytest.raises(Exception, match="删不掉"):
        ats_breezy.Breezy().prepare(page, CTX)
