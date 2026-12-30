"""QC of batch 48. Local pages, fictional applicant, no network."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, resume
from jobagent.apply import answers, forms, runner
from jobagent.apply.ats_phenom import Phenom

DATA = {"experience": [{"company": "Acme", "title": "Data Analyst Intern", "start": "2026-04", "end": "2026-07", "location": "Boston, MA", "bullets": ["Built reports."]},
                       {"company": "Beta", "title": "Research Assistant", "start": "2024-06", "end": "2024-09", "location": "Austin, TX", "bullets": ["Cleaned data."]}],
        "education": [{"school": "Example University", "degree": "Master of Science", "level": "master", "field": "Finance", "start": "2025-08", "end": "2027-05"}]}


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page()
        b.close()


def form(jobs, school="Example University", title="Job Title", size=60):
    box = lambda kind, n, key, label, v: f'<div class="field"><label for="{kind}Data[{n}].{key}">{label}<span>*</span></label><input type="text" id="{kind}Data[{n}].{key}" value="{v}" maxlength="{size}" required></div>'  # noqa: E731
    rows = "".join(box("experience", n, "companyName", "Most recent employer", c) + box("experience", n, "title", title, t) + box("experience", n, "fromTo.startDate", "From", a) for n, (c, t, a) in enumerate(jobs))
    return f'<div class="phenom-form-container"><form class="rjsf">{rows}{box("education", 0, "schoolName", "School or University", school)}<button type="button">Next</button></form></div>'


GOOD = [("Acme", "Data Analyst Intern", "04/2026"), ("Beta", "Research Assistant", "06/2024")]


@pytest.mark.parametrize("jobs, school, stops", [
    (GOOD, "Example University", False), (GOOD[::-1], "Example University", False), (GOOD[:1], "Example University", True), ([GOOD[0], ("Beta", "Research Assistant", "")], "Example University", True),
    (GOOD, "Riverton College", True)])
def test_phenom_looks_at_the_entries(page, monkeypatch, jobs, school, stops):
    """Their names alone changed nothing: no system but the one that calls entry_problems has it."""
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    page.set_content(form(jobs, school))
    a = Phenom()
    a.tidy(page)
    assert bool(a.check(page, forms.snapshot(page, a.root), SimpleNamespace(row={"resume": "X"}, unlisted=()))) is stops


def test_the_limit_of_a_title_by_its_short_name(page):
    page.set_content(form(GOOD, title="Title", size=25))
    a = Phenom()
    a.tidy(page)
    assert [f.get("maxlength") for f in forms.snapshot(page, a.root).fields if f["label"].endswith("— Title")] == [25, 25]


# as react-datepicker does it: what is typed stands there until the calendar closes; then the date it could read, or the one before
PICKER = """<div class="field"><label for="d">Date</label><div class="react-datepicker-wrapper"><div class="react-datepicker__input-container"><input type="text" id="d" value="%s"></div></div></div>
<script>(() => { const e = document.getElementById('d'), reads = new RegExp(%r); let held = e.value;
  const open = () => { if (document.querySelector('.react-datepicker-popper')) return; const p = document.createElement('div'); p.className = 'react-datepicker-popper';
    p.innerHTML = '<div class="react-datepicker">' + (%s ? [2020, 2021, 2022].map((y) => '<div class="react-datepicker__year-text">' + y + '</div>').join('') : '') + '</div>'; e.closest('.field').append(p);
    p.querySelectorAll('.react-datepicker__year-text').forEach((y) => { y.onclick = () => { held = y.textContent; shut(); }; }); };
  const shut = () => { document.querySelectorAll('.react-datepicker-popper').forEach((p) => p.remove()); e.value = held; };
  e.onfocus = e.onclick = open; e.oninput = () => { if (reads.test(e.value)) held = e.value; };
  document.addEventListener('mousedown', (ev) => { if (ev.target === document.body) shut(); }); })()</script>"""


@pytest.mark.parametrize("held, reads, years, want, now, wrong", [
    ("06/2024", r"^\d\d/\d{4}$", 0, "04/2026", "04/2026", False),
    ("06/2024", r"^\d\d/\d{4}$", 0, "April 2026", "04/2026", False),  # the month is right, the writing wasn't
    ("06/2024", "^never$", 0, "04/2026", "06/2024", True),  # it was reported as filled, and the old date went out
    ("06/2024", r"^\d\d/\d{4}$", 0, "June 2024", "06/2024", False),
    ("2020", "^never$", 1, "2022", "2022", False), ("2020", "^never$", 1, "2040", "2020", True), ("", "^never$", 1, "2021", "2021", False), ("", "^never$", 0, "04/2026", "", True)])
def test_a_calendar_that_takes_the_text_back(page, held, reads, years, want, now, wrong):
    page.set_content(PICKER % (held, reads, years))
    f = next(f for f in forms.snapshot(page).fields if f["label"] == "Date")
    said = forms.fill_field(page, f, want, lambda v: None)
    page.evaluate("document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))")
    assert page.input_value("#d") == now and bool(said) is wrong


@pytest.mark.parametrize("value, stays", [("07/2026", True), ("7/26", True), ("2026-07", True), ("07.2026", True), ("Jul 2026", True), ("May 2026", True), ("Present", True), ("2026", True),
                                          ("Negotiable", False), ("$25.50", False), ("25.50", False), ("25-30", False), ("60,000-80,000", False), ("60000", False), ("25 per hour", False), ("Open", False)])
def test_only_a_date_under_to_stays(value, stays):
    got = answers._deterministic({"id": "f", "label": "To", "kind": "text", "value": value, "required": False}, config.profile(), None)
    assert (got is None) if stays else (got.basis == "clear" and got.value == "")


@pytest.mark.parametrize("label, now", [("What are your salary requirements?", "25"), ("Desired hourly rate", "25"), ("Current salary", "Negotiable"), ("What was your final salary at your last job?", "Negotiable"),
                                        ("Notice period", "Negotiable"), ("Minimum bonus expected", "Negotiable")])
def test_no_figure_is_made_up_for_an_earlier_pay(page, label, now):
    page.set_content(f'<form><div class="errorMessageContent" role="alert">The field "{label}" contains an invalid value.</div><label for="s">{label}</label><input id="s" value="Negotiable"></form>')
    ctx = SimpleNamespace(profile={"defaults": {"salary_expectation": "Negotiable", "salary_if_number": {"hour": 25, "year": 52000}}}, qa=[], seen=[])
    assert runner._plain_pay(page, forms.snapshot(page), ctx) is (now == "25") and page.input_value("#s") == now
