"""Phenom's own form on the employer's address (?ats=phenom), and ApplicantStack's red list after Submit. Local pages and a fictional applicant only."""
from types import SimpleNamespace

import pytest
from test_site_forms import browser, job, site  # noqa: F401

from jobagent import config
from jobagent.apply import forms
from jobagent.apply.adapters import Stalled, adapter_for
from jobagent.apply.ats_applicantstack import ApplicantStack
from jobagent.apply.ats_phenom import Phenom
from jobagent.rules import detect_ats

URL = "https://careers.example.test/us/en/job/EXAUS80863EXTERNALENUS?ats=phenom"
ROW = {"url": URL, "company": "Example Glass", "title": "Intern"}
FORM = """<div class="phenom-form-container"><div class="options-block"><p>Upload your resume, DOC, DOCX, PDF (1MB max)</p>
<div class="drives"><li><span></span><script type="text/plain">api_key: undefined extensions:AwliWidget@https://www.linkedin.com/x</script></li></div>
<div class="resume-upload-wrapper"><input type="file" style="display:none"><button type="button">Upload Resume</button></div></div>
<form class="rjsf"><fieldset aria-labelledby="__title"><legend id="__title">Application Form</legend>
<div class="field field-string"><label for="sourceType">How Did You Hear About Us?<span aria-hidden="true">*</span></label>
<select id="sourceType" required onchange="const m = document.getElementById('applicantSource'); if (m) m.innerHTML = '<option value=&quot;&quot;>Please Select</option>'
  + ((window.second || {})[this.options[this.selectedIndex].text] || []).map((x) => '<option value=' + x.length + '>' + x + '</option>').join('')">
<option value="">Please Select</option>FIRST</select></div>SECOND
<div class="field field-string"><label for="cell">Mobile Phone<span>*</span></label><input id="cell" type="text" required value="">
<div class="errors">COMPLAINT</div></div>
<div class="field field-boolean"><div class="checkbox"><label><input type="checkbox" id="terms" required><span>I agree to the terms</span></label></div></div>
<div class="field field-boolean"><div class="checkbox"><label><input type="checkbox" id="news"><span>Send me marketing messages</span></label></div></div>
</fieldset><button type="button">Next</button></form></div>"""
MORE = '<div class="field field-string"><label for="applicantSource">Source</label><select id="applicantSource"><option value="">Please Select</option></select></div>'


def form(first=("Social Media", "Other"), more=False, complaint=""):
    return FORM.replace("FIRST", "".join(f"<option>{o}</option>" for o in first)).replace("SECOND", MORE if more else "").replace("COMPLAINT", complaint)


@pytest.fixture
def heard(monkeypatch):
    monkeypatch.setattr(config, "heard_options", lambda company="": ["Online Job Board", "Company Website"])
    monkeypatch.setattr(config, "heard_last", lambda: ["Other", "Internet"])


def test_who_gets_it():
    assert detect_ats(URL) == "phenom" and isinstance(adapter_for("phenom", URL), Phenom)
    assert detect_ats("https://careers.example.test/us/en/job/EXAUS80863EXTERNALENUS") != "phenom"


def test_the_link_of_this_job_and_no_other(site):  # noqa: F811
    page = site('<a href="/us/en/apply?jobSeqNo=OTHERUS1EXTERNALENUS&x=1">Apply</a><a href="/us/en/apply?jobSeqNo=EXAUS80863EXTERNALENUS&x=1">Apply Now</a>')
    assert Phenom().form_url(page, ROW).endswith("/us/en/apply?jobSeqNo=EXAUS80863EXTERNALENUS&x=1")
    page.set_content('<a href="/us/en/apply?jobSeqNo=OTHERUS1EXTERNALENUS">Apply</a>')
    with pytest.raises(Stalled):
        Phenom().form_url(page, ROW)


def test_the_names_of_the_boxes(site):  # noqa: F811
    """The resume's box was called after LinkedIn's script, and both check boxes after the whole step."""
    page, a = site(form(more=True)), Phenom()
    a.tidy(page)
    assert not page.evaluate("window.__jaTidyError || ''")
    snap = forms.snapshot(page, a.root)
    assert a.has_form(snap) and a.next_button(snap)
    assert [f["label"] for f in snap.fields if f["kind"] == "file"] == ["Resume"]
    ticks = {f["label"]: f["required"] for f in snap.fields if f["kind"] == "checkbox_single"}
    assert ticks == {"Application Form — I agree to the terms": True, "Application Form — Send me marketing messages": False}
    assert "How Did You Hear About Us? — Source" in [f["label"] for f in snap.fields]


@pytest.mark.parametrize("first, second, want", [
    (("Social Media", "Other"), {"Social Media": ["Facebook"], "Other": ["Radio", "Other"]}, ("Other", "Other")),
    (("Company Website", "Other"), {"Company Website": ["Banner"], "Other": ["Internet"]}, ("Other", "Internet")),  # the first pair of which both halves are true
    (("Company Website", "Other"), {"Company Website": ["Company Website"]}, ("Company Website", "Company Website")),
    (("Social Media", "Other"), {"Social Media": ["Facebook"], "Other": ["Radio"]}, None),
    (("Social Media", "Career Fair"), {"Social Media": ["Facebook"]}, None),
    (("Social Media", "Online Job Board"), None, ("Online Job Board",))])
def test_only_true_sources_are_picked(site, heard, first, second, want):  # noqa: F811
    page, a = site(form(first, more=second is not None)), Phenom()
    page.evaluate("(s) => { window.second = s; }", second or {})
    a._where_from(page, job(row=ROW))
    now = page.evaluate("[...document.querySelectorAll('#sourceType, #applicantSource')].map((s) => s.value && s.options[s.selectedIndex].text)")
    assert now == list(want or ["", ""])


def test_a_source_that_stands_there_is_left(site, heard):  # noqa: F811
    page = site(form())
    page.select_option("#sourceType", label="Social Media")
    assert not Phenom()._where_from(page, job(row=ROW))
    assert page.evaluate("document.getElementById('sourceType').value") == "Social Media"


@pytest.mark.parametrize("complaint, want", [("should match pattern ^\\d{10}$", "3145550142"), ("", "(314) 555-0142")])
def test_the_phone_as_digits_only_where_the_site_wants_them(site, complaint, want):  # noqa: F811
    page, a = site(form(complaint=complaint)), Phenom()
    page.fill("#cell", "(314) 555-0142")
    a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert page.input_value("#cell") == want


@pytest.mark.parametrize("takes, want, wrong", [(r"^\d{10}$", "3145550142", 0), (r"^\+1\d{10}$", "+13145550142", 0), ("^never$", "+1 3145550142", 1), ("", "(314) 555-0142", 0)])
def test_a_phone_the_site_calls_invalid_is_written_until_it_is_taken(site, takes, want, wrong):  # noqa: F811
    """Viega: Submit did nothing while "Please enter a valid phone number" stood under the number, and the job was unconfirmed."""
    page, a = site(form()), Phenom()
    page.fill("#cell", "(314) 555-0142")
    page.evaluate("""(takes) => { const c = document.getElementById('cell'), s = document.createElement('div'); c.closest('.field').append(s);
      const look = () => { s.textContent = takes && !new RegExp(takes).test(c.value) ? 'Please enter a valid phone number' : ''; };
      c.addEventListener('blur', () => setTimeout(look, 300)); look(); }""", takes)
    said = a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert page.input_value("#cell") == want and len([x for x in said if "电话" in x]) == wrong


@pytest.mark.parametrize("url, sent, before", [
    ("https://careers.example.test/us/en/applythankyou?jobSeqNo=1&status=success", True, False),
    ("https://careers.example.test/us/en/applythankyou?jobSeqNo=1", True, False),
    ("https://careers.example.test/us/en/applythankyou?status=alreadyApplied&jobSeqNo=1", False, True),
    ("https://careers.example.test/us/en/applythankyou?status=failure", False, False),
    ("https://careers.example.test/us/en/apply?jobSeqNo=1&step=2", False, False)])
def test_the_page_after_submit(site, url, sent, before):  # noqa: F811
    """An application that was there before ends on the same page with the same green tick."""
    page, a = site("<h1>Example Glass</h1>"), Phenom()
    snap = SimpleNamespace(**{**forms.snapshot(page, None).__dict__, "url": url})
    assert a.is_success(snap) is sent and (a.already_applied(snap) is not None) is before


BACK = """<div style="color:red"><b>Please correct the following submission errors (highlighted in red on the form below):</b><ul>
<li>Please enter an answer for question "Reference 1"</li><li>Please enter an answer for question "Supervisor's phone"</li></ul></div>
<form><input name="t1"><input type="submit" value="Submit"></form>"""


@pytest.mark.parametrize("body, words", [
    (BACK, ["Reference 1", "Supervisor's phone"]),
    ("<form>" + BACK.split("<form>")[0] + '<input name="t1"></form>', ["Reference 1"]),
    ("<form><p>Please correct the following submission errors: your phone</p><input name=t1></form>", ["your phone"]),
    (BACK.replace('style="color:red"', "hidden"), []),
    ("<h1>Thank you for applying</h1>", [])])
def test_applicantstack_says_what_is_missing(site, body, words):  # noqa: F811
    a = ApplicantStack()
    a._page = site(body)
    said = a.turned_away()
    assert bool(said) is bool(words) and all(w in said for w in words) and "Please correct" not in said


def test_another_layout_is_left_alone(site):  # noqa: F811
    """A state's job portal has a short form of its own without the box around it."""
    with pytest.raises(Stalled):
        Phenom().prepare(site("<form><label>First name<input></label></form>"), job(row=ROW))
