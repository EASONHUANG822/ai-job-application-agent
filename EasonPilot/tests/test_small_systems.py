"""Paycor, Pinpoint, Teamtailor, ClearCompany and ApplicantPro / isolved Hire, as small local pages with their own markup. No network."""
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, rules
from jobagent.apply import answers, ats_applicantpro, ats_clearcompany, forms, runner
from jobagent.apply.adapters import Blocked, Failed, Skip, Stalled, adapter_for
from jobagent.apply.ats_applicantpro import ApplicantPro
from jobagent.apply.ats_clearcompany import ClearCompany, sign_in_link
from jobagent.apply.ats_paycor import Paycor
from jobagent.apply.ats_pinpoint import Pinpoint
from jobagent.apply.ats_teamtailor import Teamtailor


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
        yield pg
        b.close()


def at(page, adapter, url, body):
    """The page after the adapter has put its names on it."""
    page.goto(url)
    body = "".join(x + (f"gnewton_section_{i}" if i < body.count("NTH") else "") for i, x in enumerate(body.split("NTH")))
    page.set_content(body)
    adapter.tidy(page)
    return forms.snapshot(page, adapter.root)


def named(snap, words):
    return next(f for f in snap.fields if words in f["label"])


@pytest.mark.parametrize("url, ats, cls", [
    ("https://recruitingbypaycor.com/career/JobIntroduction.action?clientId=8a78&id=8a79", "paycor", Paycor),
    ("https://acme.pinpointhq.com/en/postings/0b1c7a52-1111-4222-8333-944455556666", "pinpoint", Pinpoint),
    ("https://careers.acme.com/en/postings/0b1c7a52-1111-4222-8333-944455556666", "pinpoint", Pinpoint),
    ("https://acme.na.teamtailor.com/jobs/619654-analyst-intern", "teamtailor", Teamtailor),
    ("https://careers.acme.com/jobs/619654-analyst-intern?ats=teamtailor", "teamtailor", Teamtailor),
    ("https://careers.acme.com/jobs/619654-analyst-intern", "teamtailor", Teamtailor),
    ("https://joinus.acme.com/en/jobs/8284924-analyst-intern", "teamtailor", Teamtailor),
    ("https://apply.clearcompany.com/acme?jobId=0b1c7a52-1111-4222-8333-944455556666", "clearcompany", ClearCompany),
    ("https://acme.hrmdirect.com/employment/job-opening.php?req=1", "clearcompany", ClearCompany),
    ("https://acme.applicantpro.com/jobs/4308235", "applicantpro", ApplicantPro),
    ("https://acme.isolvedhire.com/jobs/1910751", "applicantpro", ApplicantPro),
])
def test_the_address_picks_it(url, ats, cls):
    assert rules.detect_ats(url) == ats
    assert type(adapter_for(ats, url)) is cls


# ---- Paycor

PAYCOR = """<div class="gnewtonSubmitResume"><form id="resumeForm"><div class="gnewtonSectionTitleClass">Apply with a Resume</div>
<input type="file" id="uploadResumeInput" class="gnewtonRequired"></form><form id="gnewtonForm">
<input type="hidden" name="ajaxResumeHashFilename" value="{sent}">
<div class="gnewtonQuestionWrapper"><div class="gnewtonQuestion">Are you 18 or older?</div><input type="hidden" id="q1">
<div class="gnewtonYes" id="y-q1" onclick="document.getElementById('q1').value='true'">Yes</div><div class="gnewtonNo" id="n-q1">No</div></div>
<div><div class="gnewtonQuestionLabelClass"><label>Desired Compensation</label></div><div class="gnewtonQuestionInputClass"><select title="Desired Compensation - Currency"><option>USD</option></select></div></div>
<div><div class="gnewtonQuestionLabelClass"></div><div class="gnewtonQuestionInputClass"><input type="hidden"><input type="number" title="Amount" required></div></div>
<div><div class="gnewtonQuestionLabelClass"></div><div class="gnewtonQuestionInputClass"><select title="Frequency"><option>Yearly</option><option>Hourly</option></select></div></div>
<a id="saveBtn">Submit</a></form></div>"""


def test_paycor_questions_and_pay(page):
    p = Paycor()
    url = "https://recruitingbypaycor.com/career/SubmitResume.action?clientId=1&id=2"
    snap = at(page, p, url, PAYCOR.format(sent=""))
    assert named(snap, "18 or older")["required"]
    assert named(snap, "Desired Compensation - Amount") and named(snap, "Desired Compensation - Frequency")
    assert named(snap, "Apply with a Resume")["required"]
    assert p.submit_button(snap)
    page.locator("#y-q1").click()
    assert not forms.is_empty(named(forms.snapshot(page, p.root), "18 or older"))
    assert not named(at(page, p, url, PAYCOR.format(sent="a1b2")), "Apply with a Resume")["required"]  # it is up already


def _cell(label, box="text", required=False, options=()):
    """One question of a Paycor form: its words in a <div>, in a label that belongs to no box."""
    need = ' required="required" class="gnewtonRequired"' if required else ""
    inner = {"select": f"<select{need}><option></option>{''.join(f'<option>{o}</option>' for o in options)}</select>",
             "checkbox": f'<div><input type="checkbox" name="NTH" value="{options and options[0]}">{options and options[0]}</div>'}.get(box, f'<input type="{box}" title="{label}"{need}>')
    return f'<div><div class="gnewtonQuestionLabelClass">{"<span>* </span>" if required else ""}<label>{label}</label></div><div class="gnewtonQuestionInputClass"><input type="hidden" value="{label}">{inner}</div></div>'


def _section(title, *parts):
    head = f'<dt class="gnewtonSectionTitleClass">{title}</dt>' if title else ""
    return f"<dl>{head}<dd>{''.join(p if p.startswith('<div') else f'<div><input type=hidden id=s_question_10_desclaimerText><p><b>{p}</b></p></div>' for p in parts)}</dd></dl>"


STATUS = ["Completed / Graduated", "Incomplete / Qualification Not Earned", "Incomplete / Still Attending"]
KIND = ["Bachelor of Arts", "Bachelor of Engineering", "High School Diploma / GED", "Master of Business Administration", "Master of Science"]
_SCHOOL = [_cell("School Name"), _cell("City"), _cell("Qualification Type", "select", options=KIND), _cell("Qualification Status", "select", options=STATUS)]
_JOB = [_cell("Job Title"), _cell("Employer Name"), _cell("City"), _cell("Currently Employed?", "checkbox", options=["This is my current employer"]), _cell("Start Date", "date"), _cell("Supervisor")]
_PERSON = [_cell("First Name"), _cell("Last Name"), _cell("Email", "email"), _cell("Phone", "tel"), _cell("Years Known")]
LONG = '<div class="gnewtonSubmitResume"><form id="gnewtonForm">' + "".join([
    _section("Personal Information", _cell("First Name", required=True), _cell("Email", "email", required=True)),
    _section("Contact Information", _cell("City", required=True), _cell("Mobile Phone", "tel", required=True)),
    _section("Education/Training", "High School or last grade completed", *_SCHOOL), _section("", "College or Technical School", *_SCHOOL),
    _section("", "Other Schooling or Training", *_SCHOOL),
    _section("Military Experience", _cell("Start Date", "date"), _cell("Rank/Type of Service")),
    _section("Employment History", "List positions starting with most recent. Current or Most Recent Employer", *_JOB), _section("", "2nd Previous Employer", *_JOB),
    _section("Work-Related References", "Please list three professional references. Do not include relatives. 1st Reference", *_PERSON), _section("", "2nd Reference", *_PERSON),
    _section("Applicant's Statement", _cell("Signature", required=True)),
    '<a id="saveBtn">Submit</a></form></div>'])
PAYCOR_URL = "https://recruitingbypaycor.com/career/SubmitResume.action?clientId=1&id=2"
SAM = {"education": [{"school": "Riverton University", "degree": "Master of Science", "level": "master", "field": "Statistics", "location": "Riverton, MO", "start": "2098-08", "end": "2099-12"},
                     {"school": "Lakeside College", "degree": "Bachelor of Engineering", "level": "bachelor", "field": "Software Engineering", "location": "Lakeside, IL", "start": "2016-09", "end": "2020-06"}],
       "experience": [{"title": "Data Intern", "company": "Acme", "location": "Riverton, MO", "start": "2021-05", "end": "2021-08"},
                      {"title": "Lab Assistant", "company": "Globex", "location": "Lakeside, IL", "start": "2019-05", "end": "2019-08"}]}


def test_paycor_long_form_says_whose_box_it_is(page):
    """"School Name" three times, "First Name" three times more. The applicant stood there as all three of
    his references, and his university as his high school."""
    from jobagent.apply import resume_fill
    from jobagent.apply.answers import of_a_reference
    snap = at(page, Paycor(), PAYCOR_URL, LONG)
    names = {f["id"]: f["label"] for f in snap.fields}
    assert [n for n in names.values() if n.endswith("School Name")] == ["High School — School Name", "Education 1 — School Name", "Education 2 — School Name"]
    assert [n for n in names.values() if n.endswith("Start Date")] == ["Military Service — Start Date", "Work Experience 1 — Start Date", "Work Experience 2 — Start Date"]
    assert [n for n in names.values() if n.endswith("City")] == ["City", "High School — City", "Education 1 — City", "Education 2 — City", "Work Experience 1 — City", "Work Experience 2 — City"]
    assert named(snap, "Signature")["label"] == "Signature" and named(snap, "Signature")["required"]
    people = of_a_reference(snap.fields)
    assert [n for i, n in names.items() if i in people] == [f"Reference {k} — {x}" for k in (1, 2) for x in ("First Name", "Last Name", "Email", "Phone", "Years Known")]
    assert [names[i] for i in names if i not in people and names[i].endswith(("First Name", "Email"))] == ["First Name", "Email"], "his own are still his"

    said = {names[i]: v for i, v in resume_fill.resolve([f for f in snap.fields if f["id"] not in people], SAM, snap.fields).items()}
    assert not [n for n in said if n.startswith(("High School", "Military", "Reference"))]
    assert (said["Education 1 — School Name"], said["Education 1 — Qualification Type"], said["Education 1 — Qualification Status"]) == ("Riverton University", "Master of Science", STATUS[2])
    assert (said["Education 2 — School Name"], said["Education 2 — Qualification Type"], said["Education 2 — Qualification Status"]) == ("Lakeside College", "Bachelor of Engineering", STATUS[0])
    assert (said["Work Experience 1 — Employer Name"], said["Work Experience 2 — Job Title"], said["Work Experience 2 — City"]) == ("Acme", "Lab Assistant", "Lakeside")
    assert said["Work Experience 1 — Currently Employed? — This is my current employer"] is False


def test_paycor_entries_without_a_line_between_them(page):
    """HC Forklift: "Employment History" with the same boxes twice in a row, then "Education History" with other questions after it."""
    snap = at(page, Paycor(), PAYCOR_URL, '<div class="gnewtonSubmitResume"><form id="gnewtonForm">' + _section("Employment History", *_JOB, *_JOB) +
              _section("Education History", *_SCHOOL, _cell("Location preferred"), _cell("Will you relocate?")) + _section("U.S. Equal Employment Opportunity", _cell("City")) + "</form></div>")
    labels = [f["label"] for f in snap.fields]
    assert labels[0] == "Work Experience 1 — Job Title" and labels[6] == "Work Experience 2 — Job Title" and labels[11] == "Work Experience 2 — Supervisor"
    assert labels[12] == "Education 1 — School Name" and labels[-2:] == ["Will you relocate?", "City"]


def test_paycor_stops_where_references_are_required(page):
    ctx = SimpleNamespace(profile={"name": "Sam Rivers"}, row={"company": "Acme"})
    must = _section("Professional Reference #1", _cell("First Name", required=True), _cell("Phone", "tel", required=True), _cell("Employer Name"))
    at(page, Paycor(), PAYCOR_URL, LONG)
    assert not Paycor().prepare(page, ctx)  # there they may stay empty, and the page was named before
    page.set_content(LONG.replace("NTH", "c").replace('<a id="saveBtn">', must + '<a id="saveBtn">'))
    with pytest.raises(Blocked, match="推荐人.*手动投"):
        Paycor().prepare(page, ctx)


def _paycor(*sections):
    return '<div class="gnewtonSubmitResume"><form id="gnewtonForm">' + "".join(sections) + '<a id="saveBtn">Submit</a></form></div>'


@pytest.mark.parametrize("title", ["References", "Professional Referees"])
def test_paycor_boxes_of_a_reference_by_any_name(page, title):
    """Each employer words its own. "Name:" and "Phone #" weren't taken for somebody else's and got the applicant's."""
    from jobagent.apply.answers import of_a_reference
    boxes = ["Name:", "Contact Name", "Phone #", "Cell Phone #:", "Name and Phone Number", "Company/Organization", "Relationship", "How long have you known this person?"]
    snap = at(page, Paycor(), PAYCOR_URL, _paycor(_section("Personal Information", _cell("First Name", required=True), _cell("Email", "email", required=True)),
                                                  _section(title, *map(_cell, boxes), _cell("May we contact your current employer?"))))
    people = of_a_reference(snap.fields)
    assert [f["label"] for f in snap.fields if f["id"] not in people] == ["First Name", "Email", "May we contact your current employer?"]


def test_paycor_whoever_referred_him_is_somebody_else(page):
    """"Referral Details" got the applicant's own name, mail and employer. The last check stopped it."""
    from jobagent.apply.answers import of_a_reference
    asked = ["First Name", "Last Name", "Email", "Phone", "Employer Name", "Title", "Relationship"]
    own = _section("Personal Information", _cell("First Name", required=True), _cell("Email", "email", required=True))
    after = _section("Contact Information", _cell("Address"), _cell("City"))
    snap = at(page, Paycor(), PAYCOR_URL, _paycor(own, _section("Referral Details", *map(_cell, asked)), after))
    people = of_a_reference(snap.fields)
    assert [f["label"] for f in snap.fields if f["id"] in people] == [f"Reference 1 — {x}" for x in asked]
    assert [f["label"] for f in snap.fields if f["id"] not in people] == ["First Name", "Email", "Address", "City"]
    assert not Paycor().prepare(page, SimpleNamespace(profile={}, row={"company": "Acme"}))


@pytest.mark.parametrize("title,boxes", [("Referral Source", ["How did you hear about us?", "Website or company", "Other"]), ("Referral Information", ["Were you referred by an employee?", "Name of website"])])
def test_paycor_a_source_is_not_a_person(page, title, boxes):
    snap = at(page, Paycor(), PAYCOR_URL, _paycor(_section(title, *map(_cell, boxes))))
    assert [f["label"] for f in snap.fields] == boxes


def test_paycor_a_line_about_referrals_heads_nothing(page):
    snap = at(page, Paycor(), PAYCOR_URL, _paycor(_section("Personal Information", "We pay a referral bonus.", _cell("First Name", required=True), _cell("City"))))
    assert [f["label"] for f in snap.fields] == ["First Name", "City"]


@pytest.mark.parametrize("line", [
    "Acme is an equal opportunity employer.", "Federal law requires all employers to verify the identity of all persons hired.",
    "Your reference number will be sent to the address below.", "I authorize Acme to contact my former employers, schools and references."])
def test_paycor_a_sentence_is_no_heading(page, line):
    """The applicant's own city became the first job's, and the name under a declaration a reference's: "这家必须填推荐人"."""
    body = _paycor(_section("Current Address", line, _cell("Address"), _cell("City", required=True), _cell("State"), _cell("Full Name", required=True), _cell("Signature", required=True)))
    assert [f["label"] for f in at(page, Paycor(), PAYCOR_URL, body).fields] == ["Address", "City", "State", "Full Name", "Signature"]
    assert not Paycor().prepare(page, SimpleNamespace(profile={}, row={"company": "Acme"}))


def test_paycor_a_way_to_hear_about_the_job_is_no_reference(page):
    pick = '<div><div class="gnewtonQuestionLabelClass"><label>How did you hear about us?</label></div><div class="gnewtonQuestionInputClass">' + "".join(
        f'<div><input type="radio" name="how" required value="{x}">{x}</div>' for x in ("Website", "Reference from a current employee")) + "</div></div>"
    at(page, Paycor(), PAYCOR_URL, _paycor(_section("General Information", pick)))
    assert not Paycor().prepare(page, SimpleNamespace(profile={}, row={"company": "Acme"}))


def test_paycor_schools_by_level_and_two_ticks_in_one(page):
    """"College" above "Graduate School": the newest school, the resume's first, went under "College" and the bachelor's under the other."""
    from jobagent.apply import resume_fill
    school = [_cell("School Name"), _cell("Graduated?", "checkbox", options=["Yes"]), _cell("Currently Attending?", "checkbox", options=["Yes"])]
    snap = at(page, Paycor(), PAYCOR_URL, _paycor(_section("Education", "High School", *school, "College or University", *school, "Graduate or Professional School", *school, "Business or Trade School", *school)))
    assert [f["label"] for f in snap.fields] == [f"{k} — {x}" for k in ("High School", "College", "Graduate School", "Other School") for x in ("School Name", "Graduated? — Yes", "Currently Attending? — Yes")]
    assert resume_fill.resolve(snap.fields, SAM, snap.fields) == {}


def test_paycor_says_what_is_agreed_to(page):
    """"I have read and agree to this statement" came without the statement, and the LLM would not tick it."""
    from jobagent.apply import answers
    fair = "I certify that all the statements in this application are true and that any falsification shall be sufficient cause for refusal to hire. This application will be active for a period of ninety days."
    hard = fair + " Any dispute between me and the Company shall be submitted to binding arbitration."
    agree = '<div><div class="gnewtonQuestionLabelClass"><label>Acceptance</label></div><div class="gnewtonQuestionInputClass"><div><input type="checkbox" name="NTH" required>I have read and agree to this statement</div></div></div>'
    privacy = "By checking this box, you acknowledge and consent to terms of the privacy policy, which says how your data will be collected, how it will be used and disclosed, how long it is kept and which rights you have."

    def boxes(statement):
        snap = at(page, Paycor(), PAYCOR_URL, '<div class="gnewtonSubmitResume"><form id="gnewtonForm">' + _section("Applicant's Statement", statement, agree, _cell("Signature", required=True)) +
                  _section("Comments", _cell("Comments")) + f'<dl><dt class="gnewtonSectionTitleClass">Privacy Policy Acknowledgement</dt><dd><div class="gnewtonFieldClass">{privacy}</div>{agree}</dd></dl></form></div>')
        return snap.fields
    tick, sign, comments, own = boxes(fair)
    assert tick["terms"] == tick["note"] == sign["note"] == fair and own["terms"] == privacy and not comments.get("note")
    assert not answers.binding_part(tick)
    tick, sign, *_ = boxes(hard)
    assert "arbitration" in answers.binding_part(tick) and answers.binds(tick, True, "Acme") and answers.binds(sign, "Sam Rivers", "Acme")
    assert not boxes("Please read this carefully.")[1].get("note"), "a short line is no statement"


def test_paycor_does_not_fill_the_form_from_the_resume(page):
    """Its own reading put the university in as the high school and ticked a past internship as the current job."""
    at(page, Paycor(), PAYCOR_URL, LONG + "<script>var gnns = {upload_helpers: {done: 'ok', success: function (r, again) { window.got = [r, again, this.done]; }}};</script>")
    Paycor().tidy(page)
    page.evaluate("gnns.upload_helpers.success({tempFileName: 't1', fields: [{id: 'email', value: 'sam@example.com'}, {id: 'q_20', value: 'Riverton University'}], checkedFields: [{id: 'q_70', value: 'yes'}]}, true)")
    assert page.evaluate("got") == [{"tempFileName": "t1", "fields": [{"id": "email", "value": "sam@example.com"}], "checkedFields": []}, True, "ok"]


# as its own script does it: the states come, and every text box is emptied, once the whole page has loaded
LATE = """<div class="gnewtonSubmitResume"><form id="gnewtonForm"><label>City<input id=c></label><label>State<select id=st></select></label></form></div>
<script>window.gnewton_fieldsMap = {}; function gnewton_init() { for (const x of ['MO', 'IL']) st.add(new Option(x)); c.value = ''; %s }
setTimeout(() => { try { gnewton_init(); } catch (e) {} }, 1200);</script>"""


@pytest.mark.parametrize("ends", ["gnewton_fieldsMap.initialized = true;", "throw new Error('its own');"])
def test_paycor_waits_for_the_page_to_empty_its_boxes_first(page, ends):
    """M&F Bank, on a slow day: the answers were typed, then the page's script emptied them."""
    snap = at(page, Paycor(), PAYCOR_URL, LATE % ends)
    assert named(snap, "State")["options"] == ["MO", "IL"]
    page.fill("#c", "Riverton")
    page.wait_for_timeout(700)
    assert page.input_value("#c") == "Riverton"


UPLOAD = """<div class="gnewtonSubmitResume"><form id="uploadResume"><input id="uploadResumeInput" type="file" onchange="up()"><div id="resumeDrop">Choose a File</div>
<div id="resumeDropping" style="display:none">Uploading...</div></form><form id="gnewtonForm"><input type="hidden" name="ajaxResumeHashFilename" id="h"></form></div>
<script>let tries = 0; const takes = %s;
function up() { const now = ++tries; resumeDropping.style.display = ''; setTimeout(() => { resumeDropping.style.display = 'none';
  if (now === takes) { h.value = 'a1b2'; uploadResumeInput.value = ''; } }, 900); }</script>"""


@pytest.mark.parametrize("takes, tries", [(1, 1), (2, 2), (0, 2)])
def test_paycor_waits_for_the_resume_to_arrive(page, takes, tries):
    """CRIT TeletonUSA: Submit was pressed under "Uploading...". The site gives a slow upload up without a word."""
    at(page, Paycor(), PAYCOR_URL, UPLOAD % takes)
    Paycor().resume_read(page)  # nothing was chosen yet: nothing to wait for
    page.set_input_files("#uploadResumeInput", {"name": "Resume_Alex_Rivera.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4"})
    if takes:
        Paycor().resume_read(page)
        assert page.input_value("#h") == "a1b2"
    else:
        with pytest.raises(Stalled, match="没收下简历"):
            Paycor().resume_read(page)
    assert page.evaluate("tries") == tries


HOME = "https://recruitingbypaycor.com/career/"


@pytest.mark.parametrize("sent, kept", [
    ([], True), ([f"POST {HOME}api/8a78/duplicate-check", f"POST {HOME}api/8a78/jobs/8a79/resume-fields", "POST https://www.google-analytics.com/g/collect"], True),
    ([f"POST {HOME}api/8a78/duplicate-check", f"POST {HOME}ApplyJob.action"], False), ([f"POST {HOME}Something.action"], False), ([f"POPUP {HOME}x"], False),
    # the form names its server itself: another one some day must not read as "nothing was sent", the job would be applied to twice
    (["POST https://careers.acme.example/career/ApplyJob.action"], False), (["POST https://apply.paycor.com/career/api/8a78/apply"], False)])
def test_paycor_knows_when_nothing_was_sent(page, sent, kept):
    snap = at(page, Paycor(), PAYCOR_URL, PAYCOR.format(sent=""))
    assert Paycor().kept_back(snap, sent) is kept and not Paycor().kept_back(None, sent)
    assert not Paycor().kept_back(at(page, Paycor(), PAYCOR_URL, "<h1>Thank you for applying</h1>"), sent)


def test_paycor_addresses():
    row = {"url": "https://recruitingbypaycor.com/career/JobIntroduction.action?clientId=8a78&id=8a79&source=x"}
    assert Paycor().start_url(row).endswith("JobIntroduction.action?clientId=8a78&id=8a79&m=t")
    with pytest.raises(Blocked):
        Paycor().start_url({"url": "https://recruitingbypaycor.com/career/CareerHome.action?clientId=8a78"})


# ---- Pinpoint

PINPOINT = """<form id="application-form"><div><div class="external-form__label external-form__label--required">Are you at least 18?</div>
<div><label for="r1">Yes</label><input type="radio" id="r1" name="q" aria-labelledby="answer-label-1"><label for="r2">No</label><input type="radio" id="r2" name="q" aria-labelledby="answer-label-2"></div></div>
<div><div class="external-form__label external-form__label--required"><div>State</div></div><div class="react-select"><div class="react-select__control"><div class="react-select__placeholder">Select</div>
<input class="react-select__input" role="combobox"></div></div></div>
<label for="t">Phone</label><input type="tel" id="t" value="{phone}"><button>Submit Application</button></form>"""


def test_pinpoint_names(page):
    snap = at(page, Pinpoint(), "https://acme.pinpointhq.com/x", PINPOINT.format(phone=""))
    assert named(snap, "at least 18")["options"] == ["Yes", "No"] and named(snap, "at least 18")["required"]
    assert named(snap, "State")["required"]


@pytest.mark.parametrize("words, closed", [
    ("Financial Rotational Intern - Summer 2027\nDate: Dec 16, 2026\nThank you for your interest. This job is currently unposted.", True),  # An employer
    ("Search by location\nYou can\u2019t view this job because it\u2019s not available at this time.", True),  # An employer
    ("Data Intern\nApply now\nThis job is currently posted in two places. Remote work is not available at this time.", False),
    ("Data Intern\nApply now\nIf you can't view this job description, call us. Housing is not available.", False)])
def test_successfactors_on_an_employers_own_address_says_the_job_is_gone(page, words, closed):
    a = adapter_for("successfactors")
    page.set_content("".join(f"<p>{w}</p>" for w in words.split("\n")))
    assert a.is_closed(forms.snapshot(page, None)) is closed


GONE = "0b1c7a52-1111-4222-8333-944455556666"


@pytest.mark.parametrize("there, listed, closed", [
    ("https://acme.pinpointhq.com/", [], True), ("https://acme.pinpointhq.com/en", [{"path": "/en/postings/other"}], True),  # Frazil, Portnox
    ("https://acme.pinpointhq.com/", [{"path": f"/en/postings/{GONE}"}], False),  # still open: something else is wrong
    ("https://acme.pinpointhq.com/", [{"url": f"https://acme.pinpointhq.com/en/postings/{GONE}"}], False),
    ("https://acme.pinpointhq.com/", None, False), ("https://acme.pinpointhq.com/", "error", False),  # nobody knows
    ("https://careers.acme.com/", [], False), ("https://acme.pinpointhq.com/users/sign_in", [], False)])
def test_pinpoint_posting_that_was_taken_down(monkeypatch, there, listed, closed):
    def get_json(url, **kw):
        assert url == "https://acme.pinpointhq.com/postings.json"
        if listed == "error":
            raise TimeoutError
        return {"data": listed}
    monkeypatch.setattr("jobagent.http.get_json", get_json)
    row = {"url": f"https://acme.pinpointhq.com/en/postings/{GONE}?ats=pinpointhq"}
    with pytest.raises(Skip if closed else Blocked, match="已关闭" if closed else "请手动看一下"):
        Pinpoint().form_url(SimpleNamespace(url=there), row)


def test_pinpoint_phone_typed_twice_is_put_right(page):
    p = Pinpoint()
    snap = at(page, p, "https://acme.pinpointhq.com/x", PINPOINT.format(phone="(555) 010-0199(555) 010-0199"))
    p.check(page, snap, SimpleNamespace(row={"company": "Acme"}))
    assert page.locator("#t").input_value() == "(555) 010-0199"


def test_pinpoint_demo_sites_are_not_jobs(page):
    say = "<p>This is a demo environment for testing purposes only. This is not a real job and any application you submit here is not a real application.</p>"
    assert Pinpoint().is_closed(at(page, Pinpoint(), "https://acme.pinpointhq.com/x", say))
    assert not Pinpoint().is_closed(at(page, Pinpoint(), "https://acme.pinpointhq.com/x", "<p>Strategy Intern. We test ideas.</p>"))


# ---- Teamtailor

TEAMTAILOR = """<form id="job-application-form"><div><label for="f">First name<sup aria-hidden="true">*</sup><span>Required</span></label><input id="f" required></div>
<div id="q_label">How did you hear about us?</div>
<button type="button" id="trigger" aria-haspopup="menu" aria-controls="dropdown-1" aria-label="Select an option" aria-labelledby="q_label q_selected"
 onclick="document.getElementById('dropdown-1').hidden = false"><span class="sr-only">Select an option</span>
 <div data-forms--inputs--choice-target="selectedOption" id="q_selected"></div></button>
<div id="dropdown-1" role="menu" hidden><button type="button" role="menuitemradio" onclick="q_selected.textContent='LinkedIn'">LinkedIn</button><button type="button" role="menuitemradio">Other</button></div>
<div data-controller="forms--inputs--upload"><label for="cv">Resume<sup>*</sup></label><input type="file" id="cv"><input type="hidden" name="candidate[resume_remote_url]" value="">
<div data-forms--inputs--upload-target="previewsContainer"></div></div>
<div><div><input type="hidden" value="0"><input type="checkbox" id="later"><label for="later">I agree that Acme may contact me for future employment opportunities.</label></div></div>
<button>Submit application</button></form>"""


def test_teamtailor_names_and_dropdown(page):
    t = Teamtailor()
    snap = at(page, t, "https://acme.teamtailor.com/jobs/1/applications/new", TEAMTAILOR)
    assert named(snap, "First name")["label"].rstrip(" *") == "First name"
    assert forms.is_empty(named(snap, "How did you hear"))
    assert named(snap, "Resume")["required"]
    assert not t.relevant(named(snap, "future employment"))
    page.locator("#trigger").click()
    page.locator("text=LinkedIn").first.click()
    page.evaluate("document.querySelector('[name$=\"_remote_url]\"]').value = 'https://files.example/cv.pdf'")
    t.tidy(page)
    snap = forms.snapshot(page, t.root)
    assert named(snap, "How did you hear")["value"] == "LinkedIn"
    assert not named(snap, "Resume")["required"]


def test_teamtailor_list_is_read_before_it_opens(page):
    """MacLean-Fogg: the form is grey until the questions that decide who may apply are answered, so no list opens before that. What
    it offers has to be known when the answers are worked out ("Fall 2027", not "December 2027")."""
    t = Teamtailor()
    snap = at(page, t, "https://acme.teamtailor.com/jobs/1/applications/new",
              TEAMTAILOR.replace('<div id="q_label">', '<div aria-disabled="true"><div id="q_label">').replace('<div data-controller="forms--inputs--upload">', '</div><div data-controller="forms--inputs--upload">', 1))
    f = named(snap, "How did you hear")
    assert f["options"] == ["LinkedIn", "Other"] and f["option_count"] == 2
    page.evaluate("document.querySelector('[aria-disabled]').removeAttribute('aria-disabled')")  # what an answer above does
    assert forms.fill_field(page, f, "Other", None) is None


def test_teamtailor_list_with_several_picks_shows_them(page):
    """MacLean-Fogg's "Select all that apply": what was picked stood under another name and was not seen, so the second try took it back."""
    t = Teamtailor()
    body = TEAMTAILOR.replace("selectedOption", "selectedOptions").replace("menuitemradio", "menuitemcheckbox").replace("Select an option", "Select one or more options") \
        .replace("q_selected.textContent='LinkedIn'", "q_selected.textContent = q_selected.textContent ? '' : 'LinkedIn'")
    snap = at(page, t, "https://acme.teamtailor.com/jobs/1/applications/new", body)
    f = named(snap, "How did you hear")
    assert forms.is_empty(f) and forms.fill_field(page, f, "LinkedIn", None) is None
    t.tidy(page)
    assert named(forms.snapshot(page, t.root), "How did you hear")["value"] == "LinkedIn"


def yes_no(name, said, knocks_out, picked=""):
    radios = "".join(f'<label><input type="radio" name="{name}" value="{v}" required {"checked" if v == picked else ""} onchange="look()">{v}</label>' for v in ("Yes", "No"))
    return f'<fieldset data-out="{knocks_out}"><legend>{said}<sup>*</sup></legend>{radios}</fieldset>'


def who_may_apply(*questions, always=False):
    """The first questions in a box of their own; an answer that doesn't do brings up the sentence, and everything below stays grey."""
    return f"""<form id="job-application-form"><section id="first"><div>{"".join(questions)}</div><div id="note" {"" if always else "hidden"}><h3>You have to meet these requirements to be able to apply</h3>
      <p>Even though this role is not a match, we would love to <a href="#">connect with you</a> for future opportunities.</p></div></section>
      <fieldset id="rest" disabled><label for="mail">Email<sup>*</sup></label><input id="mail" type="email" required><label for="why">Why this role?</label><textarea id="why"></textarea></fieldset>
      <button>Submit application</button></form><script>function look() {{ const all = [...document.querySelectorAll('#first fieldset')], given = all.map((f) => (f.querySelector(':checked') || {{}}).value);
        const out = all.some((f, i) => given[i] === f.dataset.out), done = given.every(Boolean);
        document.getElementById('note').hidden = !(out || {str(always).lower()} && !done); document.getElementById('rest').disabled = out || !done; }}
        look();</script>"""


AUTHORIZED, NEARBY = "Are you authorized to work in the United States?", "Are you currently based in the Springfield region?"


def test_teamtailor_says_who_may_not_apply(page):
    t, ctx = Teamtailor(), SimpleNamespace()
    at(page, t, "https://acme.teamtailor.com/jobs/1/applications/new", who_may_apply(yes_no("a", AUTHORIZED, "No"), yes_no("b", NEARBY, "No")))
    t.clear_way(page, ctx)  # hidden
    page.get_by_label("Yes").first.check()
    t.clear_way(page, ctx)
    page.get_by_label("No", exact=True).last.check()
    with pytest.raises(Skip, match="网站规定：「Are you authorized.*」答了 Yes、「Are you currently based in the Springfield region.*」答了 No，有一题不符合就不能申请"):
        t.clear_way(page, ctx)
    with pytest.raises(Skip):
        t.check(page, forms.snapshot(page, t.root), ctx)


def test_teamtailor_names_the_only_question(page):
    t = Teamtailor()
    at(page, t, "https://acme.teamtailor.com/jobs/1/applications/new", who_may_apply(yes_no("b", NEARBY, "No", picked="No")))
    with pytest.raises(Skip, match="网站规定：「Are you currently based in the Springfield region.*」答了 No，不符合就不能申请"):
        t.clear_way(page, SimpleNamespace())


@pytest.mark.parametrize("body", [
    who_may_apply(yes_no("a", AUTHORIZED, "No", picked="Yes"), yes_no("b", NEARBY, "No", picked="Yes")),     # all of them met
    who_may_apply(yes_no("a", AUTHORIZED, "No"), yes_no("b", NEARBY, "No"), always=True),                    # said before anything is answered
    who_may_apply(yes_no("a", AUTHORIZED, "No", picked="Yes"), yes_no("b", NEARBY, "No"), always=True),      # one still open
    who_may_apply(yes_no("b", NEARBY, "No", picked="No")).replace("You have to meet these requirements to be able to apply", "We can't wait to hear from you"),
    who_may_apply(yes_no("b", NEARBY, "", picked="No")) + "<p>You have to meet these requirements to be able to apply</p>",  # beside the form, in the posting
    TEAMTAILOR.replace("<form id=\"job-application-form\">", "<form id=\"job-application-form\"><p>You have to meet these requirements to be able to apply</p>"),  # under no question
])
def test_teamtailor_goes_on_otherwise(page, body):
    t = Teamtailor()
    at(page, t, "https://acme.teamtailor.com/jobs/1/applications/new", body)
    t.clear_way(page, SimpleNamespace())


STREETS = ["310 S Maple Blvd, St Louis MO 63105, United States", "310 N Maple Blvd, St Louis MO 63101-4804, United States"]


@pytest.mark.parametrize("options, found", [
    (STREETS, 1), (STREETS[:1], None), (["310 North Maple Boulevard, Saint Louis, MO, USA", *STREETS[:1]], 0), (["3100 N Maple Blvd, St Louis MO 63101"], None),
    (["310 N Maple Blvd, Chicago IL 60601"], None), (["310 N Maple Blvd, St. Louis, MO, USA", "310 N Maple Blvd, St Louis MO 63101, United States"], 1),
    (["310 N Maple Blvd W, St Louis MO 63101"], 0),
    (["310 North Maple Boulevard, Springfield, IL, USA", "310 North Maple Boulevard, St. Louis, MO, USA"], 1),  # the same street in two towns, no zip codes
    (["310 North Maple Boulevard, Springfield, IL, USA"], None),
    (["310 N Maple Blvd Apt 1N, St Louis MO 63101", "310 N Maple Blvd Apt 2S, St Louis MO 63101"], 1), (["310 N Maple Blvd Apt 1N, St Louis MO 63101"], None),  # somebody else's flat
    (["310 N Maple Blvd #3, St Louis, MO 63101", "310 N Maple Blvd, St Louis, MO 63101"], 1),
])
def test_an_address_is_the_very_street_or_none(options, found):
    """To the letters, 310 S was nearer to 310 N than its own entry with a nine-digit zip code."""
    want = "310 N Maple Blvd, Apt 2S, St. Louis, Missouri 63101, United States"
    assert forms.same_address(want, options) == (None if found is None else options[found])


@pytest.mark.parametrize("want, options, found", [
    ("310 N Maple Blvd Apt 2S, St. Louis, MO 63101", STREETS, 1), ("310 N Maple Blvd Apt 2S St. Louis MO 63101", STREETS, 1),
    ("5 Elm St, Kansas City, MO 64111", ["5 Elm St, Kansas City, KS, USA", "5 Elm St, Kansas City, MO, USA"], 1), ("5 Elm St, Ste. Genevieve, MO 63670", ["5 Elm Street, Ste. Genevieve, MO, USA"], 0),
    ("5 Elm St", ["5 Elm St, Springfield IL 62701"], None),  # which town?
    ("123 Main St", ["123 Main St, Springfield IL 62701", "123 Main St, Ann Arbor MI 48104"], 1)])  # his own street: the town is on file
def test_an_address_written_another_way(want, options, found):
    assert forms.same_address(want, options) == (None if found is None else options[found])


def suggests(page, streets):
    items = "".join(f'<button type="button" role="option" onclick="box.value=this.innerText; hits.hidden=true">{o}</button>' for o in streets)
    return at(page, Teamtailor(), "https://acme.teamtailor.com/jobs/1/applications/new", f"""<form id="job-application-form"><label for="box">Address<sup aria-hidden="true">*</sup></label>
      <input id="box" role="combobox" aria-autocomplete="list" aria-controls="hits" aria-haspopup="listbox" oninput="hits.hidden=!this.value">
      <div id="hits" role="listbox" hidden>{items}</div></form>""")


def test_an_address_box_stays_empty_when_no_suggestion_fits(page):
    """"310 N Maple", typed to search for it, stayed there; the second try took that for the whole address, and so did the record."""
    f = named(suggests(page, STREETS[:1]), "Address")
    assert "找不到" in forms.fill_field(page, f, "310 N Maple Blvd, Apt 2S, St. Louis, Missouri 63101, United States", None)
    assert page.locator("#box").input_value() == ""


def test_an_address_box_takes_the_right_suggestion(page):
    f = named(suggests(page, STREETS), "Address")
    assert forms.fill_field(page, f, "310 N Maple Blvd, Apt 2S, St. Louis, Missouri 63101, United States", None) is None
    assert page.locator("#box").input_value() == STREETS[1] == f["picked"]


ID = "b01ae735-833d-4868-905e-2bdb9f444eb1"
KEY = "Ab3d-xYz9-QR7STUvwxyzABcdEFghIJklMNopQR_stU"
HELD = "https://careers.acme.com/jobs/708927-supply-chain-intern/applications/email_verification_needed"


@pytest.mark.parametrize("url, sent", [
    (f"https://careers.acme.com/jobs/763897-it-intern/surveys?job_application_id={ID}&track=true", True),  # the voluntary EEO survey
    (f"https://acme.teamtailor.com/applications/{ID}/thanks", True),
    (f"https://careers.acme.com/jobs/763897-it-intern/surveys/{KEY}", True),  # Apollo Mechanical
    (f"https://careers.acme.com/jobs/763897-it-intern/surveys/{KEY}?job_application_id={ID}", True),
    ("https://careers.acme.com/jobs/763897-it-intern/surveys", False),
    ("https://careers.acme.com/jobs/763897-it-intern/surveys/new", False),
    ("https://careers.acme.com/jobs/763897-it-intern/surveys/how-was-it-to-apply-for-a-job-at-our-company", False),  # words, not a key
    (f"https://careers.acme.com/jobs/763897-it-intern/applications/new?back=/surveys/{KEY}", False),
    ("https://careers.acme.com/jobs/763897-it-intern/applications/new", False),
    (HELD, False),
])
def test_teamtailor_knows_when_the_application_is_in(page, url, sent):
    """Sent, and then a survey nobody had seen before: taken for "no confirmation"."""
    assert Teamtailor().is_success(at(page, Teamtailor(), url, "<h1>EEO (US)</h1><p>Please complete this voluntary form.</p>")) is sent
    if url == HELD:  # an employer's own friendly words there don't say that it is in
        assert not Teamtailor().is_success(at(page, Teamtailor(), url, "<h1>Verify your email</h1><p>Thank you for your interest in Acme.</p>"))


class Box:
    """The mailbox: the first link in `body` that the pattern asks for."""
    def __init__(self, body, breaks=0):
        self.body, self.breaks, self.asked = body, breaks, []

    def wait_for(self, sender, pattern, since, timeout, naming=""):
        self.asked.append((sender, naming))
        if self.breaks:
            self.breaks -= 1
            raise TimeoutError("The read operation timed out")
        return m[1] if (m := pattern.search(self.body)) else None


ON = "https://careers.acme.com/jobs/708927-supply-chain-intern/applications/verify_email/tok123"


@pytest.mark.parametrize("moves_on, onward, pressed", [(True, "", True), (False, "", True), (False, ON, True),  # A link, and it was left there
                                                       (False, "https://evil.example/jobs/708927-supply-chain-intern/applications/verify_email/tok123", False),
                                                       (False, ON.replace("708927", "7089271"), False)])
def test_teamtailor_opens_the_link_it_was_sent(page, monkeypatch, moves_on, onward, pressed):
    """MacLean-Fogg's second posting: "Please click the verification link in the email to complete your application"."""
    link = "https://careers.acme.com/jobs/708927-supply-chain-intern/applications/confirm_email/tok123?candidate_uuid=1&amp;x=2"
    box = Box("https://careers.acme.com/privacy-policy https://careers.acme.com/jobs/7089271-other/applications/confirm_email/bad "
              f"https://evil.example/jobs/708927-supply-chain-intern/applications/confirm_email/bad {link}", breaks=1)
    monkeypatch.setattr("jobagent.code_access.activation_mailbox", lambda address: box)
    done, opened = f"https://careers.acme.com/jobs/708927-supply-chain-intern/surveys?job_application_id={ID}", []
    go = f"location.href = '{done}'"

    def confirm(route):
        opened.append(route.request.url)
        route.fulfill(content_type="text/html", body="<h1>Confirm your application</h1>" + (f"<a href='{onward}' onclick=\"{go}; return false\">Complete application</a>" if onward else
                                                               f"<button onclick=\"{go}\">Complete application</button>") + (f"<script>setTimeout(() => {{ {go} }}, 500)</script>" if moves_on else ""))
    page.route("**/confirm_email/**", confirm)
    a, ctx = Teamtailor(), SimpleNamespace(profile=config.profile())
    snap = at(page, a, HELD, "<h1>Verify your email</h1>")
    try:
        assert a.finish_by_mail(page, snap, ctx, None) and a.is_success(forms.snapshot(page, None)) is pressed
    finally:
        page.unroute("**/confirm_email/**")
    assert opened == ["https://careers.acme.com/jobs/708927-supply-chain-intern/applications/confirm_email/tok123?candidate_uuid=1&x=2"]
    assert box.asked == [("teamtailor", "acme")] * 2  # Gmail didn't answer the first time


def test_teamtailor_without_the_mail_nothing_was_sent(page, monkeypatch):
    a, ctx = Teamtailor(), SimpleNamespace(profile=config.profile())
    monkeypatch.setattr("jobagent.apply.ats_teamtailor.MAIL_WAIT", 1)
    monkeypatch.setattr("jobagent.code_access.activation_mailbox", lambda address: SimpleNamespace(wait_for=lambda *args, **kw: page.wait_for_timeout(600)))
    snap = at(page, a, HELD, "<h1>Verify your email</h1>")
    with pytest.raises(Blocked, match="点了提交.*没有交上.*本人"):  # both words keep it from being applied to again (找岗位/apply_jobs.unfinished)
        a.finish_by_mail(page, snap, ctx, None)
    assert not a.finish_by_mail(page, at(page, a, "https://careers.acme.com/jobs/708927-x/applications/new", "<p>form</p>"), ctx, None)
    monkeypatch.setattr("jobagent.code_access.activation_mailbox", lambda address: None)
    with pytest.raises(Blocked, match="点了提交.*读不到邮箱.*本人"):
        a.finish_by_mail(page, snap, ctx, None)


def test_teamtailor_stops_when_the_form_is_elsewhere(page):
    t = Teamtailor()
    page.goto("https://acme.teamtailor.com/jobs/1-analyst")
    assert t.form_url(page, {}) == "https://acme.teamtailor.com/jobs/1-analyst/applications/new"
    page.goto("https://jobs.other-ats.example/1")
    with pytest.raises(Blocked, match="别的网站"):
        t.handle_auth(page, forms.snapshot(page, None), None)


# ---- ClearCompany

def field(name, id_, need=""):
    return f'<div class="form-field"><label class="control-label field-title" for="{id_}">{name} {need}</label><input id="{id_}" {"required" if need else ""}></div>'


REFERENCES = "".join(field(f"{n} Reference Name", f"n{n}") + field("Relationship to applicant", f"r{n}") + field("Phone Number", f"p{n}") + field("Email Address", f"e{n}")
                     for n in ("First", "Second"))
CLEAR = f"""<div class="form-page-holder"><form class="section-form"><h3>APPLICANT</h3>{field("Phone Number", "own", "*")}
<h3>EDUCATION</h3><div class="section-repeatable">{field("School or Institution", "s1")}<a class="remove-row-button" onclick="this.parentElement.remove()">Remove Row</a></div>
<h3>REFERENCES</h3><div class="form-field"><span class="field-title">I will provide references upon request.</span><label><input type="checkbox">Yes</label></div>{REFERENCES}
<h3>STATEMENT</h3><div class="control-label"><p>I waive any and all claims I might have.</p></div>{field("Initial:&nbsp;", "i1", "*")}
<div class="control-label"><p>I will show proof of identity.</p></div>{field("Initial:&nbsp;", "i2", "*")}<button>Submit</button></form></div>"""


def test_clearcompany_names_rows_references_and_initials(page):
    c = ClearCompany()
    snap = at(page, c, "https://acme.clearcompany.com/careers/jobs/1/apply", CLEAR)
    labels = [f["label"] for f in snap.fields if c.relevant(f)]
    assert any("Education 1" in x and "School or Institution" in x for x in labels)
    assert [x for x in labels if "Phone Number" in x] == ["Phone Number"]  # the applicant's; the references' stay empty
    assert not [x for x in labels if "Email Address" in x or "Relationship" in x or "Reference Name" in x]
    assert any("I will provide references" in x or x.startswith("Yes") for x in labels)
    first, second = [x for x in labels if x.startswith("Initial")]
    assert "waive any and all claims" in first and "proof of identity" in second


@pytest.mark.parametrize("url, start", [
    ("https://acme.clearcompany.com/careers/jobs/0b1c7a52-1111-4222-8333-944455556666/apply?source=x", "https://acme.clearcompany.com/careers/jobs/0b1c7a52-1111-4222-8333-944455556666"),
    ("https://apply.clearcompany.com/acme?jobId=0b1c7a52-1111-4222-8333-944455556666", "https://apply.clearcompany.com/acme?jobId=0b1c7a52-1111-4222-8333-944455556666")])
def test_clearcompany_starts_at_the_posting(page, url, start, monkeypatch):
    """The form alone stays open after the posting is gone."""
    monkeypatch.setattr("jobagent.apply.ats_clearcompany.STILL_GONE", 1500)
    c = ClearCompany()
    assert c.start_url({"url": url}) == start
    gone = "<p>We are having trouble loading the job description. Please try again later.</p>"
    page.set_content(gone)
    with pytest.raises(Blocked, match="多半已经关了"):
        c.drawn(page)
    posting = '<p>Data Intern</p><a href="https://acme.clearcompany.com/careers/jobs/0b1c7a52-1111-4222-8333-944455556666/apply?source=CJB-0">APPLY</a>'
    page.set_content(gone)  # there for a moment only, while the page loads
    page.evaluate("(html) => setTimeout(() => { document.body.innerHTML = html; }, 700)", posting)
    c.drawn(page)
    page.set_content(posting)
    c.drawn(page)
    assert c.form_url(page, {"url": url}).endswith("/apply?source=CJB-0")


def test_clearcompany_has_a_row_per_job_of_the_resume(page, monkeypatch):
    monkeypatch.setattr("jobagent.resume.structured", lambda key: {"experience": [{"company": "Acme", "end": "2026-08"}, {"company": "Globex", "end": "Present"}]})
    row = """<div class="section-repeatable"><div class="form-field"><label class="field-title" for="c{0}">Company Name</label><input type="text" id="c{0}" value="{2}"></div>
      <label><input type="checkbox" class="present-date-option" {1}><span>Present </span></label><a class="remove-row-button" onclick="window.row=this.parentElement; document.querySelector('.modal').hidden=false">Remove Row</a></div>"""
    ask = '<div class="modal" hidden>Are you sure you want to remove this row? <button>Cancel</button><button onclick="row.remove(); this.parentElement.hidden=true">Remove</button></div>'
    shown = ["Course project", "ACME", "Globex"]
    c, ctx = ClearCompany(), SimpleNamespace(row={"resume": "SDE"})
    page.goto("https://acme.clearcompany.com/careers/jobs/1/apply")
    page.set_content('<div class="form-page-holder"><form class="section-form"><h3>EMPLOYMENT HISTORY</h3>' + "".join(row.format(i, "checked" * (i == 1), x) for i, x in enumerate(shown)) +
                     "<a class=add-row-button>Add Additional Row</a></form></div>" + ask)
    assert c._rows(page, ctx)
    snap = forms.snapshot(page, c.root)
    assert [f["label"] for f in snap.fields if c.relevant(f)] == ["Work Experience 1 — Company Name", "Work Experience 2 — Company Name"]
    assert [f["value"] for f in snap.fields if c.relevant(f)] == ["ACME", "Globex"]  # the project the site took for a job is gone
    assert [b.is_checked() for b in page.locator(".present-date-option").all()] == [False, True]
    assert not c._rows(page, ctx)


def test_a_box_without_a_name_takes_in_no_others(page):
    """"Present" beside each job has no name, and made one more question of every box of the page, headed
    by the first notice on it: "Your video is being processed"."""
    c = ClearCompany()
    boxes = lambda name, title, *names: f'<div class="form-field"><span class="control-label field-title">{title} <span>*</span></span><div class="option-holder required">' + "".join(  # noqa: E731
        f'<div class="checkbox"><label><input type="checkbox" name="{name}"><span>{n}</span></label></div>' for n in names) + "</div></div>"
    job = '<div class="section-repeatable"><label class="field-title" for="c{0}">Company Name</label><input type="text" id="c{0}"><label><input type="checkbox" class="present-date-option"><span>Present</span></label></div>'
    snap = at(page, c, "https://acme.clearcompany.com/careers/jobs/1/apply", '<div class="form-page-holder"><div class="alert">Your video is being processed.</div><form class="section-form">'
              + boxes("a-0", "Desired shift (check all that apply):", "Day Shift", "Night Shift") + boxes("b-0", "Other positions of interest:", "Welder", "Assembly")
              + job.format(1) + job.format(2) + boxes("c-0", "Please confirm you read the above.", "I Agree") + "</form></div>")
    # One of them beside the start date says something else, and the question was back
    start = '<div class="form-field required"><label class="field-title" for="s">What date are you able to start? *</label><input type="text" id="s"><label><input type="checkbox" class="present-date-option"><span>Two weeks from accepting terms of an offer letter</span></label></div>'
    more = at(page, c, "https://acme.clearcompany.com/careers/jobs/1/apply", '<div class="form-page-holder"><div class="alert">Your video is being processed.</div><form class="section-form">' + start + job.format(1) + job.format(2) + "</form></div>")
    assert [f["label"] for f in more.fields if c.relevant(f)] == ["What date are you able to start?", "Work Experience 1 — Company Name", "Work Experience 2 — Company Name"]
    asked = {f["label"]: f["options"] for f in snap.fields if "checkbox" in f["kind"] and c.relevant(f)}
    assert asked == {"Desired shift (check all that apply):": ["Day Shift", "Night Shift"], "Other positions of interest:": ["Welder", "Assembly"],
                     "Please confirm you read the above. — I Agree": []}


def test_clearcompany_says_why_it_goes_no_further(page):
    c = ClearCompany()
    no = "<p>Thank you for your interest. Unfortunately at this time, we are currently unable to provide employment sponsorship. Good luck.</p>"
    snap = at(page, c, "https://acme.clearcompany.com/careers/jobs/1/apply", no)
    with pytest.raises(Blocked, match="unable to provide employment sponsorship"):
        c.handle_auth(page, snap, None)
    assert not runner._thanks(c, snap)  # turned down is not applied
    assert runner._thanks(c, at(page, c, "https://acme.clearcompany.com/careers/jobs/1/apply", "<p>Thank you for applying! We have received your application.</p>"))
    framed = '<iframe class="third-party-iframe" src="https://acme.clearcompany.com/authredirect/formsengine?fp=1" width=300 height=300></iframe>'
    with pytest.raises(Blocked, match="签名表"):
        c.handle_auth(page, at(page, c, "https://acme.clearcompany.com/careers/jobs/1/apply", framed), None)


def test_clearcompany_waits_for_the_questions(page):
    """Ripken Baseball: the empty frame of the form, with its Submit button, passed for a form that was filled."""
    c = ClearCompany()
    body = """<div class="form-page-holder"><form class="section-form"><div id="q"></div></form><p id="wait">Loading...</p><button>Submit</button></div>
      <script>setTimeout(() => { q.innerHTML = '<label for=a>First Name</label><input id=a>'; wait.style.display = 'none'; }, 800)</script>"""
    page.goto("https://acme.clearcompany.com/careers/jobs/1/apply")
    page.set_content(body)
    snap = forms.snapshot(page, c.root)
    assert not snap.fields and c.submit_button(snap) is None
    assert c.handle_auth(page, snap, None)
    snap = forms.snapshot(page, c.root)
    assert snap.fields and c.submit_button(snap)


def crumbs(active, prescreen=False):
    """Three pages, as the site marks them: those the applicant has been on are links."""
    kind = lambda n: "active" + (" breadcrumbs-prescreen" if n == 0 and prescreen else "") if n == active else (  # noqa: E731
        "breadcrumbs-prescreen" if n == 0 and prescreen else "breadcrumbs-page-link") if n < active else ""
    go = "document.querySelector('li.active').className = 'breadcrumbs-page-link'; this.className = 'active'; window.gone = (window.gone || 0) + 1"
    return "<ol>" + "".join(f'<li class="page-{n} {kind(n)}" onclick="{go}">Page {n + 1}</li>' for n in range(3)) + \
        '</ol><div class="form-page-holder"><form class="section-form"><label for="a">First Name</label><input id="a"></form></div>'


@pytest.mark.parametrize("prescreen, first", [(False, "Page 1"), (True, "Page 2")])
def test_clearcompany_signed_in_again_starts_at_the_first_page(page, prescreen, first):
    """After a trial run the site opened the application on its last page. Nobody
    saw the resume that was on it, nor any answer given before."""
    c, at_ = ClearCompany(), "https://acme.clearcompany.com/careers/jobs/1/apply/2"
    if prescreen:  # asked before the account, in every run
        assert not c.handle_auth(page, at(page, c, at_, crumbs(0, True)), None)
    assert c.handle_auth(page, at(page, c, at_, crumbs(2, prescreen)), None)
    assert page.locator("li.active").inner_text() == first and page.evaluate("window.gone") == 1
    assert not c.handle_auth(page, forms.snapshot(page, c.root), None)
    assert not c.handle_auth(page, at(page, c, at_, crumbs(2, prescreen)), None)  # got there page by page


def test_clearcompany_a_new_application_goes_on_from_page_to_page(page, monkeypatch):
    c, at_ = ClearCompany(), "https://acme.clearcompany.com/careers/jobs/1/apply/2"
    assert not c.handle_auth(page, at(page, c, at_, crumbs(0)), None) and not c.handle_auth(page, at(page, c, at_, crumbs(1)), None)
    c = ClearCompany()
    monkeypatch.setattr(ats_clearcompany, "TURNS_IN", 300)
    snap = at(page, c, at_, crumbs(2).replace("onclick=", "data-x="))
    with pytest.raises(Failed, match="Page 1"):
        c.handle_auth(page, snap, None)


def test_an_application_without_a_question_is_not_sent(page):
    page.goto("https://acme.clearcompany.com/careers/jobs/1/apply")
    assert "没有读到" in ClearCompany().check_before_submit(page, SimpleNamespace(seen=[], qa=[], row={}))[0]
    assert ClearCompany().check_before_submit(page, SimpleNamespace(seen=[{"label": "First Name"}], qa=[], row={})) == []


def test_clearcompany_sign_in_link():
    mail = '<a href="{}">View/Edit Application</a><a href="https://apply.clearcompany.com/privacy">Privacy</a>'
    assert sign_in_link(mail.format("https://clrco.com/a1b2")) == "https://clrco.com/a1b2"
    assert sign_in_link(mail.format("https://clrco.com.evil.example/a1b2")) is None
    assert sign_in_link(mail.format("http://example.com/clearcompany.com")) is None


# ---- ApplicantPro and isolved Hire

WIZARD = """<div id="steps"><a class="step {a}" data-file="resume">Resume</a><a class="step {b}" data-file="education">Educational Background</a>
<a class="step" data-file="submit" href="#">Submit Application</a></div><div id="landingStrip">{body}<div class="application-footer">
<button id="previous">Back</button><button id="next" onclick="{go}">{next}</button></div></div>"""
ENTRY = """<p>{must}</p>{listed}<div id="education_0"><form><fieldset><legend>School</legend><label class="sr-only" for="school">School Name*</label>
<input class="required" id="school"></fieldset><input type="submit" value="Save Education"></form></div>"""
MUST = "You must provide at least 1 educational institution(s)."
LISTED = '<div class="panel panel-default"><a class="edit" data-id="1">Edit</a><a class="delete" data-id="1">Delete</a></div>'
HERE = "https://acme.applicantpro.com/apply/1-0.php"


def wizard(body, step="resume", go="", next="Proceed to Next Step"):  # noqa: A002
    return WIZARD.format(a="current" if step == "resume" else "", b="current" if step == "education" else "", body=body, go=go, next=next)


def two_schools():
    a = ApplicantPro()
    a._resume = {"education": [{"school": "University of Michigan"}, {"school": "University of Toronto"}]}
    return a


def test_applicantpro_menu_link_is_not_the_submit_button(page):
    a = ApplicantPro()
    snap = at(page, a, HERE, wizard("<h1>Instructions</h1>"))
    assert a.submit_button(snap) is None and a.next_button(snap)["text"] == "Proceed to Next Step"
    last = at(page, a, HERE, wizard("<h1>Submit Application</h1>", next="Submit Application"))
    assert a.next_button(last) is None and a.submit_button(last)["tag"] == "button"


def test_applicantpro_resume_goes_up_first(page):
    a, box = ApplicantPro(), '<label for="cv">Choose a file</label><input type="file" id="cv" class="required"><label for="w">Text Resume</label><textarea id="w"></textarea>'
    snap = at(page, a, HERE, wizard(box, next="Upload Files"))
    assert a.next_button(snap)["text"] == "Upload Files"
    assert [f["kind"] for f in snap.fields if a.relevant(f)] == ["file"]
    snap = at(page, a, HERE, wizard('<div class="uploaded-resumes-container"><div class="file"><p>cv.pdf</p></div></div>' + box))
    assert not [f for f in snap.fields if a.relevant(f)]


@pytest.mark.parametrize("listed, stays", [
    (["Resume_Alex_Rivera_SDE.pdf"], []),
    (["Resume_Alex_Rivera_AIE.pdf", "Resume_Alex_Rivera_SDE.pdf"], []),
    (["Transcript.pdf", "Resume_Alex_Rivera_AIE.pdf"], ["Transcript.pdf"]),  # not one of the resumes: left alone
])
def test_applicantpro_the_file_of_an_earlier_run_comes_off_first(page, listed, stays):
    """The draft of a trial run still had its resume, nothing was uploaded, and nobody could say which one would go out."""
    files = "".join(f'<div class="file"><button class="delete"><span>Delete Resume</span></button><img alt="{n}"><p>{n}</p></div>' for n in listed)
    a, box = ApplicantPro(), '<label for="cv">Choose a file</label><input type="file" id="cv" class="required">'
    ctx = SimpleNamespace(row={"company": "Acme"}, profile={"resumes": {k: {"pdf": f"materials/Resume_Alex_Rivera_{k}.pdf"} for k in ("SDE", "AIE")}}, seen=[], qa=[], binds=[])
    at(page, a, HERE, wizard(f'<div class="uploaded-resumes-container">{files}</div>{box}'))
    page.evaluate("""() => { window.asked = 0; for (const b of document.querySelectorAll('.file .delete')) b.onclick = () => {
        window.asked += 1; if (confirm('Are you sure you want to remove this file?')) setTimeout(() => b.closest('.file').remove(), 300); }; }""")
    assert a._old_resume(page, ctx) and page.evaluate("window.asked") == len(listed) - len(stays)
    a.tidy(page)
    snap = forms.snapshot(page, a.root)
    assert page.locator(".file img").evaluate_all("es => es.map(e => e.alt)") == stays
    assert bool([f for f in snap.fields if a.relevant(f)]) is not bool(stays)
    page.evaluate("""() => document.querySelector('.uploaded-resumes-container').insertAdjacentHTML('beforeend',
        '<div class="file"><button class="delete"></button><img alt="Resume_Alex_Rivera_SDE.pdf"></div>')""")
    assert not a._old_resume(page, ctx)  # this run's own upload stays


def test_applicantpro_stops_when_the_old_file_cannot_be_removed(page, monkeypatch):
    a, box = ApplicantPro(), '<label for="cv">Choose a file</label><input type="file" id="cv" class="required">'
    ctx = SimpleNamespace(profile={"resumes": {"SDE": {"pdf": "materials/Resume_Alex_Rivera_SDE.pdf"}}})
    at(page, a, HERE, wizard(f'<div class="uploaded-resumes-container"><div class="file"><button class="delete"></button><img alt="Resume_Alex_Rivera_SDE.pdf"></div></div>{box}'))
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: None)
    with pytest.raises(Blocked, match="删不掉"):
        a._old_resume(page, ctx)


def test_applicantpro_schools_one_after_another(page):
    a = two_schools()
    snap = at(page, a, HERE, wizard(ENTRY.format(must=MUST, listed=""), "education"))
    assert "Education 1" in snap.fields[0]["label"] and "School Name" in snap.fields[0]["label"]
    assert a.next_button(snap)["text"] == "Save Education"
    snap = at(page, a, HERE, wizard(ENTRY.format(must=MUST, listed=LISTED), "education"))
    assert "Education 2" in snap.fields[0]["label"]
    snap = at(page, a, HERE, wizard(ENTRY.format(must=MUST, listed=LISTED * 2), "education"))
    assert not snap.fields and a.next_button(snap)["text"] == "Proceed to Next Step"


def test_applicantpro_passes_over_what_asks_nothing(page):
    a, ctx = two_schools(), SimpleNamespace(binds=[])
    go = "document.querySelector('[data-file=education]').className='step';document.querySelector('[data-file=submit]').className='step current'"
    snap = at(page, a, HERE, wizard(ENTRY.format(must="", listed=""), "education", go))
    assert not snap.fields  # a list that may stay empty: its form is put away
    assert a._pass_over(page, snap, ctx) and a._step(page) == "submit"
    snap = at(page, a, HERE, wizard(ENTRY.format(must=MUST, listed=""), "education", go))
    assert not a._pass_over(page, snap, ctx) and a._step(page) == "education"


@pytest.mark.parametrize("text, stops", [
    ("<label>Reference 1 Name<input class=required></label>", "推荐人"),
    ("<label>Reference 1 Type<select class=required><option>Personal</option></select></label>", "推荐人"),
    ("<p>I hereby release from liability the employer and all other persons for furnishing such information.</p>", "约束条款"),
    ('<p>All of this is true.</p><canvas class="pad"></canvas>', "手写签名"),
    ("<p>All of this is true.</p><input type=checkbox>", None)])
def test_applicantpro_reads_the_statement_before_filling(page, text, stops):
    a, ctx = ApplicantPro(), SimpleNamespace(row={"company": "Acme"})
    page.goto(HERE)
    step = "references" if "Reference" in text else "disclosure"
    page.set_content(f'<div id="steps"><a class="step" data-file="{step}"></a></div><div id="landingStrip"></div>')
    page.route("**/apply/view.php*", lambda r: r.fulfill(content_type="text/html", body=text))
    try:
        if stops:
            with pytest.raises(Blocked, match=stops):
                a._statement(page, ctx)
        else:
            a._statement(page, ctx)
    finally:
        page.unroute("**/apply/view.php*")


def test_applicantpro_a_statement_agreed_to_as_a_whole_is_no_stop(page, monkeypatch, tmp_path):
    """The text that stopped a job is kept to be read out; agreed to from beginning to end, it stops no more, and one sentence more does."""
    said = "I hereby agree to drug testing as required by Acme policy and release Acme from all liability arising from such testing."
    entry = {"match": "applicant statement", "answer": "Yes", "terms": r"^\W*" + r"[\W\d]+".join(re.findall(r"\w+", said)) + r"\W*$"}
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    ctx, body = SimpleNamespace(row={"company": "Zenith"}), [f"<p>{said}</p>"]
    page.goto(HERE)
    page.set_content('<div id="steps"><a class="step" data-file="disclosure"></a></div><div id="landingStrip"></div>')
    page.route("**/apply/view.php*", lambda r: r.fulfill(content_type="text/html", body=body[0]))
    try:
        with pytest.raises(Blocked, match="约束条款"):
            ApplicantPro()._statement(page, ctx)
        assert said in next((tmp_path / "debug").glob("terms-*.txt")).read_text()
        monkeypatch.setattr(answers, "_entries", lambda: [entry])
        ApplicantPro()._statement(page, ctx)
        body[0] += "<p>I hereby waive any and all claims against Acme.</p>"
        with pytest.raises(Blocked, match="waive any and all claims"):
            ApplicantPro()._statement(page, ctx)
    finally:
        page.unroute("**/apply/view.php*")


def test_applicantpro_nobody_is_made_up_as_a_reference(page):
    """"Reference #1", then a bare "Name:" and "Phone Number:" got the applicant's own, three times."""
    box = lambda n, what, need="": f'<label for="{what}_{n}">{what.title()}:</label><input id="{what}_{n}" name="{what}" data-question-title="Reference {what.title()}" class="{need}">'  # noqa: E731
    a = ApplicantPro()
    snap = at(page, a, HERE, wizard("<h1>References (Optional)</h1><form>" + "".join(f"<h2>Reference #{n}</h2>" + box(n, "name") + box(n, "phone") for n in (1, 2)) + "</form>", "references"))
    assert [f["label"] for f in snap.fields] == ["Reference 1 — Name", "Reference 1 — Phone", "Reference 2 — Name", "Reference 2 — Phone"]
    assert not [f for f in snap.fields if a.relevant(f)]
    snap = at(page, a, HERE, wizard("<form>" + box(1, "name", "required") + "</form>", "references"))
    assert [f["label"] for f in snap.fields if a.relevant(f)] == ["Reference 1 — Name"]  # insisted on: the program says it can't


OWN = {"name_1": "Alex Rivera", "company_1": "Acme Cloud", "phone_1": "(555) 010-0199", "name_2": "Dana Whitfield", "phone_2": "(555) 010-0123",
       "name_3": "Al Rivera", "phone_3": "555.010.0199", "email_3": "Alex.Rivera@example.com"}


@pytest.fixture
def references(page):
    """The references step as the site keeps it: each box is saved when it loses the focus, and "Next" saves nothing."""
    kept, box = {}, lambda k, v: f'<input id="{k}" name="{k[:-2]}" type="text" data-question-title="Reference {k[:-2].title()}" value="{v}" onblur="fetch(\'/set?k={k}&v=\' + encodeURIComponent(this.value))">'

    def saved(route):
        asked = parse_qs(urlsplit(route.request.url).query, keep_blank_values=True)
        if not kept.get("refuses"):
            kept[asked["k"][0]] = asked["v"][0]
        route.fulfill(body="")

    def step():
        return "<h1>References (Optional)</h1><form>" + "".join(box(k, v) for k, v in kept.items() if k != "refuses") + "</form>"

    page.route("**/set?*", saved)
    page.route("**/apply/view.php*", lambda r: r.fulfill(content_type="text/html", body=step() if "f=references" in r.request.url else ""))
    yield kept, step
    page.unroute("**/apply/view.php*")
    page.unroute("**/set?*")


def on_references(body, go=""):
    return WIZARD.replace('<a class="step"', '<a class="step current" data-file="references">References</a><a class="step"').format(a="", b="", body=body, go=go, next="Proceed to Next Step")


def test_applicantpro_a_draft_that_names_the_applicant_is_emptied(page, references):
    """An earlier run had written the applicant in as all three references. The site kept that, and as
    the boxes may stay empty nobody looked at them again."""
    (kept, step), ctx = references, SimpleNamespace(row={"company": "Acme"}, profile=config.profile(), seen=[{"label": "First Name"}], qa=[], binds=[])
    kept.update(OWN)
    a = ApplicantPro()
    snap = at(page, a, HERE, on_references(step(), "document.querySelector('[data-file=references]').className='step';document.querySelector('[data-file=submit]').className='step current'"))
    assert "申请人自己（5 格）" in a.check_before_submit(page, ctx)[0]
    assert a.handle_auth(page, snap, ctx) and a._step(page) == "references"  # read again with the boxes empty
    assert kept == {**dict.fromkeys(OWN, ""), "name_2": OWN["name_2"], "phone_2": OWN["phone_2"]}  # nothing of somebody else's
    assert a.check_before_submit(page, ctx) == []
    assert a.handle_auth(page, forms.snapshot(page, a.root), ctx) and a._step(page) == "submit"


def test_applicantpro_is_not_sent_while_the_site_still_names_the_applicant(page, references):
    (kept, step), ctx = references, SimpleNamespace(row={"company": "Acme"}, profile=config.profile(), seen=[{"label": "First Name"}], qa=[], binds=[])
    kept.update({**OWN, "refuses": True})
    a = ApplicantPro()
    at(page, a, HERE, on_references(step()))
    assert a._own_reference(page, ctx) and not a._own_reference(page, ctx)
    assert "推荐人那一栏填的是申请人自己" in a.check_before_submit(page, ctx)[0]
    page.route("**/apply/view.php*", lambda r: r.fulfill(status=500, body=""))
    assert "没有读到" in a.check_before_submit(page, ctx)[0]


def test_applicantpro_who_is_the_applicant():
    me = config.profile()
    assert all(ats_applicantpro.is_own(v, me) for v in ("Alex Rivera", "Rivera, Alex", "AL RIVERA", "Alex M. Rivera", "+1 555 010 0199", "5550100199", "alex.rivera@example.com"))
    assert not any(ats_applicantpro.is_own(v, me) for v in ("", " ", "Maria Rivera", "Alex Stone", "Alexandra Riverason", "(555) 010-0123", "0199", "dana@example.com", "3"))


def test_applicantpro_a_choice_about_a_reference_keeps_its_own_words(page):
    """The question's name went over "Yes" and "No" as well."""
    a = ApplicantPro()
    snap = at(page, a, HERE, on_references("""<form><fieldset><legend>May we contact them?</legend>
      <label for="c_1">Yes</label><input type="radio" id="c_1" name="contact" value="1" data-question-title="Reference Contact">
      <label for="c_2">No</label><input type="radio" id="c_2" name="contact" value="0" data-question-title="Reference Contact"></fieldset></form>"""))
    assert [f["options"] for f in snap.fields if f["kind"] == "radio"] == [["Yes", "No"]]


def test_the_two_names_keep_separate_accounts():
    keys = {ats_applicantpro.site(u).key for u in ("https://a.applicantpro.com/account/", "https://b.applicantpro.com/account/", "https://a.isolvedhire.com/account/")}
    assert keys == {"applicantpro", "isolvedhire"}
    assert ats_clearcompany.site("https://acme.clearcompany.com/careers").key == "clearcompany:acme"  # every employer its own
