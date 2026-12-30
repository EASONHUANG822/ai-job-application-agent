"""QC of batch 45: Phenom's form in other shapes, the page after Submit, ApplicantStack's red list. Local pages and a fictional applicant only."""
import json
from types import SimpleNamespace

import pytest

from jobagent import config
from jobagent.apply import forms, runner
from jobagent.apply.adapters import Skip, Stalled, Unconfirmed
from jobagent.apply.ats_applicantstack import ApplicantStack
from jobagent.apply.ats_phenom import Phenom
from jobagent.rules import detect_ats
from test_site_forms import browser, job, site  # noqa: F401

ROW = {"url": "https://careers.example.test/us/en/job/EXAUS1EXTERNALENUS?ats=phenom", "company": "Acme", "title": "Intern"}
STAR = '<span class="required">*</span>'
UP = '<div class="resume-upload-wrapper">%s<input type="file" style="display:none"><button type="button">%s</button></div>'


def form(body, up=UP % ("", "Upload Resume")):
    return f"""<header><input placeholder="Search by Keyword"></header><div class="phenom-form-container"><div><div>{up}</div><form class="rjsf"><fieldset>
      <legend id="__title">Application Form</legend>{body}</fieldset><button type="submit">Next</button></form></div></div>"""


def tick(i, words, attr="", star=""):
    return f'<div class="form-group field field-boolean"><div class="checkbox"><label><input type="checkbox" id="{i}" {attr}>{star}<span>{words}</span></label></div></div>'


def read(page, body, up=UP % ("", "Upload Resume")):
    page.set_content(form(body, up))
    a, n = Phenom(), 0
    while a.tidy(page):
        n += 1
        assert n < 5
    assert not page.evaluate("window.__jaTidyError || ''")
    return [f for f in forms.snapshot(page, a.root).fields]


def choices(i, label, kind, *says, must=True, name=""):
    return f'<div class="form-group field field-array"><label class="control-label" for="{i}">{label}{STAR if must else ""}</label><div id="{i}">' + "".join(
        f'<div><label><span><input type="{kind}" id="{i}_{n}" {name and f"name={name}"}><span>{x}</span></span></label></div>' for n, x in enumerate(says)) + "</div></div>"


def test_questions_with_several_answers_keep_their_own_names(site):  # noqa: F811
    """Each went by the name of the step, and two lists of boxes without names were one question."""
    fields = read(site(""), choices("a", "Shifts", "checkbox", "Day", "Night") + choices("b", "Skills", "checkbox", "SQL", "Excel", must=False) + choices("c", "Are you 18?", "radio", "Yes", "No", name="c")
                  + choices("d", "Do you smoke?", "radio", "Yes", "No", name="d", must=False) + tick("t", "I accept the terms", "required"))
    assert [(f["label"], bool(f["required"]), f.get("options")) for f in fields if f["kind"] != "file"] == [
        ("Shifts", True, ["Day", "Night"]), ("Skills", False, ["SQL", "Excel"]), ("Are you 18?", True, ["Yes", "No"]), ("Do you smoke?", False, ["Yes", "No"]), ("Application Form — I accept the terms", True, [])]


def test_terms_beside_the_box_are_read(site):  # noqa: F811
    beside = '<div class="form-group field field-boolean"><div class="checkbox"><label><input type="checkbox" id="%s"></label>%s<span>%s</span></div>%s</div>'
    fields = read(site(""), beside % ("a", STAR, "I waive my right to a jury trial", '<ul class="error-detail"><li>This is required</li></ul>') + beside % ("b", "", "Send me marketing messages. *Rates may apply", ""))
    assert [(f["label"], bool(f["required"])) for f in fields if f["kind"] != "file"] == [("I waive my right to a jury trial", True), ("Send me marketing messages. Rates may apply", False)]


@pytest.mark.parametrize("up, want", [
    (UP % ("", "Upload Resume") + UP % ("", "Upload Cover Letter"), ["Resume", "Cover Letter"]), (UP % ("", "Upload Resume") + "<section><h4>Transcript</h4>" + UP % ("", "Upload") + "</section>", ["Resume", "Transcript"]),
    ("<p>Upload your resume and cover letter in one file</p>" + UP % ("", "Upload"), ["Resume"]), (UP % ("", "Upload"), ["Resume"])])
def test_only_the_resumes_box_is_called_resume(site, up, want):  # noqa: F811
    assert [f["label"] for f in read(site(""), tick("t", "x"), up) if f["kind"] == "file"] == want


# ---- the source
LISTS = """<script>(() => { const S = %s, first = document.getElementById('sourceType'); first.onchange = () => { const pick = first.options[first.selectedIndex].text; setTimeout(() => {
  if (first.options[first.selectedIndex].text !== pick) return; let m = document.getElementById('applicantSource');
  if (!m) { const d = document.createElement('div'); d.className = 'field'; d.innerHTML = '<label for=applicantSource>Source*</label><select id=applicantSource required></select>'; first.closest('.field').after(d); m = d.querySelector('select'); }
  m.innerHTML = '<option value="">Please Select</option>' + S[pick].map((x, i) => `<option value="${i + 1}">${x}</option>`).join(''); }, %d); }; })()</script>"""
ALL = ["Acme Careers Website", "Employee Referral", "Social Media", "Job Board", "Other"]


@pytest.fixture
def heard(monkeypatch):
    monkeypatch.setattr(config, "heard_options", lambda company="": ["Social Media", "Other", "Job Board", "Company Website"])
    monkeypatch.setattr(config, "heard_last", lambda: ["LinkedIn"])


@pytest.mark.parametrize("second, late, there, want", [
    ({"Social Media": ["Facebook", "LinkedIn"], "Other": ["Radio", "Other"]}, 50, None, ["Other", "Other"]),  # LinkedIn only when nothing else is true
    ({"Social Media": ["Facebook", "LinkedIn"], "Other": ["Radio"], "Job Board": ["Indeed"], "Acme Careers Website": ["Banner"]}, 50, None, ["Social Media", "LinkedIn"]),
    ({"Social Media": ["Facebook", "LinkedIn"], "Other": ["Radio"], "Job Board": ["Indeed"], "Acme Careers Website": ["Acme Careers Website"]}, 50, None, ["Acme Careers Website", "Acme Careers Website"]),
    ({"Social Media": ["Facebook"], "Other": ["Other"]}, 1500, None, ["Other", "Other"]),  # the second list comes late
    ({"Social Media": ["Facebook"], "Other": ["Other"]}, 1500, [], ["Other", "Other"]),  # and shows the pick before until then
    ({"Social Media": ["Facebook"], "Other": ["Radio", "Other"]}, 1500, ["Facebook", "Other"], ["Other", "Other"]),
    ({"Social Media": ["Facebook"], "Other": ["Radio"], "Job Board": ["Indeed"], "Acme Careers Website": ["Banner"]}, 50, None, ["", ""])])
def test_the_first_true_pair(site, heard, second, late, there, want):  # noqa: F811
    page, a = site(""), Phenom()
    old = "" if there is None else '<div class="field"><label for="applicantSource">Source</label><select id="applicantSource"><option value="">Please Select</option>' + "".join(f"<option>{o}</option>" for o in there) + "</select></div>"
    page.set_content(form('<div class="field"><label for="sourceType">How Did You Hear About Us?</label><select id="sourceType" required><option value="">Please Select</option>' + "".join(f"<option>{o}</option>" for o in ALL) + f"</select></div>{old}") + LISTS % (json.dumps(second), late))
    a._where_from(page, job(row=ROW))
    page.wait_for_timeout(late + 200)
    assert page.evaluate("[...document.querySelectorAll('#sourceType, #applicantSource')].map((s) => s.value && s.options[s.selectedIndex].text)") == want
    assert sum(a.filled(f) for f in forms.snapshot(page, a.root).fields) == (2 if any(want) else 0)
    assert not a._where_from(page, job(row=ROW))  # once


# ---- the page after Submit
@pytest.mark.parametrize("query, sent, ends", [
    ("jobSeqNo=1&status=success", True, None), ("jobSeqNo=1", True, None), ("status=SUCCESS", True, None), ("status=alreadyApplied", False, Skip), ("status=failure", False, Unconfirmed), ("status=error&jobSeqNo=1", False, Unconfirmed),
    ("status=successWithErrors", False, Unconfirmed), ("jobSeqNo=1&applyStatus=failed", False, Unconfirmed), ("error=timeout", False, Unconfirmed)])
def test_only_success_is_success(site, query, sent, ends):  # noqa: F811
    """The page thanks in the same words, whatever its address says."""
    page, a = site(""), Phenom()
    page.goto(f"https://careers.example.test/us/en/applythankyou?{query}")
    page.set_content("<header><input placeholder='Search by Keyword'></header><h1>Thank you for applying</h1>")
    snap = forms.snapshot(page, a.root)
    assert a.is_success(snap) is sent
    for hook in (lambda: a.another_page(page), lambda: a.handle_auth(page, snap, job(row=ROW))):
        if ends:
            with pytest.raises(ends):
                hook()
        else:
            hook()
    if sent:
        assert runner._thanks(a, snap)


def test_a_form_that_is_still_being_drawn_is_waited_for(site):  # noqa: F811
    page, a = site(""), Phenom()
    page.set_content("<header><input placeholder='Search by Keyword'></header><div id=x></div><script>setTimeout(() => { x.innerHTML = " + json.dumps(form(tick("t", "x"))) + " }, 1500)</script>")
    assert a.prepare(page, job(row=ROW)) and page.locator(a.root).count() == 1


@pytest.mark.parametrize("shown, want", [("+1 (314) 555-0142", "3145550142"), ("(314) 555-0142", "3145550142"), ("+44 20 7946 0958", "+44 20 7946 0958")])
def test_the_phone_without_the_countrys_code(site, shown, want):  # noqa: F811
    page, a = site(""), Phenom()
    page.set_content(form('<div class="field"><label for="p">Primary Phone</label><input id="p"><ul class="error-detail"><li>should match pattern "^[0-9]*$"</li></ul></div>'
                          '<div class="field"><label for="f">Fax</label><input id="f" value="(314) 555-0199"></div>'))
    page.fill("#p", shown)
    a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert (page.input_value("#p"), page.input_value("#f")) == (want, "(314) 555-0199")


# ---- ApplicantStack
F = """<form>%s<label>Address <input name=a value="12 Fictional Rd"></label><select><option>Asian</option><option selected>I decline</option></select><p>Applicant: Alex Rivera, alex@example.test</p><input type=submit value="Submit"></form>"""
SAID, LIST = "Please correct the following submission errors", '<ul><li>Please enter an answer for question "Reference 1"</li></ul>'


@pytest.mark.parametrize("body", [
    F % f"{SAID}: {LIST}", f"<div>{SAID}:{LIST}{F % ''}</div>", f"{SAID} (highlighted in red on the form below):{LIST}{F % ''}", f"<table><tr><td><b>{SAID}:</b></td></tr><tr><td>{LIST}</td></tr><tr><td>{F % ''}</td></tr></table>",
    f"<div><b>Please correct the following errors:</b>{LIST}</div>{F % ''}"])
def test_the_reason_is_the_list_and_nothing_of_the_form(site, body):  # noqa: F811
    """The whole form with the applicant's name went into the reason."""
    a = ApplicantStack()
    a._page = site(body)
    assert a.turned_away() == 'Please enter an answer for question "Reference 1"'


def test_words_that_stood_there_before_the_click_say_nothing(site):  # noqa: F811
    a = ApplicantStack()
    assert a.turned_away() == ""
    a._page = site(f"<div>{SAID}:{LIST}</div>{F % ''}")
    a.check_before_submit(a._page, job(row=ROW, seen=[1]))
    assert a.turned_away() == ""


@pytest.mark.parametrize("url, want", [("https://c.example.test/job/A1?x=1&ats=phenom", True), ("https://c.example.test/job/A1?ats=phenom&x=1", True), ("https://c.example.test/job/A1?ats=phenom-old", False), ("https://c.example.test/job/A1#?ats=phenom", False)])
def test_only_the_mark_itself(url, want):
    assert (detect_ats(url) == "phenom") is want
