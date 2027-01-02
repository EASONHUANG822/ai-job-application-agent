"""Phenom's own form on the employer's address (?ats=phenom), and ApplicantStack's red list after Submit. Local pages and a fictional applicant only."""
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
