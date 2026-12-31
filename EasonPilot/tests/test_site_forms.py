"""Forms of employers' own sites and of Dayforce, Paylocity, Jobvite, Avature ..., as small local pages. No network."""
import contextlib
import sqlite3
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import adapters, answers, forms, runner
from jobagent.apply.adapters import Adapter, Blocked, Dayforce, Failed

URL = "https://jobs.example.test/1"
FORM = "<form><label>First name*<input id=a required></label><label>Email*<input id=b required></label></form>"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def site(browser, monkeypatch):
    """page for {path: html}; every other address is an empty page."""
    monkeypatch.setattr(adapters, "settle", lambda page, ms=0: page.wait_for_timeout(120))
    ctx = browser.new_context()

    def serve(pages):
        pages = {"/1": pages} if isinstance(pages, str) else pages
        ctx.route("**/*", lambda r: r.fulfill(
            content_type="text/html; charset=utf-8", body=pages.get(r.request.url.split("example.test")[-1].split("?")[0], "<body></body>")))
        page = ctx.new_page()
        page.goto(URL)
        return page
    yield serve
    ctx.close()


def job(**kw):
    kw = {"profile": config.profile(), "qa": [], "resume_pdf": None, "headed": False, "row": {"company": "Acme"}} | kw
    return SimpleNamespace(**kw)


def fields(page, root=None):
    return forms.snapshot(page, root).fields


def labels(page):
    return [f["label"] for f in fields(page)]


# ---------------------------------------------------------------- getting from the posting to the form

@pytest.mark.parametrize("posting", [
    "<input placeholder=Search><button>Search</button><a href=/form>Apply now »</a>",
    "<a href=/form>Apply Now <i>arrow_forward</i></a>",
    "<button onclick=\"menu.hidden=false\">Apply</button><div id=menu hidden><a href=/form>Apply manually</a></div>",
    "<a href=/form target=_blank>Apply for this job</a>",
    "<a href='/search/?createNewAlert=false&q=' target=_blank>Apply Now</a><a href=/form>Apply now »</a>",
    "<x-button role=button onclick=\"location='/form'\">Apply</x-button>",
    "<div class='tour-step' id=t>Welcome <button onclick=t.remove()>Close</button><button>Next</button></div>"
    "<button onclick=\"document.getElementById('t')||(location='/form')\">Apply</button>",
], ids=["search-box", "arrow", "menu", "new-tab", "menu-search", "custom-button", "tour"])
def test_the_form_is_reached_from_the_posting(site, posting):
    page = site({"/1": posting, "/form": FORM})
    Adapter().open(page, {"url": URL}, job(), forms.snapshot)
    assert labels(page) == ["First name", "Email"] and len(page.context.pages) == 1


HOME = "<h2>Join Our Talent Network</h2><label>E-mail Address*<input id=e></label><button>Sign Up</button><button>Next</button>"  # An employer


def test_an_apply_link_that_leads_home_is_pressed_again_on_the_posting(site, monkeypatch):
    """An employer: now and then the first press does nothing, and its link opened directly leads to the careers home page."""
    page = site({"/1": "<a href=/go onclick=\"event.preventDefault(); if (sessionStorage.n) location='/form'; sessionStorage.n = 1\">Apply now »</a>",
                 "/form": FORM, "/": HOME})
    real, goto = page.wait_for_timeout, page.goto
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: real(min(ms, 50)))
    monkeypatch.setattr(page, "goto", lambda url, **kw: goto(url.replace("/go", "/"), **kw))  # what its server answers
    Adapter().open(page, {"url": URL}, job(), forms.snapshot)
    assert labels(page) == ["First name", "Email"]


def test_the_careers_home_page_is_not_filled(site, monkeypatch, tmp_path):
    page = site({"/1": "<script>location.replace('/')</script>", "/": HOME})
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: None)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_fill_step", lambda *a: pytest.fail("filled the home page"))
    row = {"id": "x1", "company": "Acme", "title": "Intern", "ats": "other", "url": URL, "resume": "SDE", "jd": ""}
    ctx = runner.ApplyContext(llm=None, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path)
    out = runner.apply_job(SimpleNamespace(new_page=lambda: page), row, ctx)
    assert out.status == "failed" and "首页" in out.reason


@pytest.mark.parametrize("said, sent, looks", [
    ("Page.evaluate: Execution context was destroyed, most likely because of a navigation", False, 2),
    ("Page.evaluate: Execution context was destroyed, most likely because of a navigation", True, 1),
    ("Locator.click: Element is not attached to the DOM", False, 1)])
def test_a_page_that_changes_while_it_is_read_is_read_again(site, monkeypatch, tmp_path, said, sent, looks):
    """An employer answers "Continue" late: the next page came while this one was being read again, and the job was given up."""
    page, seen = site({"/1": FORM}), []

    def fill(page, adapter, snap, row, ctx, *rest):
        seen.append(1)
        ctx.submit_clicked = sent
        raise Failed("second look") if len(seen) > 1 else PlaywrightError(said)
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: None)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_fill_step", fill)
    row = {"id": "x1", "company": "Acme", "title": "Intern", "ats": "other", "url": URL, "resume": "SDE", "jd": ""}
    ctx = runner.ApplyContext(llm=None, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path)
    out = runner.apply_job(SimpleNamespace(new_page=lambda: page), row, ctx)
    assert len(seen) == looks and ("second look" in out.reason) is (looks == 2)


def test_a_next_that_sent_the_application_is_not_a_missing_form(site, monkeypatch, tmp_path):
    """Then the job went down as "no form found" and would have been applied to once more."""
    thanks = "<h1>Thank you for applying</h1><p>Your application has been submitted.</p>"
    steps = "<form onsubmit='return false'><label>First name*<input id=a required></label><label>Email*<input id=b required></label>" \
            "<button type=button onclick=\"location='/2'\">Continue</button></form>"

    def run(pages):
        page = site(pages)
        real = page.wait_for_timeout
        monkeypatch.setattr(page, "wait_for_timeout", lambda ms: real(min(ms, 20)))
        ctx = runner.ApplyContext(llm=None, profile=config.profile(), mode="submit", mailbox=None, credentials=None, shots_dir=tmp_path)
        return runner.apply_job(SimpleNamespace(new_page=lambda: page), {"id": "x1", "company": "Acme", "title": "Intern", "ats": "other", "url": URL, "resume": "SDE", "jd": "", "category": ""}, ctx)

    def fill(page, *rest):
        page.fill("#a", "Alex")
        page.fill("#b", "alex@example.com")
        return False
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_fill_step", fill)
    monkeypatch.setattr(runner, "_until_form", lambda *a, **k: None)
    out = run({"/1": steps, "/2": thanks})
    assert out.status == "unconfirmed" and "邮箱" in out.reason, out.reason
    for under in ("<form><label>Get job alerts, your email<input type=email></label><button type=button>Subscribe</button></form>", "<button onclick=\"location='/home'\">Continue</button>",
                  "<form><label>Email<input type=email></label><label>Password<input type=password></label><button type=button>Create account</button></form>"):
        out = run({"/1": steps, "/2": thanks + under, "/home": "<h1>Careers</h1>"})
        assert out.status == "unconfirmed" and "邮箱" in out.reason, (under, out.reason)
    polite = "<h1>Thank you for your interest in Acme</h1>"  # said over every step, or over the next one: that form is still to be filled
    for pages in ({"/1": polite + steps, "/2": polite + "<p>Wait</p>"}, {"/1": steps, "/2": polite + steps.replace("/2", "/3"), "/3": "<h1>Oops</h1>"}):
        assert run(pages).status in ("failed", "blocked")
    out = run({"/1": thanks})  # nothing was filled or left: it is only a page without a form
    assert out.status in ("failed", "blocked") and "没有找到申请表" in out.reason, out.reason


def test_a_form_already_there_is_not_left(site):
    page = site({"/1": FORM + "<a href=/other>Apply</a>"})
    Adapter().open(page, {"url": URL}, job(), forms.snapshot)
    assert page.url == URL


def test_applying_without_an_account_is_preferred_to_signing_in(site):
    page = site({"/1": "<input type=password><button onclick=\"location='/form'\">Apply without an Account</button>", "/form": FORM})
    ctx = job()
    assert Adapter().handle_auth(page, forms.snapshot(page), ctx) and labels(page) == ["First name", "Email"]
    page = site({"/1": "<input type=password><button>Sign in</button>"})
    with pytest.raises(Blocked, match="登录"):
        Adapter().handle_auth(page, forms.snapshot(page), job())


# ---------------------------------------------------------------- what a question is called

def test_page_notes_and_status_bars_are_not_the_question(site):
    page = site("<div><p>Apply for this job * indicates a required field</p><div><div><input type=checkbox id=c></div></div></div>")
    assert labels(page) == [""]
    page = site("<div><p>This session will expire at 01:39 AM. Page 1 of 1</p><div><label><input type=checkbox> I accept</label></div></div>")
    assert labels(page) == ["I accept"]


def test_each_box_is_named_after_the_heading_right_above_it(site):
    page = site("<div><h2>Personal Details</h2><h3>Full Name</h3><input><h3>Email Address</h3><input></div>")
    assert labels(page) == ["Full Name", "Email Address"]


def test_a_file_the_site_kept_from_an_earlier_visit_is_there(site):
    """Breezy: the box itself is empty again, and its only caption is the name of the file."""
    page = site("<div><p>Resume_Alex_Rivera.pdf</p><input type=file required></div>")
    f, = forms.snapshot(page, None).fields
    assert f["value"] == "Resume_Alex_Rivera.pdf" and not forms.missing_required([f])
    page = site("<div><p>Upload your resume as .pdf</p><input type=file required></div><div><p>Resume (doc/pdf)</p><input type=file required></div><div><p>Resume: .doc,.pdf</p><input type=file required></div>")
    assert [f["value"] for f in forms.snapshot(page, None).fields] == ["", "", ""]
    page = site("".join(f"<div><p>{x}</p><input type=file required></div>" for x in ("Please name your file LastName_FirstName.pdf", "e.g. resume.pdf", "Download Consent-Form.pdf")))
    assert [f["value"] for f in forms.snapshot(page, None).fields] == ["", "", ""]


@pytest.mark.parametrize("said", ["Accepted types: .pdf, .doc, .docx", "Upload your resume in .doc or .pdf", "Resume PDF or .docx", "Attach file .pdf", "Consent Form.pdf", "Job Description.pdf", "Transcript.pdf",
                                  "Resume/CV.pdf", "Please name it Rivera.pdf", "e.g. LastName_FirstName.pdf", "Applicant Privacy Notice.pdf"])
@pytest.mark.parametrize("box", ["<label class=drop>{}<input type=file id=r required></label>", "<label for=r>{}</label><input type=file id=r required>"])
def test_words_that_end_in_pdf_are_no_file(site, box, said):  # noqa: F811
    """The label around the box was believed whatever it said, and the required upload was never made."""
    page = site(f"<form>{box.format(said)}</form>")
    assert fields(page)[0]["value"] == "" and forms.missing_required(forms.snapshot(page).fields)
    page.locator("#r").set_input_files({"name": "cv.pdf", "mimeType": "application/pdf", "buffer": b"x"})
    assert fields(page)[0]["value"] == "cv.pdf"


@pytest.mark.parametrize("said, name", [("Upload Resume * Resume_Alex_Rivera_SDE.pdf", "Resume_Alex_Rivera_SDE.pdf"), ("Resume_Alex_Rivera_SDE.docx", "Resume_Alex_Rivera_SDE.docx"),
                                        ("Attached: Alex_Rivera_Cover_Letter.pdf", "Alex_Rivera_Cover_Letter.pdf"), ("resume_alex_rivera_sde.pdf", "resume_alex_rivera_sde.pdf"),
                                        ("LincolnU grades 2026.pdf", "LincolnU grades 2026.pdf"), ("Somebody Else CV.pdf", "Somebody Else CV.pdf"), (".pdf", ""), ("Resume_Alex_Rivera_SDE.pdf (max 5 MB)", "")])
def test_a_file_that_is_there_is_known_by_its_name(monkeypatch, said, name):
    p = {**config.profile(), "resumes": {"SDE": {"pdf": "materials/Resume_Alex_Rivera_SDE.pdf", "docx": "materials/Resume_Alex_Rivera_SDE.docx"}}}
    monkeypatch.setattr(config, "profile", lambda: p)
    assert forms.file_there(said) == name


def test_one_full_name_over_two_boxes_is_two_questions(site):
    """Recruiterflow: only the words inside the boxes tell them apart, and each got the whole name."""
    page = site("<div><h3>Full Name *</h3><input placeholder='First name'><input placeholder='Last name'></div><div><h3>Full Name</h3><input placeholder='Jane Doe'></div>"
                "<div><h3>Emergency contact</h3><input placeholder='First name'></div>")
    assert labels(page) == ["First name", "Last name", "Full Name", "Emergency contact"]


def test_a_box_outside_the_page_is_not_a_question(site):
    assert labels(site("<label>City<input></label><div style='position:absolute;left:-9999px'><label>Trap<input></label></div>")) == ["City"]


def test_a_dropdowns_current_value_is_not_part_of_its_question(site):
    page = site("<label for=s><span>State</span><div aria-haspopup=listbox><div class=x-single-value>Select a state</div><input id=s "
                "aria-autocomplete=list></div></label><label for=c><span>Country</span><div aria-haspopup=listbox>"
                "<div class=x-single-value>United States</div><input id=c aria-autocomplete=list></div></label>"
                "<span id=l>Type</span><button id=b aria-haspopup=listbox aria-labelledby='l b'>Mobile</button>")
    assert [(f["label"], f["value"]) for f in fields(page)] == [("State", ""), ("Country", "United States"), ("Type", "Mobile")]


def test_upload_boxes_are_named_after_what_they_take(site):
    page = site("<button jv-add-attachment attachment-label=Resume aria-required=true>Add</button><button jv-add-attachment attachment-label='Cover Letter'>"
                "Add</button><div class=jv-add-attachment>File<input type=file></div><div class=jv-add-attachment>File<input type=file></div>"
                "<div><p>Attachment:</p><input type=file id=jobPostingApplication_files_resume></div>")
    assert [(f["label"], f["required"]) for f in fields(page)][:2] == [("Resume", True), ("Cover Letter", False)]
    assert labels(page)[2].startswith("Resume")


def test_the_newsletter_form_is_not_the_application(site):
    page = site("<form><label>Email<input></label></form>" + FORM)
    assert [f["label"] for f in fields(page, "#application-form, form")] == ["First name", "Email"]


def test_ordinary_boxes_marked_one_time_code_are_not_codes(site):
    page = site("<label>Phone<input autocomplete=one-time-code></label><label>Link to samples (e.g. GitHub, Code)"
                "<input autocomplete=one-time-code></label><label>Postal code<input autocomplete=one-time-code></label>"
                "<input autocomplete=one-time-code maxlength=1><label>Security code<input></label>")
    assert [bool(f.get("codeField")) for f in fields(page)] == [False, False, False, True, True]


# ---------------------------------------------------------------- dropdowns

COVERED = """<label for=s>State</label><div class=%s aria-owns=l style="position:relative;width:200px;height:30px" onclick="l.hidden=false">
<div class=x-single-value style="position:absolute;inset:0;z-index:2">Select a state</div><input id=s aria-autocomplete=list style="width:5px"></div>
<div id=l role=list hidden>%s</div>"""


@pytest.mark.parametrize("wrapper, row", [("'w' aria-haspopup=listbox", "<div id=x-select-row-%d role=listitem onclick=\"s.value='%s'\">%s</div>"),
                                          ("Select-control", "<div class=VirtualizedSelectOption id=v%d onclick=\"s.value='%s'\">%s</div>")])
def test_a_dropdown_whose_value_covers_its_box_opens(site, wrapper, row):
    page = site(COVERED % (wrapper, "".join(row % (i, v, v) for i, v in enumerate(["AL", "MO"]))))
    f = fields(page)[0]
    forms.load_dropdown_options(page, [f])
    assert f["options"] == ["AL", "MO"]
    page.evaluate("l.hidden = true")
    assert forms.fill_field(page, f, "MO", None) is None and page.input_value("#s") == "MO"


def test_flags_and_dialing_codes_are_not_typed_into_the_search():
    assert forms._search_terms("🇺🇸 +1 United States of America")[0] == "United States of America"
    assert forms._search_terms("Computer Science")[0] == "Computer Science"


def test_sources_are_picked_only_from_the_list_and_the_error_says_what_it_holds(monkeypatch):
    f = {"id": "f", "kind": "combobox", "label": "How did you hear about us?", "options": ["Internet", "Walk In"], "heard": ["Other"]}
    assert "Internet、Walk In" in forms._fill_combobox(None, f, "Other")


def test_the_employers_own_site_is_known_while_filling_too():
    """Workday and SuccessFactors show the second level of the list only once the first is picked."""
    f = {"id": "f", "kind": "combobox", "label": "How did you hear about this position?", "heard": ["Social Media", "Other"], "employer_site": ["Aramark", "https://career4.successfactors.com/1"]}
    pick = lambda texts, f=f: next((o for _, p in forms._own_picks(f, "Social Media") if (o := p(texts))), None)  # noqa: E731
    assert pick(["Referral", "Our Website"]) == "Our Website" and pick(["Our Website", "Social Media"]) == "Social Media"
    assert pick(["Referral", "Career Fair"]) is None and pick(["Our Website"], {**f, "employer_site": None}) is None


def test_a_companys_own_source_is_for_that_company_only(tmp_path, monkeypatch):
    (tmp_path / "answers.yaml").write_text("- {match: x, answer: y}\n- {match: hear, company: Phoenix Contact, heard_options: [Other Website], answer: z}\n")
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "profile", lambda: {"defaults": {"how_did_you_hear_options": ["Other", "RLI Website"]}})
    assert config.heard_options("Phoenix Contact Inc.") == ["Other Website"]
    assert config.heard_options("RLI") == ["Other", "RLI Website"] and config.heard_options("Lyft") == ["Other"]
    monkeypatch.setattr(config, "profile", lambda: {"defaults": {"how_did_you_hear_options": ["Social Media", "Company Website"]}})
    wants = config.heard_options("Thornton Tomasetti, Inc.")
    assert wants[:2] == ["Social Media", "Company Website"] and "Thornton Tomasetti Website" in wants
    assert [o for w in wants if (o := forms.heard_option(w, ["Thornton Tomasetti Website"]))] == ["Thornton Tomasetti Website"]
    assert not any(forms.heard_option(w, ["Handshake Website", "Acme Website"]) for w in wants)


# ---------------------------------------------------------------- Dayforce, Paylocity, Avature, Lever

DAYFORCE = """<div role=dialog id=sms style="position:fixed;inset:0;background:#fff;z-index:9"><h2>Short Message Service (SMS) Consent</h2>
<p>You consent to receive SMS messages in connection with your job application%s.</p>
<label><input type=radio name=r onclick="ph.hidden=true">I do not consent to receive SMS messages</label>
<label><input type=radio name=r onclick="ph.hidden=false">I consent to receive SMS messages</label>
<div id=ph hidden><label>Phone Number<input id=num></label></div>
<button onclick="if(ph.hidden||num.value){window.said=ph.hidden?'no':num.value;sms.remove()}">Save</button></div>
<form id=personalInfo><label>City<input></label><button type=button aria-label="Update Personal Information" onclick="this.remove()">Update</button></form>
<form id=reference-0><label>First Name*<input required></label><button type=reset aria-label="Cancel References record 1"
 onclick="this.form.remove()">Cancel</button></form>"""


def test_dayforce_texts_references_and_updates(site, monkeypatch):
    monkeypatch.setattr(answers, "extra_answers", lambda: (("consent to receive sms messages.*application", "Yes: about this application"),))
    page, a, ctx = site(DAYFORCE % ""), Dayforce(), job()
    assert isinstance(adapters.adapter_for("other", "https://jobs.dayforcehcm.com/en-US/x/jobs/1"), Dayforce)
    assert a.prepare(page, ctx) and page.evaluate("window.said") == config.profile()["contact"]["phone"]
    assert labels(page) == ["City"] and "I consent" in ctx.qa[0]["value"]  # nobody is invented as a reference
    a.save(page, ctx)
    assert not page.get_by_role("button", name="Update").count()


@pytest.mark.parametrize("wording, rule", [(" and for marketing", "Yes"), ("", "No")])
def test_dayforce_texts_are_declined_unless_the_applicant_agreed_to_just_that(site, monkeypatch, wording, rule):
    monkeypatch.setattr(answers, "extra_answers", lambda: (("consent to receive sms", rule),))
    page = site(DAYFORCE % wording)
    Dayforce().clear_way(page, job())
    assert page.evaluate("window.said") == "no"


POLICY = """<div role=dialog id=w style="position:fixed;inset:0;background:#fff;z-index:9"><h2>Privacy Policy</h2>
<h1>Job Applicant Privacy Policy</h1><h2>Cookies &amp; Similar Online Tracking Technologies</h2>
<p>We may collect the content of emails, text messages, or other communications. We use it for recruitment and marketing. %s</p>
<label><input type=checkbox style="opacity:0" test-id="client-privacy-policy-modal-agree-checkbox"
 onclick="ok.disabled=!this.checked"><span>I agree to the Privacy Statement%s</span></label>
<button type=button test-id="client-privacy-policy-modal-cancel-button" onclick="location='/posting'">Cancel</button>
<button type=submit id=ok disabled test-id="client-privacy-policy-modal-save-button" onclick="window.said='agreed';w.remove()">Save</button></div>
<form id=personalInfo><label>City<input></label></form>"""


def test_dayforce_agrees_to_the_applicant_privacy_policy_instead_of_closing_it_as_cookies(site):
    """Its chapter on cookies made it the cookie settings, and Cancel led back to the posting."""
    page, a, ctx = site(POLICY % ("", "")), Dayforce(), job()
    assert not adapters.close_cookie_window(page) and not a._answer_sms(page, ctx)
    assert a.prepare(page, ctx) and page.evaluate("window.said") == "agreed"
    assert labels(page) == ["City"] and ctx.qa[0]["label"] == "I agree to the Privacy Statement"
    assert not a.prepare(page, ctx)


@pytest.mark.parametrize("text, asks", [
    ("I hereby waive my right to a jury trial and release the company from all claims.", ""), ("", " and to receive marketing e-mails")])
def test_dayforce_leaves_a_policy_that_binds_or_advertises_to_the_person(site, text, asks):
    page = site(POLICY % (text, asks))
    with pytest.raises(Blocked):
        Dayforce().clear_way(page, job())
    assert page.evaluate("window.said") is None and page.locator("#w").count()


def test_a_filled_reference_is_kept(site):
    page = site(DAYFORCE.partition("<form id=personalInfo>")[1] + "</form><form id=reference-0><input value=Ann><button>Cancel</button></form>")
    assert not Dayforce()._fold_references(page) and page.locator("#reference-0").count()


@pytest.mark.parametrize("needed", [True, False])
def test_paylocity_says_on_its_first_page_that_it_wants_a_reference(site, needed):
    """Naples Soap, Prolific, Heatherwood: "Reference 1" three steps on is a bare "Name", which got the applicant's own."""
    where = "https://recruiting.paylocity.com/Recruiting/Jobs/Apply/1"
    page = site({where: "<script>window.pageData = {customJobApplication: {referencesRequired: %s}}</script>%s" % (str(needed).lower(), FORM)})
    page.goto(where)
    assert not Adapter().prepare(page, job(profile={"references": [{"name": "Ann Lee"}]}))
    if needed:
        with pytest.raises(Blocked, match="推荐人.*请手动投"):
            Adapter().prepare(page, job())
    else:
        assert not Adapter().prepare(page, job())


def test_a_dialog_asking_for_the_resume_first_gets_it(site, tmp_path):
    pdf = tmp_path / "Resume.pdf"
    pdf.write_bytes(b"%PDF")
    page = site("<div role=dialog id=d>Apply with resume<input type=file onchange=d.remove() hidden><button>Upload Resume</button></div>" + FORM)
    ctx = job(resume_pdf=pdf)
    assert Adapter().prepare(page, ctx) and not page.locator("#d").count() and ctx.qa[0]["value"] == "resume"
    assert not Adapter().prepare(page, ctx)


def test_avature_needs_the_button_not_just_the_file(site, tmp_path):
    pdf = tmp_path / "Resume.pdf"
    pdf.write_bytes(b"%PDF")
    page = site({"/1": "<button onclick=resumeFile.click()>From Device</button><form id=manualRegisterMethodsForm><input id=resumeFile type=file "
                 "style='display:none' onchange=\"uploadFileResume.style.display='block'\"><button id=uploadFileResume type=button "
                 "style='display:none' onclick=\"location='/form'\">Continue</button></form>", "/form": FORM})
    assert Adapter().prepare(page, job(resume_pdf=pdf)) and labels(page) == ["First name", "Email"]


@pytest.mark.parametrize("end, left", [("2026-08", ""), ("Present", "Acme Cloud")])
def test_lever_drops_a_past_employer_from_current_company(site, monkeypatch, end, left):
    from jobagent import resume
    monkeypatch.setattr(resume, "structured", lambda kind: {"experience": [{"company": "Acme Cloud", "end": end}]})
    page = site("<form><label>Current company<input id=o value='Acme Cloud'></label></form>")
    adapters.Lever()._clear_past_employer(page, forms.snapshot(page), job(row={"resume": "SDE"}))
    assert page.input_value("#o") == left


def test_event_questions_are_not_school_boxes():
    assert not forms.asks_school("Which Celonis campus event or university career fair did you attend?") and forms.asks_school("University")


# ---------------------------------------------------------------- transcripts, second links

def test_the_transcript_asked_for_is_the_one_sent():
    assert answers.transcript_kind("Undergraduate transcript") == "transcript_bachelor"
    p = {**config.profile(), "transcripts": {}}
    assert runner.resolve_file(p, None, "transcript_bachelor", "") is None  # the graduate one is never sent in its place


def test_a_job_applied_to_through_another_link_is_not_applied_to_again(tmp_path):
    from jobagent import rules
    db, url = tmp_path / "jobs.db", "https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/NY/Intern_R1"
    with contextlib.closing(sqlite3.connect(db)) as c, c:
        c.execute("CREATE TABLE jobs (id, stage)")
        c.execute("INSERT INTO jobs VALUES (?, 'applied')", (rules.job_id(url),))
    assert runner._applied_through(db, url, "other") == rules.job_id(url)
    assert runner._applied_through(db, url, rules.job_id(url)) == "" and runner._applied_through(db, url + "2", "other") == ""


# ---------------------------------------------------------------- "are you human": only a person answers

BOX = ("<form><input><input><input><iframe src='https://www.google.com/recaptcha/api2/anchor' width=300 height=78></iframe>"
       "<textarea name=g-recaptcha-response style='display:none'></textarea></form>")


def test_the_box_in_a_form_waits_for_the_person(site, monkeypatch):
    page, ctx = site(BOX), job()
    snap = forms.snapshot(page)
    assert snap.captcha_box == "open"
    with pytest.raises(Blocked, match="只能你本人点"):
        runner._person_ticks_box(page, Adapter(), ctx, lambda tag: None)
    called = []
    monkeypatch.setattr(runner, "_call_person", lambda page, what: called.append(what) or page.evaluate(
        "document.querySelector('textarea').value = 'ok'"))
    ctx.headed = True
    runner._person_ticks_box(page, Adapter(), ctx, lambda tag: None)
    assert called and forms.snapshot(page).captcha_box == "done"


def adapters_walled():
    from jobagent.apply.adapters import Walled  # the whole system rests then, like after a check that nobody saw
    return Walled


CHECK = "<title>Just a moment...</title><p>Verify you are human</p>"


def test_a_whole_page_check_is_passed_by_the_person_only(site, monkeypatch):
    page, ctx, shots = site({"/1": CHECK, "/posting": "<a href=/form>Apply</a>", "/form": FORM}), job(person_checks=0), []
    with pytest.raises(Blocked, match="本人过一次验证"):
        runner._person_passes_check(page, Adapter(), ctx, shots.append)
    monkeypatch.setattr(runner, "_call_person", lambda page, what: page.goto("https://jobs.example.test/posting"))
    ctx.headed = True
    runner._person_passes_check(page, Adapter(), ctx, shots.append)
    assert labels(page) == ["First name", "Email"] and shots == ["captcha"]
    with pytest.raises(adapters_walled(), match="还是不让进"):  # asked again right away: no second round
        runner._person_passes_check(page, Adapter(), ctx, shots.append)


def test_workday_goes_on_from_the_job_page_once_the_person_has_passed_its_check(site, monkeypatch):
    """Let's crack Workday. wd1, wd3 and wd5 sites open with "Verify you are human"; with a window
    open the program used to stop there instead of waiting for the person, and after the check it didn't press Apply."""
    from jobagent.apply.adapters import Walled, Workday
    posting = "<a data-automation-id=adventureButton href=/form>Apply</a>"
    page, ctx, row = site({"/1": CHECK, "/posting": posting, "/form": FORM}), job(person_checks=0), {"url": URL, "company": "Acme", "title": "Intern", "ats": "workday"}
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: None)
    with pytest.raises(Walled):
        Workday().open(page, row, ctx, forms.snapshot)  # nobody is watching: stop
    ctx.headed = True
    Workday().open(page, row, ctx, forms.snapshot)
    monkeypatch.setattr(runner, "_call_person", lambda page, what: page.goto("https://jobs.example.test/posting"))
    ctx.row = row
    runner._person_passes_check(page, Workday(), ctx, lambda tag: None)
    assert labels(page) == ["First name", "Email"]


def test_nobody_is_called_when_the_site_refuses_or_when_time_runs_out(site, monkeypatch):
    called = []
    monkeypatch.setattr(runner, "_call_person", lambda page, what: called.append(what))
    with pytest.raises(Blocked, match="拒绝访问"):
        runner._person_passes_check(site("<h1>Access Denied</h1>"), Adapter(), job(headed=True, person_checks=0), lambda tag: None)
    assert not called
    monkeypatch.setattr(runner, "PERSON_WAIT", 1)
    with pytest.raises(adapters_walled(), match="没有过真人验证"):
        runner._person_passes_check(site(CHECK), Adapter(), job(headed=True, person_checks=0), lambda tag: None)


@pytest.mark.parametrize("body, reason", [
    ("<title>403 Forbidden</title><h1>403 Forbidden</h1>", "网站拒绝访问"),  # An employer's own site
    ("<h1>Access Denied</h1><p>You don't have permission.</p>", "网站拒绝访问"),
    ("<h1>404 Not Found</h1><p>This page has moved.</p>", "页面上没有找到申请表"),
    ("<h1>Our team</h1><p>Room 4031, call 403-555-0100 or (403) 555-0101.</p>", "页面上没有找到申请表"),
])
def test_a_refusal_is_not_reported_as_a_missing_form(site, monkeypatch, tmp_path, body, reason):
    page = site(body)
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: None)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    row = {"id": "x1", "company": "Acme", "title": "Intern", "ats": "other", "url": URL, "resume": "SDE", "jd": ""}
    ctx = runner.ApplyContext(llm=None, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path)
    out = runner.apply_job(SimpleNamespace(new_page=lambda: page), row, ctx)
    assert out.status == "blocked" and out.reason.startswith(reason) and "手动投" in out.reason


def test_a_school_the_list_lacks_is_recorded_as_what_was_picked(site):
    """An employer: the box finds schools by typing; the record said the school, the page NOT LISTED."""
    page = site("""<label id=l>School</label><input id=s role=combobox aria-labelledby=l aria-autocomplete=list aria-controls=o aria-expanded=false>
<div id=o role=listbox></div><script>
const all = ['Harvard University', 'Brotherhood University', 'NOT LISTED / NOT ON THIS LIST'];
s.oninput = () => setTimeout(() => { o.innerHTML = ''; for (const t of all) if (s.value && t.toLowerCase().includes(s.value.toLowerCase())) {
  const d = document.createElement('div'); d.setAttribute('role', 'option'); d.textContent = t; d.onclick = () => { s.value = t; o.innerHTML = '' }; o.append(d) } }, 50);
</script>""")
    f = next(f for f in fields(page) if f["label"] == "School")
    assert forms.fill_field(page, f, "Nanjing University", lambda v: None) is None
    assert page.input_value("#s") == f["picked"] == "NOT LISTED / NOT ON THIS LIST"
    f = next(f for f in fields(page) if f["label"] == "School")
    assert forms.fill_field(page, f, "Harvard University", lambda v: None) is None
    assert page.input_value("#s") == "Harvard University" and "picked" not in f


@pytest.mark.parametrize("shown, value", [("Choose not to disclose", "Choose not to disclose"), ("Choose one", ""), ("Select...", ""), ("Male", "Male")])
def test_choose_not_to_disclose_is_an_answer(site, shown, value):
    """An employer: the picked option read as the box's own "Choose …", so the form looked unfinished."""
    page = site(f"""<div class="select__container"><label for=g>Gender</label><div class="select__control"><div class="select__value-container">
<div class="select__single-value">{shown}</div><input class="select__input" id=g role=combobox aria-autocomplete=list></div></div></div>""")
    assert fields(page)[0]["value"] == value


def test_a_language_listed_twice_goes_once(site, monkeypatch):
    """"Duplicate language entries are not allowed." after its own reading of the resume left a third row."""
    from jobagent.apply.adapters import Workday
    row = lambda n, name: (f'<div role=group><div><h4>Language {n}</h4><button onclick="this.closest(\'[role=group]\').remove()">Delete</button></div>'  # noqa: E731
                           f'<div><label>Language*</label><button aria-haspopup="listbox">{name}</button></div>'
                           '<div><label>Overall*</label><button aria-haspopup="listbox">Native or Bilingual Proficiency</button></div></div>')
    page = site("<h2>My Experience</h2><section><h3>Websites</h3><div role=group><h4>Websites 1</h4><button>Delete</button></div></section><section><h3>Languages</h3>"
                + row(1, "Chinese") + row(2, "English") + row(3, "English") + row(4, "Select One") + row(5, "Select One") + "</section>")
    monkeypatch.setattr(adapters, "resume_targets", lambda ctx: {"work": 0, "edu": 0})
    monkeypatch.setattr(Workday, "_remove_old_resumes", lambda self, page, ctx: False)
    ctx, left = SimpleNamespace(row={"resume": "DS", "id": "1"}, qa=[], profile={}), lambda: page.locator("h4").all_inner_texts()
    assert Workday().prepare(page, ctx) and left() == ["Websites 1", "Language 1", "Language 2", "Language 4", "Language 5"]
    assert not Workday().prepare(page, ctx)


@pytest.mark.parametrize("country", ["USA", "U.S.A.", "US - United States", "United States of America (the)", "United States"])
def test_the_islands_are_not_the_country(country):
    """IBM's list begins its United States with the Minor Outlying Islands."""
    islands = ["United States Minor Outlying Islands", "United States Virgin Islands", "U.S. Virgin Islands"]
    assert forms.best_option("United States", ["Uganda", *islands, country, "Uruguay"]) == country
    assert forms.best_option("United States", ["Uganda", *islands]) is None, "a list still loading: nothing yet"
    assert forms.best_option("U.S. Virgin Islands", ["Uganda", *islands, country]) == islands[2]


def test_thanks_under_the_questions_is_no_success(site):
    """Oil-Dri: "Thank you for your application!" stands under each page of its questions."""
    thanks, buttons = "<p>Thank you for your application!</p>", "<button>Cancel</button><button>Previous</button><button>{}</button>"
    for last in ("Next", "Submit"):
        assert not Dayforce().is_success(forms.snapshot(site(FORM + thanks + buttons.format(last)), None))
    assert Dayforce().is_success(forms.snapshot(site(thanks + "<button>Search Jobs</button><a href=#>Sign In</a>"), None))


def test_two_languages_of_one_level_both_stay(site):
    """Only the list called "Language" names the entry, and only a Delete that is surely its own is pressed."""
    drop = """<button onclick="this.closest('[data-n]').remove()">Delete</button>"""
    level = '<div><label>Overall*</label><button aria-haspopup="listbox">Native</button></div>'
    listed = '<div><label>Language*</label><button aria-haspopup="listbox">{}</button></div>'
    typed = '<div><label>Language*</label><input role=combobox value={}></div>'
    for one in (f"<div role=group data-n><div><h4>Language {{n}}</h4>{drop}</div>{level}{listed}</div>",  # the level stands first
                f"<div role=group data-n><div><h4>Language {{n}}</h4>{drop}</div>{typed}{level}</div>",
                f"<h4>Language {{n}}</h4><span data-n>{drop}</span>{listed}{level}"):  # no box around an entry
        page = site("<h3>Languages</h3>" + "".join(one.replace("{n}", str(n)).replace("{}", name) for n, name in ((1, "Chinese"), (2, "English"))))
        assert page.evaluate(adapters._LANGUAGE_TWICE_JS) == 0 and page.get_by_role("button", name="Delete").count() == 2


def test_an_island_state_is_no_island_of_the_united_states():
    assert forms.best_option("Rhode Island", ["US - Missouri", "US - Rhode Island"]) == "US - Rhode Island"
    assert forms.best_option("New York", ["US - Austin", "US - Long Island, New York"]) == "US - Long Island, New York"
    assert forms.best_option("Virgin Islands (U.S.)", ["Virgin Islands, British", "U.S. Virgin Islands"]) == "U.S. Virgin Islands"


LINGERING = """<style>ul { position: absolute; left: 400px; margin: 0; list-style: none } .row { height: 60px }</style>
<script>
  // Eightfold: a list that was shut is drawn for another 0.2 s (here 0.4, for a busy computer), and the next one comes only after that
  function box(e, words) {
    const id = e.getAttribute('aria-controls'), old = document.getElementById(id);
    if (e.getAttribute('aria-expanded') === 'true' || old) return;
    setTimeout(() => { e.setAttribute('aria-expanded', 'true'); document.querySelectorAll('ul').forEach((u) => u.remove());
      const ul = document.createElement('ul'); ul.id = id; ul.setAttribute('role', 'listbox'); ul.innerHTML = words.map((w) => `<li role=option>${w}</li>`).join('');
      e.after(ul); }, 400);
  }
  addEventListener('keydown', (k) => { if (k.key !== 'Escape') return;
    for (const ul of document.querySelectorAll('ul')) { setTimeout(() => ul.previousElementSibling?.setAttribute('aria-expanded', 'false'), 20); setTimeout(() => ul.remove(), 400); } });
</script>""" + "".join(f"""<div class=row><label id=l{n}>{ask}*</label><br><input role=combobox aria-labelledby=l{n} aria-expanded=false aria-controls=list-{n}
  aria-required=true readonly onclick='box(this, {words})'></div>""" for n, (ask, words) in enumerate([
    ("Willing to be screened?", '["Yes", "No"]'), ("Sex", '["Male", "Female", "I do not wish to self-identify"]'), ("Clearance", '["None", "Secret"]'), ("Education", '["Bachelor", "Master"]')]))


def test_a_list_still_fading_out_is_not_the_next_ones(site):
    """Lockheed on Eightfold: "Sex" was read as "Yes / No", and every third box couldn't be opened at all."""
    page = site(LINGERING)
    fields = forms.snapshot(page, None).fields
    forms.load_dropdown_options(page, fields)
    assert [f.get("options") for f in fields] == [["Yes", "No"], ["Male", "Female", "I do not wish to self-identify"], ["None", "Secret"], ["Bachelor", "Master"]]
