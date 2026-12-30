"""Crelate and ApplicantStack, and what stops a system nobody wrote an adapter for. Local pages, no network."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import rules
from jobagent.apply import answers, forms
from jobagent.apply.adapters import Adapter, _unread_questions, adapter_for
from jobagent.apply.ats_applicantstack import ApplicantStack
from jobagent.apply.ats_crelate import Crelate


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
        yield pg
        b.close()


def read(page, adapter, body):
    page.goto("https://acme.example/")
    page.set_content(body)
    adapter.tidy(page)
    assert not page.evaluate("window.__jaTidyError || ''")
    return forms.snapshot(page, None).fields


STAR = '<span class="cr-required-indicator"> *</span>'
KENDO = f"""<div class="cr-form-item"><strong>First Name</strong>{STAR}<input type="text" aria-label="Enter First Name" required></div>
<div class="cr-form-item date-answer"><strong>Available Start Date:</strong>{STAR}<span class="k-datepicker"><input id="d" type="text" data-role="datepicker" role="combobox" aria-haspopup="grid" required></span></div>
<div class="cr-form-item yesno-answer"><strong>Are you related to anyone at the company?</strong>{STAR}<span class="k-multiselect"><input id="y" role="combobox" aria-haspopup="listbox"></span></div>
<div class="cr-form-item yesno-answer"><strong>Do you like tea?</strong><span class="k-multiselect"><input id="t" role="combobox" aria-haspopup="listbox"></span></div>""" + "".join(
    f'<div class="cr-form-item short-answer"><strong>{x}</strong><input type="text" id="r{n}{x[0]}"></div>' for n in (1, 2) for x in ("Name:", "Phone:", "Email:"))


def test_crelate(page):
    fields = read(page, Crelate(), KENDO)
    by = {f["label"].rstrip(":"): f for f in fields}
    date = by["Available Start Date"]
    assert date["kind"] == "text" and date["required"]  # it was a list without a single entry
    assert by["Are you related to anyone at the company?"]["required"] and not by["Do you like tea?"]["required"]
    others = [f for f in fields if f["label"].startswith("Reference")]
    assert [f["label"] for f in others] == [f"Reference {n} — {x}" for n in (1, 2) for x in ("Name", "Phone", "Email")]
    assert answers.of_a_reference(fields) == {f["id"] for f in others}  # never the applicant's own name


PICK = """() => { const y = document.getElementById('y'); y.setAttribute('aria-label', 'Yes');
  y.parentElement.insertAdjacentHTML('afterbegin', '<div role="listbox" class="k-chip-list"><div class="k-chip" role="option"><span class="k-chip-label">Yes</span></div></div>'); }"""


def test_a_picked_answer_is_not_the_question(page):
    """Jarrett: once "Yes" was picked, the box was called "Yes" and looked empty."""
    a = Crelate()
    read(page, a, KENDO)
    page.evaluate(PICK)
    a.tidy(page)
    fields = forms.snapshot(page, None).fields
    asked = next(f for f in fields if f["label"].startswith("Are you related"))
    assert asked["value"] == "Yes" and "Yes" not in [f["label"] for f in fields]
    assert next(f for f in fields if f["label"].startswith("Do you like tea"))["value"] == ""


KEEPS = """() => { let kept = null; const d = document.getElementById('d');
  window.jQuery = () => ({ data: () => ({ value: (v) => { kept = v; }, trigger: (n) => { window.told = n; } }) });
  d.addEventListener('blur', () => { d.value = kept ? [kept.getMonth() + 1, kept.getDate(), kept.getFullYear()].join('/') : ''; }); }"""


def test_a_typed_date_stays(page):
    """Kendo empties a box whose own program was never told (Jarrett's start date)."""
    a = Crelate()
    fields = read(page, a, KENDO)
    page.evaluate(KEEPS)
    assert forms.fill_field(page, next(f for f in fields if f["label"].startswith("Available")), "05/17/2027", lambda name: None) is None
    page.locator("#t").focus()
    assert page.locator("#d").input_value() == "5/17/2027" and page.evaluate("window.told") == "change"


ROW = """<tr><td class="qtable_q">%s %s:</td><td><div id="q%s"><span><input type="radio" name="n%s" value="1"> <span>Yes</span></span><span><input type="radio" name="n%s" value="2"> <span>No</span></span></div></td></tr>"""
STACK = "<h2>PERSONAL INFORMATION</h2><table>" + "".join(ROW % (star, q, i, i, i) for i, (star, q) in enumerate(
    [('<font color="#FF0000">*</font>', "Are you legally eligible to be employed in the United States?"), ("", "Have you ever worked for this Company before?")])) + """</table>
<h2>EMPLOYMENT HISTORY</h2><table class="displaytable"><tr><th>Dates Employed</th><th>Employer Name</th></tr>
<tr><td><div>From:</div><input type="text" id="a"><br><div>To:</div><input type="text" id="b"></td><td><input type="text" id="c"><br><input type="text" id="d"></td></tr>
<tr><th>Job Title</th><th>May we Contact?</th></tr><tr><td><input type="text" id="e"></td><td><div id="f"><span><input type="radio" name="g" value="1"> <span>Yes</span></span><span><input type="radio" name="g" value="2"> <span>No</span></span></div></td></tr></table>
<div class="question">Race/Ethnicity:<div class="answer"><table class="radiotable"><tr><td><input type="radio" name="race" value="1"></td><td>Asian<div>A person having origins in Asia</div></td></tr>
<tr><td><input type="radio" name="race" value="0"></td><td>I Choose Not to Respond</td></tr></table></div></div>"""


ROW = '<tr><td><input class="{0}" id="{1}_{2}" name="{3}" type="{4}" value="{2}"></td><td>{5}</td></tr>'
def rows(kind, name, *says): return "<table><tbody>" + "".join(ROW.format("input" + kind, name, 900 + i, name if kind == "radio" else f"{name}_{i}", {"radio": "radio", "check": "checkbox"}[kind], x) for i, x in enumerate(says)) + "</tbody></table>"  # noqa: E302, E704
def cells(tag, *what): return "<tr>" + "".join(f"<{tag}>{x}</{tag}>" for x in what) + "</tr>"  # noqa: E302, E704
def box(i, kind="text"): return f'<input class="as-input" id="b{i}" name="b{i}" type="{kind}">'  # noqa: E302, E704


STAR = "<font color=red>*</font> "
MORE = f"""<form><div class="question">Which school are you in?<div class="answer">{box(1)}</div></div>
  <div class="question">{STAR}How did you hear about this position?<div class="answer"><div id="q2">{rows("check", "q2", "Career Services", "Job Sites", "Other")}</div></div></div>
  <div class="question">{STAR}Which job site?<div class="answer"><div id="q3">{rows("radio", "q3", "Indeed", "LinkedIn")}</div></div></div>
  <table class="qtable"><tr><td class="qtable_q">{STAR}What time zone are you in?:</td><td class="qtable_a"><div id="q4">{rows("radio", "q4", "Eastern", "Central")}</div></td></tr></table>
  <table class="displaytable">{cells("th", "School Name &amp; Location", "Degree Received")}{cells("td", box(5), box(6))}{cells("td", box(7), box(8))}</table>
  <table class="displaytable">{cells("th", "Employer Name &amp; Address", "Job Title")}{cells("td", box(9), box(10))}{cells("th", "Responsibilities")}{cells("td", box(11))}</table>
  <table class="displaytable">{cells("th", "Employer Name &amp; Address", "Job Title")}{cells("td", box(12), box(13))}</table>
  <table class="displaytable">{cells("th", "Name", "Relationship", "Phone Number")}{cells("td", box(14), box(15), box(16))}</table>
  <table class="qtable"><tr><td class="qtable_q">{STAR}Signature (type name):</td><td>{box(17)}</td></tr><tr><td class="qtable_q">{STAR}Date:</td><td><input aria-label="Qtn 1 2" type="date" id="b18"></td></tr></table>
  <div class="alert"><div><div class="checkbox"><label><input id="electronic_signature_approval" type="checkbox"> </label></div></div> I agree that this form may be electronically signed.</div></form>"""


def test_applicantstack_with_bare_questions_and_tables(page):
    """Questions stood as bare text over boxes that had no name, schools and referees were read as jobs."""
    a = ApplicantStack()
    fields = [f for f in read(page, a, MORE) if a.relevant(f)]
    assert [(f["label"], bool(f["required"])) for f in fields] == [
        ("Which school are you in?", False), ("How did you hear about this position?", True), ("Which job site?", True), ("What time zone are you in?", True),
        ("Education 1 — School Name & Location", False), ("Education 1 — Degree Received", False), ("Education 2 — School Name & Location", False), ("Education 2 — Degree Received", False),
        ("Work Experience 1 — Employer Name & Address", False), ("Work Experience 1 — Job Title", False), ("Work Experience 1 — Responsibilities", False),
        ("Work Experience 2 — Employer Name & Address", False), ("Work Experience 2 — Job Title", False),
        ("Signature (type name)", True), ("Date", True), ("I agree that this form may be electronically signed.", True)]  # nobody is made up as a reference
    heard, site, zone = fields[1:4]
    assert (heard["kind"], heard["options"]) == ("checkbox", ["Career Services", "Job Sites", "Other"])
    assert (site["options"], zone["options"]) == (["Indeed", "LinkedIn"], ["Eastern", "Central"])


def test_applicantstack(page):
    """Every yes / no question was called "PERSONAL INFORMATION", and all of them stayed empty."""
    fields = read(page, ApplicantStack(), STACK)
    by = {f["label"]: f for f in fields}
    legal, before = by["Are you legally eligible to be employed in the United States?"], by["Have you ever worked for this Company before?"]
    assert legal["kind"] == "radio" and legal["required"] and not before["required"] and legal["options"] == ["Yes", "No"]
    assert [f["label"] for f in fields if f["label"].startswith("Work")] == [f"Work Experience 1 — {x}" for x in ("From", "To", "Employer Name", "Employer Name (second line)", "Job Title", "May we Contact?")]
    assert by["Race/Ethnicity"]["options"] == ["Asian", "I Choose Not to Respond"]


def test_their_forms_have_addresses_of_their_own():
    at = lambda url: SimpleNamespace(url=url)  # noqa: E731
    assert Crelate().form_url(at("https://jobs.crelate.com/portal/acme/job/41ab?x=1"), None) == "https://jobs.crelate.com/portal/acme/job/apply/41ab"
    assert Crelate().form_url(at("https://jobs.crelate.com/portal/acme/job/apply/41ab"), None).endswith("/job/apply/41ab")
    assert ApplicantStack().form_url(at("https://acme.applicantstack.com/x/detail/a2"), None) == "https://acme.applicantstack.com/x/apply/a2"
    assert rules.detect_ats("https://jobs.crelate.com/portal/acme/job/41ab") == "crelate"
    assert isinstance(adapter_for("crelate", "https://jobs.crelate.com/portal/acme/job/41ab"), Crelate)
    assert isinstance(adapter_for("other", "https://acme.applicantstack.com/x/detail/a2"), ApplicantStack)


def seen(label, value="", options=("Yes", "No"), kind="radio", nth=0):
    return {"label": label, "kind": kind, "value": value, "options": list(options), "nth": nth}


@pytest.mark.parametrize("fields, stops", [
    ([seen("PERSONAL INFORMATION", nth=i) for i in range(5)], 5), ([seen("PERSONAL INFORMATION", "Yes"), seen("PERSONAL INFORMATION", nth=1)], 1),
    ([seen("Click to view options", kind="combobox", options=())], 1), ([seen("Click to view options", "Business", kind="combobox", options=())], 0),
    ([seen("Select...", kind="combobox", options=()), seen("Name", kind="text")], 1), ([seen("Select your gender", kind="select", options=("Male", "Female"))], 0),
    ([seen("Degree", options=("BA", "MS"), nth=i) for i in range(2)], 0),  # rows of schools, left blank on purpose
    ([seen("Select Gender", kind="select", options=("Male", "Female"))], 0), ([seen("Please select preferred shift", options=("Day", "Night"))], 0),  # clear, and optional
    ([seen("May we contact this employer", "Yes"), seen("May we contact this employer", nth=1)], 0),  # the last row of jobs is empty
    ([seen("Please select one of the options below:", kind="select", options=("A", "B"))], 1), ([seen("PERSONAL INFORMATION", options=("Y", "N"), nth=i) for i in range(5)], 5),
    ([seen("Do you still work here?", nth=i) for i in range(2)], 0), ([seen("May we contact them", "")], 0),
    ([seen("Click to view options", kind="combobox"), seen("Click to view options", "Business", kind="combobox")], 0)])  # the page was read twice
def test_a_choice_whose_question_cannot_be_read_is_no_finished_form(page, fields, stops):
    """Picus Capital: gender, two consents and the dates all said "Click to view options", stayed empty, and both checks passed the form."""
    said = _unread_questions(fields)
    assert (f"有 {stops} 道" in said[0]) if stops else not said
    ctx = SimpleNamespace(seen=fields, qa=[])
    assert Adapter().check_before_submit(page, ctx) == said and "读不出" not in " ".join(Crelate().check_before_submit(page, ctx))
