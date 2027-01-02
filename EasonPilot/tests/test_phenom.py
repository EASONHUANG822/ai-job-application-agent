"""Phenom's own form on the employer's address (?ats=phenom), and ApplicantStack's red list after Submit. Local pages and a fictional applicant only."""
import re
import time
from types import SimpleNamespace

import pytest
from test_site_forms import browser, job, site  # noqa: F401

from jobagent import config
from jobagent.apply import forms
from jobagent.apply.adapters import Failed, Stalled, adapter_for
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


SHORT = {**ROW, "url": "https://jobs.example.test/global/en/job/36382?ats=phenom"}
DATA = """<script>var phApp = { ddo: { jobDetail: { data: { job: { jobSeqNo: "EXABOUGLOBAL36382EXTERNALENGLOBAL", jobId: "36382", reqId: "36382" } } } } };</script>"""
SIMILAR = '<a href="/global/en/apply?jobSeqNo=EXABOUGLOBAL36383EXTERNALENGLOBAL">Apply Now</a>'
OWN = '<a href="/global/en/apply?jobSeqNo=EXABOUGLOBAL36382EXTERNALENGLOBAL&ats=phenom">Apply now</a>'


@pytest.mark.parametrize("body, found", [
    (DATA + SIMILAR + OWN, True),
    (DATA + SIMILAR, False),
    (DATA.replace("36382", "36383") + SIMILAR + OWN, False),  # the page is another job's
    (DATA.replace("36382", "136382") + OWN.replace("36382", "136382"), False),
    (SIMILAR + OWN, False),  # the page doesn't say which one is its own
    ("<script>var phApp = {}</script>" + OWN, False)])
def test_the_link_goes_by_the_long_number(site, body, found):  # noqa: F811
    """Bouygues: /job/36382 in the address, jobSeqNo=…36382EXTERNALENGLOBAL in the link."""
    page = site(body)
    if found:
        assert Phenom().form_url(page, SHORT) == "https://jobs.example.test/global/en/apply?jobSeqNo=EXABOUGLOBAL36382EXTERNALENGLOBAL&ats=phenom"
    else:
        with pytest.raises(Stalled):
            Phenom().form_url(page, SHORT)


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


PART = '<div class="form-group field field-string step-title"><div><div class="markdown">%s</div></div></div>'
BOXES = """<div class="phenom-form-container"><form class="rjsf"><fieldset aria-labelledby="__title"><legend id="__title" aria-hidden="true">You are applying for</legend>
<div class="field field-string"><div class="markdown"><p>Fields marked with an asterisk (*) are mandatory</p></div></div>""" + PART % "<h2>Consent Management</h2>" + """
<div class="field field-string"><label class="control-label" for="share">How may we use your data?<span class="required">*</span></label><div class="field-radio-group" id="share" role="radiogroup">
<div class="radio"><label><input type="radio" name="share" value="2">Only for this vacancy</label></div><div class="radio"><label><input type="radio" name="share" value="1">For all our companies</label></div></div></div>
""" + PART % "<h2>Privacy</h2>" + """<div class="field field-boolean"><div class="checkbox"><label><input type="checkbox" id="ok" required><span class="required">*</span><span>I acknowledge the statement above and agree</span></label></div></div>
<div class="field field-string"><div class="checkbox"><label><input type="checkbox" id="news" aria-required="false"><span>I agree to receive marketing messages</span></label></div></div>
</fieldset><button type="submit">Submit</button></form></div>"""


def test_the_box_of_the_notice_and_the_one_for_marketing_are_two(site):  # noqa: F811
    """Bouygues: together they were one required question, and each was named after the note about the asterisk."""
    page, a = site(BOXES), Phenom()
    assert a.tidy(page) and not a.tidy(page)  # the second look changes nothing, or the step would never be finished
    assert not page.evaluate("window.__jaTidyError || ''")
    snap = forms.snapshot(page, a.root)
    assert [(f["label"], f["required"]) for f in snap.fields] == [
        ("How may we use your data?", True), ("Privacy — I acknowledge the statement above and agree", True), ("Privacy — I agree to receive marketing messages", False)]
    assert a.submit_button(snap) and not a.next_button(snap)  # one page: what the last check reads is this one


LONG = """<div class="phenom-form-container"><div class="resume-section"><div class="resume-upload-wrapper"><input type="file"><button type="button">Upload Resume</button></div>
<p>Upload either DOC, DOCX, PDF, RTF or TXT file types (4MB max)</p>INSIDE</div>FILE<form class="rjsf">
<div class="field field-string"><label class="control-label" for="why">Why do you  want to work here?<span>*</span></label><textarea id="why" required></textarea>SAID</div>
<div class="field field-string"><label class="control-label" for="where">Which location do you prefer?</label><input type="text" id="where"></div>
<button type="submit">Submit</button></form></div>"""
ASKS = DATA.replace('reqId: "36382"', """reqId: "36382", jobsPreScreeningQuestions: { results: [{ questionName: "Why do you want to  work here? ", maxLength: "500" },
  { questionName: "Which location do you prefer?", maxLength: "200" }, { questionName: "Do you have a license?", maxLength: null }] }""")


def test_the_length_an_answer_may_have_comes_from_the_posting(site):  # noqa: F811
    """Bouygues: the form takes 500 characters, says nothing before that, and then "Max length allowed is 200 characters."."""
    page, a = site(ASKS + OWN), Phenom()
    a.form_url(page, SHORT)
    page.set_content(LONG.replace("INSIDE", "").replace("FILE", "").replace("SAID", ""))
    assert a.tidy(page) and not a.tidy(page)
    assert {f["label"]: f.get("maxlength") for f in forms.snapshot(page, a.root).fields if f["kind"] != "file"} == {"Why do you want to work here?": 500, "Which location do you prefer?": 200}


TOO_LONG = '<div class="error-detail">Max length allowed is 200 characters.</div>'


@pytest.mark.parametrize("file, said, wrong", [
    ("", "", []),
    ("", TOO_LONG, ["写得太长"]),
    ("", TOO_LONG.replace("<div", "<div hidden"), []),
    ("", "<p>Maximum length of your answer: as long as you like</p>", []),
    ("<div><span>Unable to upload resume</span></div>", "", ["简历没有传上去"]),
    ("<p>Unable to upload the resume. Please choose another one.</p>", "", ["简历没有传上去"]),
    ("<div>Failed to upload resume</div>", TOO_LONG, ["写得太长", "简历没有传上去"]),
    ("<a>Resume_Alex_Rivera.pdf</a>", "", []),
    ("<a>Resume_Alex_Rivera.pdf</a><div>Unable to upload resume</div>", "", [])])  # the second try went through
@pytest.mark.parametrize("inside", [True, False])
def test_what_the_site_refused_is_seen_before_submit(site, tmp_path, file, said, wrong, inside):  # noqa: F811
    """"Unable to upload the resume. Please choose another one." stood on the page, the box itself still held the file, and nobody looked: the
    application to the University of Maryland Medical System went out without one."""
    page, a = site(LONG.replace("INSIDE", file if inside else "").replace("FILE", "" if inside else file).replace("SAID", said)), Phenom()
    (resume := tmp_path / "Resume_Alex_Rivera.pdf").write_bytes(b"%PDF-1.4")
    page.set_input_files("input[type=file]", str(resume))
    got = a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert len(got) == len(wrong) and all(w in g for w, g in zip(wrong, got))
    held = page.evaluate("document.querySelector('input[type=file]').files.length")
    assert held == (0 if "简历没有传上去" in wrong else 1)  # an empty box is filled again in the next round


DOWN = """<script>var phApp = { ddo: { response: { status: 404, error: "Error in WS call" } } };</script><nav><a href="/">Home</a></nav>"""


def test_a_form_the_server_did_not_get_is_asked_for_once_more(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr("jobagent.apply.ats_phenom.settle", lambda page, ms=0: None)
    page, a = site(DOWN), Phenom()
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: None)
    assert a.recover(page, forms.snapshot(page, a.root)) is True
    with pytest.raises(Failed, match="^网站在维护"):
        a.recover(page, forms.snapshot(page, a.root))


@pytest.mark.parametrize("body", [form(), "<h1>Access denied</h1>", "<script>var phApp = { ddo: { response: { STATUS: 'success', response: { status: 'x' } } } };</script>"])
def test_any_other_page_is_not_opened_again(site, body):  # noqa: F811
    page, a = site(body), Phenom()
    page.evaluate("window.still = 1")
    assert a.recover(page, forms.snapshot(page, a.root)) is False and page.evaluate("window.still") == 1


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
    ("https://careers.example.test/us/en/applythankyou?status=offline-success&jobSeqNo=1&jobApplicationId=undefined", True, False),  # Acadia, AFL
    ("https://careers.example.test/us/en/applythankyou?status=offline-apply&jobSeqNo=1", False, False),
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


# Brooks: three jobs and two schools whose boxes have the same names, and React's calendars. The one of years takes no typing.
CALENDAR = """<div class="react-datepicker-wrapper"><div class="react-datepicker__input-container"><input type="text" id="%s" value="%s"
 aria-labelledby="%s-live" onfocus="openIt(this)" onclick="openIt(this)" oninput="YEARS"></div></div>"""
ENTRIES = """<div class="phenom-form-container"><div class="resume-upload-wrapper"><input type="file"></div><form class="rjsf"><fieldset id="experienceData"><legend>Experience</legend>
%s</fieldset><fieldset id="educationData"><legend>Education</legend>%s</fieldset><button type="button">Next</button></form></div>
<script>
function openIt(e) { const w = e.closest('.react-datepicker-wrapper'); if (w.nextElementSibling) return; let from = 2017;
  const p = document.createElement('div'); p.className = 'react-datepicker-popper'; p.style = 'position:absolute;z-index:9;background:#fff;width:300px;height:300px'; w.after(p);
  const draw = () => { p.innerHTML = '<div class="react-datepicker"><button type="button" class="react-datepicker__navigation react-datepicker__navigation--previous">&lt;</button>'
      + (/Year|education/.test(e.id) ? [...Array(12).keys()].map((i) => '<div class="react-datepicker__year-text' + (from + i > 2027 ? ' react-datepicker__year-text--disabled' : '') + '">' + (from + i) + '</div>').join('')
        : '<select><option>2026</option></select>') + '</div>';
    p.querySelector('button').onclick = () => { from -= 12; draw(); };
    p.querySelectorAll('.react-datepicker__year-text').forEach((y) => { y.onclick = () => { if (!/disabled/.test(y.className)) { e.value = e.dataset.held = y.textContent; p.remove(); } }; }); };
  draw(); }
document.addEventListener('mousedown', (ev) => { if (ev.target === document.body) document.querySelectorAll('.react-datepicker-popper').forEach((p) => p.remove()); });
</script>"""


def entries(start=""):
    def box(kind, n, key, label, value="", years=False):
        name = f"{kind}Data[{n}].{key}"
        plain = f'<input type="text" id="{name}" value="{value}" required>'
        dated = CALENDAR.replace("YEARS", "this.value = this.dataset.held || ''" if years else "") % (name, value, name)
        return f'<div class="field"><label for="{name}">{label}<span>*</span></label>{dated if "fromTo" in key else plain}</div>'
    jobs = "".join(f'<fieldset id="experienceData[{n}]">' + box("experience", n, "companyName", "Most recent employer", c) + box("experience", n, "title", "Job Title", "Intern") + box("experience", n, "fromTo.startDate", "From", a)
                   + box("experience", n, "fromTo.endDate", "To", b) + f'<div class="daterangepicker-checkbox"><input type="checkbox" id="experienceData[{n}].fromTo.currentlyWorkHere"'
                   ' aria-label="Current Employer?"><span>Current Employer?</span></div></fieldset>' for n, (c, a, b) in enumerate([("Acme", "04/2026", "07/2026"), ("Beta", "06/2024", "09/2024")]))
    schools = "".join(box("education", n, "schoolName", "School or University", s) + box("education", n, "fromTo.startDate", "Start Year", start, True)
                      + box("education", n, "fromTo.endDate", "End Year", "2027") for n, s in enumerate(["Example University", "Other University"]))
    return ENTRIES % (jobs, schools)


def test_every_job_and_school_has_its_own_boxes(site):  # noqa: F811
    page, a = site(entries()), Phenom()
    page.focus('[id="experienceData[1].fromTo.endDate"]')  # an open calendar brings a list of years with it, which is no question
    a.tidy(page)
    assert not page.evaluate("window.__jaTidyError || ''")
    names = [f["label"] for f in forms.snapshot(page, a.root).fields if f["kind"] != "file"]
    assert names == [f"Work Experience {n} — {x}" for n in (1, 2) for x in ("Company", "Job Title", "From", "To", "Current Employer?")] + \
        [f"Education {n} — {x}" for n in (1, 2) for x in ("School or University", "Start Year", "End Year")]


@pytest.mark.parametrize("held, want, now, wrong", [("", "2026", "2026", ""), ("", "2003", "2003", ""), ("2020", "2022", "2022", ""), ("2020", "2028", "2020", "2028"), ("", "2028", "", "空")])
def test_a_calendar_of_years_is_clicked(site, held, want, now, wrong):  # noqa: F811
    page, a = site(entries(held)), Phenom()
    page.evaluate("(v) => document.querySelectorAll('input').forEach((e) => { if (/educationData.*start/.test(e.id)) e.dataset.held = v; })", held)
    a.tidy(page)
    fields = {f["label"]: f for f in forms.snapshot(page, a.root).fields}
    page.focus('[id="educationData[0].schoolName"]')
    page.focus('[id="experienceData[1].fromTo.endDate"]')  # left open, it lies over the next boxes
    for n in (1, 2):
        said = forms.fill_field(page, fields[f"Education {n} — Start Year"], want, lambda v: None)
        assert (wrong in said) if wrong else said is None
        assert page.input_value(f'[id="educationData[{n - 1}].fromTo.startDate"]') == now
    a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert not page.locator(".react-datepicker-popper").count()


def test_the_end_of_a_job_is_no_pay_range():
    """"To" with "07/2026" in it was taken for the second half of "Salary Range [ ] to [ ]", and the ends of three internships were to be emptied."""
    from jobagent.apply.answers import _deterministic
    of = lambda value: _deterministic({"id": "f1", "label": "To", "kind": "text", "value": value, "required": False}, config.profile(), None)  # noqa: E731
    assert of("07/2026") is None and of("Jul 2026") is None and of("2026") is None
    assert of("Negotiable") is None or of("Negotiable").basis == "clear"
    assert of("60000").basis == "clear"


def complains(page, box, takes, says):
    """The site's own check of one box, a moment after the cursor left it."""
    page.evaluate("""([box, takes, says]) => { const c = document.querySelector(box), s = document.createElement('div'); s.className = 'error-detail'; c.closest('.field').append(s);
      const look = () => { s.textContent = new RegExp(takes).test(c.value) ? '' : says; }; c.addEventListener('blur', () => setTimeout(look, 300)); look(); }""", [box, takes, says])


PHONES = """<div class="phenom-form-container"><form class="rjsf">
<div class="field field-string"><label class="control-label" for="one">Primary Phone<span class="required">*</span></label><input id="one" type="text" required value="(314) 555-0142"></div>
<div class="field field-string"><label class="control-label" for="two">Secondary Phone</label><input id="two" type="text" value="SECOND"></div><button type="button">Next</button></form></div>"""


@pytest.mark.parametrize("says", ["Max length allowed is 10 digits.", "Phone number should not exceed maximum length"])  # AFL, Merz
@pytest.mark.parametrize("takes, want, wrong", [(r"^\d{10}$", "3145550142", False), (r"^\d{7}$", "3145550142", True)])
def test_a_phone_that_is_too_long_is_written_as_digits(site, says, takes, want, wrong):  # noqa: F811
    page, a = site(PHONES.replace("SECOND", "")), Phenom()
    complains(page, "#one", takes, says)
    said = a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert page.input_value("#one") == want and bool(said) is wrong and all("Primary Phone" in x for x in said)


@pytest.mark.parametrize("second, left", [("(314) 555-0142", ""), ("314 555 0199", "314 555 0199"), ("", "")])
def test_the_same_number_is_no_second_phone(site, second, left):  # noqa: F811
    """AFL: the optional box got the first number once more. One he has to fill in is filled in."""
    page, a = site(PHONES.replace("SECOND", second)), Phenom()
    snap = forms.snapshot(page, a.root)
    assert [a.filled(f) for f in snap.fields] == [False, True] and not a.filled({**snap.fields[1], "required": True})
    assert not a.check(page, snap, job(row=ROW))
    assert page.input_value("#one") == "(314) 555-0142" and page.input_value("#two") == left


NAMES = """<div class="phenom-form-container"><form class="rjsf">
<div class="field field-string"><label class="control-label" for="last">Legal Last Name<span class="required">*</span></label><input id="last" type="text" required value="O'Neil-Rivera"></div>
<div class="field field-string"><label class="control-label" for="city">City<span class="required">*</span></label><input id="city" type="text" required value="TOWN"></div>
<button type="button">Continue</button></form></div>"""
ONLY = "Only alphabets and space are allowed."


@pytest.mark.parametrize("town, want", [("St. Paul", "St Paul"), ("Winston-Salem", "Winston Salem"), ("O'Fallon", "OFallon")])
def test_the_town_without_its_dot_only_where_the_site_says_so(site, town, want):  # noqa: F811
    """Acadia: a town like "St. Paul" kept the whole step back."""
    page, a = site(NAMES.replace("TOWN", town)), Phenom()
    assert not a.check(page, forms.snapshot(page, a.root), job(row=ROW)) and page.input_value("#city") == town
    complains(page, "#city", "^[A-Za-z ]*$", ONLY)
    assert not a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert page.input_value("#city") == want and page.input_value("#last") == "O'Neil-Rivera"


def test_a_name_is_never_changed_and_a_town_that_is_still_refused_stops(site):  # noqa: F811
    page, a = site(NAMES.replace("TOWN", "St. Paul 2")), Phenom()
    complains(page, "#last", "^[A-Za-z ]*$", ONLY)
    complains(page, "#city", "^[A-Za-z ]*$", ONLY)
    said = a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert [x.split("（")[0].rstrip("*") for x in said] == ["Legal Last Name", "City"] and page.input_value("#last") == "O'Neil-Rivera"


VOLUNTARY = """By checking this box, I consent to receive emails and informational text messages from Example regarding job opportunities and career-related news. I
understand participation is voluntary and I can unsubscribe at any time. By checking this box, I also accept the Terms of Service and Privacy Policy."""


@pytest.mark.parametrize("words, star, opt_in", [
    (VOLUNTARY, "", True),
    ("By Checking this box, I consent to receive transactional and marketing text messages regarding employment opportunities.", "", True),
    (VOLUNTARY, '<span class="required">*</span>', False),  # the site insists: the planner's to answer, as before
    ("I certify that what I entered is true", "", False), ("Willing to Relocate", "", False)])
def test_a_voluntary_yes_to_messages_is_not_given(site, words, star, opt_in):  # noqa: F811
    """Acadia: the planner ticked it. One that is ticked already is cleared, unless the page wouldn't go on without it."""
    page, a = site(f"""<div class="phenom-form-container"><form class="rjsf">{PART % "<h2>Personal Information</h2>"}<div class="field field-boolean"><div class="checkbox">
      <label><input type="checkbox" id="news" checked>{star}<span>{words}</span></label></div></div><button type="button">Continue</button></form></div>"""), Phenom()
    a.tidy(page)
    snap = forms.snapshot(page, a.root)
    assert a.filled(snap.fields[0]) is opt_in
    insisted = job(row=ROW)
    insisted.insists = {forms.norm(snap.fields[0]["label"])}
    a.check(page, snap, insisted)
    assert page.is_checked("#news")
    a.check(page, snap, job(row=ROW))
    assert page.is_checked("#news") is not opt_in


# The calendar's head is a list of years, with one of months beside it over the days. What is typed is
# thrown away when it closes: what was there before comes back. This one draws itself anew after each choice, as React does.
HEADED = """<script>
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
function openIt(e) { const w = e.closest('.react-datepicker-wrapper'), days = e.dataset.days; if (w.nextElementSibling) return; let y = 2027, m = 0;
  const two = (n) => String(n).padStart(2, '0'), p = document.createElement('div'); p.className = 'react-datepicker-popper'; w.after(p);
  p.style = 'position:absolute;z-index:9;background:#fff;width:300px;height:300px';
  const years = [2021, 2022, 2023, 2024, 2025, 2026, 2027].map((x) => `<option value="${x}">${x}</option>`).join(''), list = '<select class="range-select">';
  const pick = (v) => { e.value = e.dataset.held = v; p.remove(); };
  const draw = () => { const off = (d) => days && e.dataset.last && `${y}-${two(m + 1)}-${two(d)}` > e.dataset.last ? ' react-datepicker__day--disabled' : '';
    const day = (d, n, out) => `<div class="react-datepicker__day react-datepicker__day--0${two(d)}${out}${off(d)}" aria-label="Choose Monday, ${MONTHS[(n + 12) % 12]} ${d}th, ${n < 0 ? y - 1 : y}">${d}</div>`;
    p.innerHTML = `<div class="react-datepicker"><div class="react-datepicker__header react-datepicker__header--custom"><button type="button">&lt;</button>${list}${years}</select>`
      + (days ? list + MONTHS.map((x) => `<option value="${x}">${x}</option>`).join('') + '</select>' : '') + '</div>'
      + (days ? day(30, m - 1, ' react-datepicker__day--outside-month') + [...Array(30).keys()].map((d) => day(d + 1, m, '')).join('')
        : MONTHS.map((x, n) => `<div class="react-datepicker__month-text react-datepicker__month-${n}" aria-label="Choose ${x} ${y}">${x.slice(0, 3)}</div>`).join('')) + '</div>';
    const [a, b] = p.querySelectorAll('select'); a.value = y; a.onchange = () => { y = +a.value; draw(); };
    if (b) { b.value = MONTHS[m]; b.onchange = () => { m = MONTHS.indexOf(b.value); draw(); }; }
    p.querySelectorAll('[aria-label^="Choose"]').forEach((c) => { c.onclick = () => { if (/disabled/.test(c.className)) return;
      const n = MONTHS.findIndex((x) => c.getAttribute('aria-label').includes(x)); pick(days ? `${two(n + 1)}-${two(+c.textContent)}-${y}` : `${two(n + 1)}/${y}`); }; }); };
  draw(); }
document.addEventListener('mousedown', (ev) => { if (ev.target === document.body) document.querySelectorAll('.react-datepicker-popper').forEach((p) => { p.previousElementSibling.querySelector('input').value =
  p.previousElementSibling.querySelector('input').dataset.held || ''; p.remove(); }); });
</script>"""


def headed(days=""):
    def box(n, key, label, value):
        name = f"educationData[{n}].{key}"
        at = CALENDAR.replace("YEARS", "") % (name, value, name) if "fromTo" in key else f'<input type="text" id="{name}" value="{value}">'
        return f'<div class="field"><label for="{name}">{label}</label>{at.replace("<input ", f"<input data-held={chr(34)}{value}{chr(34)} data-days={chr(34)}{days}{chr(34)} ", 1)}</div>'
    names, old = ("Start Date", "End Date") if days else ("From", "To"), "01-01-2026" if days else "01/2026"
    rows = "".join(box(n, "schoolName", "School", s) + box(n, "fromTo.startDate", names[0], "") + box(n, "fromTo.endDate", names[1], old if n else "")
                   for n, s in enumerate(["UNIVERSITY OF MICHIGAN", "University of Toronto"]))
    return f'<div class="phenom-form-container"><form class="rjsf"><fieldset id="educationData"><legend>Education</legend>{rows}</fieldset><button type="button">Next</button></form></div>{HEADED}'


@pytest.mark.parametrize("days, box, want, now, wrong", [
    ("", "1 — From", "09/2022", "09/2022", ""), ("", "2 — To", "06/2026", "06/2026", ""),  # there was "01/2026", made of the resume's "2022 - 2026"
    ("", "1 — From", "09/2019", "", "空"), ("", "2 — To", "05/2028", "01/2026", "01/2026"),  # years it doesn't offer
    ("1", "1 — Start Date", "09-01-2022", "09-01-2022", ""), ("1", "2 — End Date", "06-30-2026", "06-30-2026", ""), ("1", "2 — End Date", "06/2026", "06-15-2026", ""),
    ("1", "2 — End Date", "05-31-2028", "01-01-2026", "01-01-2026")])
def test_a_calendar_with_lists_in_its_head_is_clicked(site, days, box, want, now, wrong):  # noqa: F811
    page, a = site(headed(days)), Phenom()
    a.tidy(page)
    f = next(f for f in forms.snapshot(page, a.root).fields if f["label"] == f"Education {box}")
    said = forms.fill_field(page, f, want, lambda v: None)
    assert (wrong in said) if wrong else said is None
    assert page.locator(f'[data-ja-id="{f["id"]}"]').input_value() == now


def test_a_day_that_cannot_be_picked_is_not_clicked(site):  # noqa: F811
    page, a = site(headed("1")), Phenom()
    a.tidy(page)
    page.evaluate("() => document.querySelectorAll('input').forEach((e) => { e.dataset.last = '2027-01-02'; })")  # no day after today, for the first day
    f = next(f for f in forms.snapshot(page, a.root).fields if f["label"] == "Education 1 — Start Date")
    assert "空" in forms.fill_field(page, f, "05-01-2027", lambda v: None) and not page.input_value('[id="educationData[0].fromTo.startDate"]')


@pytest.mark.parametrize("days", ["", "1"])
def test_a_month_the_resume_does_not_have_stops_the_step(site, days):  # noqa: F811
    """Acadia: a degree that ended in June stood there as "01-01-2026", and the step was left."""
    page, a = site(headed(days)), Phenom()
    a.tidy(page)
    ctx = job(row={**ROW, "resume": "SDE"})
    ends = [x for x in a.check(page, forms.snapshot(page, a.root), ctx) if "结束日期" in x]
    assert len(ends) == 1 and ends[0].startswith("Education 2 ") and "2026-06" in ends[0]
    f = next(f for f in forms.snapshot(page, a.root).fields if re.search("Education 2 — (To|End Date)", f["label"]))
    assert forms.fill_field(page, f, "06-30-2026" if days else "06/2026", lambda v: None) is None
    assert not [x for x in a.check(page, forms.snapshot(page, a.root), ctx) if "日期" in x]


PAY = """<div class="phenom-form-container"><form class="rjsf">
<div class="field field-string"><label class="control-label" for="pay">What is your minimum acceptable salary?<span class="required">*</span></label><input id="pay" type="text" required value="VALUE"></div>
<div class="field field-string"><label class="control-label" for="dates">Dates of earlier employment here<span class="required">*</span></label><input id="dates" type="text" required value="N/A"></div>
<button type="button">Continue</button></form></div>"""


@pytest.mark.parametrize("value, complaint, now", [("Negotiable", "Please enter numbers only", "25"), ("$23 per hour", "Please enter numbers only", "23"), ("Negotiable", "", "Negotiable"),
                                                   ("Flexible", "Please enter numbers only", "Flexible")])  # not his word: nothing is made up
def test_the_figure_where_the_site_takes_numbers_only(site, monkeypatch, value, complaint, now):  # noqa: F811
    """Acadia."""
    page, a = site(PAY.replace("VALUE", value)), Phenom()
    me = {**config.profile(), "defaults": {**config.profile()["defaults"], "salary_expectation": "Negotiable", "salary_if_number": {"hour": 25}}}
    for box in ("#pay", "#dates"):
        complains(page, box, r"^\d+$" if complaint else "", complaint)
    record = [{"label": "What is your minimum acceptable salary?", "kind": "text", "value": value}]
    a.check(page, forms.snapshot(page, a.root), job(row=ROW, profile=me, qa=record))
    assert page.input_value("#pay") == now == record[0]["value"] and page.input_value("#dates") == "N/A"


def test_acadias_voluntary_box_is_not_required(site):  # noqa: F811
    """Its aria-required says so and its star is hidden, so that the applicant sees none: the planner ticked it with the consents."""
    page, a = site(f"""<div class="phenom-form-container"><form class="rjsf"><div class="field field-boolean"><div class="checkbox"><label><input type="checkbox" id="news" aria-required="true"><span>{VOLUNTARY}<span class="required" style="display:none">*</span></span></label></div></div>
      <div class="field field-boolean"><div class="checkbox"><label><input type="checkbox" id="ok" aria-required="true"><span>I consent to receive text messages about my interviews</span></label></div></div>
      <div class="field field-boolean"><div class="checkbox"><label><input type="checkbox" id="star" aria-required="true"><span class="required">*</span><span>{VOLUNTARY}</span></label></div></div>
      <button type="button">Continue</button></form></div>"""), Phenom()
    a.tidy(page)
    assert not a.tidy(page) and not page.evaluate("window.__jaTidyError || ''")
    snap = forms.snapshot(page, a.root)
    assert [f["required"] for f in snap.fields] == [False, True, True] and [a.filled(f) for f in snap.fields] == [True, False, False]


def test_a_list_of_several_is_read_by_its_picks(site):  # noqa: F811
    """AFL's work style: what was picked stands beside the box, and the box is empty again."""
    token = '<div class="rbt-token rbt-token-removeable" tabindex="0">%s<button class="close rbt-close" type="button"><span aria-hidden="true">×</span><span class="sr-only">Remove</span></button></div>'
    box = """<div class="field field-array"><label class="control-label" for="%s">%s</label><div class="rbt"><div class="rbt-input-multi form-control rbt-input"><div class="rbt-input-wrapper">%s
      <input type="text" id="%s" aria-autocomplete="list" aria-haspopup="listbox" class="rbt-input-main" value="%s"></div></div></div></div>"""
    page, a = site('<div class="phenom-form-container"><form class="rjsf">' + box % ("how", "Behaviors", token % "Detail Oriented" + token % "Loyal", "how", "") + box % ("why", "Motivations", "", "why", "Gro")
                   + '<button type="button">Next</button></form></div>'), Phenom()
    a.tidy(page)
    assert [(f["kind"], f["value"]) for f in forms.snapshot(page, a.root).fields] == [("combobox", "Detail Oriented, Loyal"), ("combobox", "")]


@pytest.mark.parametrize("label, more, want", [("Education 2 — Major", ["Other/Major Not Listed"], "Other/Major Not Listed"), ("Education 2 — Major", ["Mathematics", "Other/Major Not Listed"], "Mathematics"),
                                               ("Education 2 — Major", [], ""), ("Education 2 — Major", ["Other"], "")])
def test_acadias_word_for_a_major_it_does_not_list(site, monkeypatch, label, more, want):  # noqa: F811
    """No mathematics among its fifty, no star on the box, and the job stopped at the last page."""
    me = config.profile()
    me = {**me, "education": [me["education"][0], {**me["education"][1], "degree": "B.S. in Mathematics and Applied Mathematics"}]}
    monkeypatch.setattr(config, "profile", lambda: me)
    offered = ["Biology", "Computer Science", "Data Science / Analytics", "Finance", *more]
    page = site('<select data-ja-id="m"><option value="">Please Select</option>' + "".join(f"<option>{o}</option>" for o in offered) + "</select>")
    f = {"id": "m", "kind": "select", "label": label, "options": offered, "required": False}
    err = forms.fill_field(page, f, "Mathematics and Applied Mathematics", lambda v: None)
    assert page.input_value("select") == want and bool(err) is not bool(want)
    assert f.get("picked") == (want if "Other" in want else None), "the record says what the page shows"


@pytest.mark.parametrize("after, err", [(600, False), (60000, True)])
def test_a_list_that_comes_with_the_country_is_read_when_it_is_there(site, after, err):  # noqa: F811
    """The state of a school: the list was empty when the page was read, and so the job stopped at the last page."""
    page = site('<select data-ja-id="s"><option value="">Please Select</option></select>')
    page.evaluate("(ms) => setTimeout(() => { document.querySelector('select').innerHTML += '<option value=\"D1\"> Michigan </option><option value=\"D2\"> Minnesota </option>'; }, ms)", after)
    said = forms.fill_field(page, {"id": "s", "kind": "select", "label": "Education 1 — State", "options": [], "required": False}, "Michigan", lambda v: None)
    assert bool(said) is err and page.input_value("select") == ("" if err else "D1")


CONTACT = """<div class="phenom-form-container"><form class="rjsf">
<div class="field field-string"><label class="control-label" for="mail">Email Address<span class="required">*</span></label><input id="mail" type="text" required value="MAIL"></div>
<div class="field field-string"><label class="control-label" for="tel">Phone Number</label><input id="tel" type="text" value="(415) 555-0142"></div>
<div class="field field-string"><label class="control-label" for="city">City</label><input id="city" type="text" value="St Paul"></div>
<div class="field field-string"><label class="control-label" for="job">Current Job Title</label><input id="job" type="text" value="Analyst"></div><button type="button">Continue</button></form></div>"""


@pytest.mark.parametrize("after, least, most", [(900, 0.9, 5), (None, 7.5, 13)])
def test_the_sites_reading_of_the_resume_is_waited_for(site, after, least, most):  # noqa: F811
    """Acadia: the answers were known from the trial run and typed in at once, then the resume's school address came into the box."""
    page, a = site(CONTACT.replace("MAIL", "")), Phenom()
    if after:
        page.evaluate("ms => setTimeout(() => { document.querySelector('#mail').value = 'alex@example.edu'; }, ms)", after)
    began = time.monotonic()
    a.resume_read(page, 1)
    assert least <= time.monotonic() - began <= most and bool(page.input_value("#mail")) is bool(after)


def test_a_form_without_a_mail_box_or_with_a_filled_one_isnt_waited_for(site):  # noqa: F811
    for form in (CONTACT.replace("MAIL", "alex@example.com"), CONTACT.replace("Email Address", "Reference")):
        page, began = site(form), time.monotonic()
        Phenom().resume_read(page, 1)
        assert time.monotonic() - began < 4
    page, began = site(CONTACT.replace("MAIL", "")), time.monotonic()
    Phenom().resume_read(page)  # the look before Submit: nothing was uploaded
    assert time.monotonic() - began < 4


@pytest.mark.parametrize("basis, fixes, want", [
    ("fact", {}, "alex.rivera@example.com"), ("fact（页面上已填好）", {}, "alex.rivera@example.com"),
    ("llm", {}, "alex@example.edu"), ("fact", {("email address", None): "x"}, "alex@example.edu")])  # a guess isn't put back, nor what the last check has corrected
def test_a_contact_box_the_site_wrote_over_gets_the_applicants_own_again(site, basis, fixes, want):  # noqa: F811
    page, a = site(CONTACT.replace("MAIL", "alex@example.edu")), Phenom()
    said = lambda label, value, basis="fact": {"label": label, "kind": "text", "value": value, "basis": basis, "error": None, "nth": 0}  # noqa: E731
    snap = forms.snapshot(page, a.root)
    mail = next(f["label"] for f in snap.fields if f["label"].startswith("Email"))
    record = [said(mail, "alex.rivera@example.com", basis), said("Phone Number", "+1 415-555-0142"), said("City", "St. Paul"), said("Current Job Title", "Intern", "resume")]
    fixes = {(forms.norm(mail), None): v for v in fixes.values()}
    assert not a.check(page, snap, job(row=ROW, qa=record, corrections=fixes))
    assert page.input_value("#mail") == want
    # the same number and town written another way stay as they are
    assert [page.input_value(x) for x in ("#tel", "#city", "#job")] == ["(415) 555-0142", "St Paul", "Analyst"]


@pytest.mark.parametrize("times, stays", [(1, True), (9, False)])
def test_a_mail_address_that_comes_back_stops_the_job(site, times, stays):  # noqa: F811
    """The site may write its own again once the cursor has left the box: entered twice, then the job stops."""
    page, a = site(CONTACT.replace("MAIL", "alex@example.edu")), Phenom()
    page.evaluate("""times => { const e = document.querySelector('#mail'); e.addEventListener('blur', () => { if (times-- > 0) setTimeout(() => { e.value = 'alex@example.edu'; }, 200); }); }""", times)
    snap = forms.snapshot(page, a.root)
    mail = next(f["label"] for f in snap.fields if f["label"].startswith("Email"))
    said = a.check(page, snap, job(row=ROW, qa=[{"label": mail, "kind": "text", "value": "alex.rivera@example.com", "basis": "fact", "error": None, "nth": 0}], corrections={}))
    assert (said == []) is stays and (page.input_value("#mail") == "alex.rivera@example.com") is stays
    assert stays or "邮箱" in said[0] and "@" not in said[0]


REVIEW = """<div class="phenom-form-container"><form class="rjsf"><h2>Review</h2><p>Email Address</p><p>MAIL</p>BOX<button type="submit">Submit</button></form></div><footer>alex@example.edu</footer>"""


@pytest.mark.parametrize("left, shows, box, school, stops", [
    ("alex.rivera@example.com", "Alex.Rivera@example.com", "", False, 0), ("alex@example.edu", "", "", False, 1), ("alex.rivera@example.com", "alex@example.edu", "", False, 1),
    ("alex.rivera@example.com", "", '<input type="text" disabled value="alex@example.edu">', False, 1),
    ("alex.rivera@example.com", "alex@example.edu", "", True, 0)])  # a form that asks for the school's address as well
def test_nothing_is_sent_with_another_mail_address_than_was_entered(site, left, shows, box, school, stops):  # noqa: F811
    page, a = site(REVIEW.replace("MAIL", shows).replace("BOX", box)), Phenom()
    said = lambda label, value: {"label": label, "kind": "text", "value": value, "basis": "fact", "error": None, "nth": 0}  # noqa: E731
    qa = [said("Email Address", "alex.rivera@example.com"), said("City", "St. Paul")] + ([said("University Email", "alex@example.edu")] if school else [])
    me = {**config.profile(), "contact": {**config.profile()["contact"], "email": "alex.rivera@example.com", "school_email": "alex@example.edu"}}
    seen = [{"label": "Email Address", "nth": 0, "value": "alex@example.edu"}, {"label": "Email Address", "nth": 0, "value": left}, {"label": "City", "nth": 0, "value": "St Paul"}]
    out = a.check_before_submit(page, job(row=ROW, qa=qa, seen=seen, profile=me))
    assert len(out) == stops and not any("@" in x for x in out)


@pytest.mark.parametrize("keeps_on", [False, True])
def test_the_site_changes_the_mail_address_after_it_was_filled_in(site, keeps_on):  # noqa: F811
    """The live run of 08:29: entered right, and the resume's own address stood there when the page was left. Found and entered again; one that won't stay stops the job."""
    page, a = site(CONTACT.replace("MAIL", "")), Phenom()
    snap = forms.snapshot(page, a.root)
    mail = next(f for f in snap.fields if f["label"].startswith("Email"))
    assert forms.fill_field(page, mail, "alex.rivera@example.com", lambda v: None) is None and page.input_value("#mail") == "alex.rivera@example.com"
    page.evaluate("""again => { const put = () => { document.querySelector('#mail').value = 'alex@example.edu'; }; setTimeout(put, 400); if (again) setInterval(put, 300); }""", keeps_on)
    page.wait_for_timeout(700)
    assert page.input_value("#mail") == "alex@example.edu"
    record = [{"label": mail["label"], "kind": "text", "value": "alex.rivera@example.com", "basis": "fact", "error": None, "nth": 0}]
    said = a.check(page, forms.snapshot(page, a.root), job(row=ROW, qa=record, corrections={}))
    assert bool(said) is keeps_on and (keeps_on or page.input_value("#mail") == "alex.rivera@example.com")
