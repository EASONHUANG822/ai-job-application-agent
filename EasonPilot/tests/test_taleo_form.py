"""Taleo Enterprise's application pages, as small local pages with the site's own markup. No network."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import accounts, answers, ats_taleo, ats_taleo_form, forms, resume_fill
from jobagent.apply.adapters import Blocked
from jobagent.apply.ats_taleo import Taleo

URL = "https://acme.taleo.net/careersection/2/jobdetail.ftl?job=1"
STAR = '<img alt="" class="%s">'
SAID = '<span class="hidden-audible">. </span><span class="hidden-audible">Required</span>'


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
        yield pg
        b.close()


def at(page, body, adapter=None):
    page.goto(URL)
    page.set_content(body)
    a = adapter or Taleo()
    a.tidy(page)
    return a, forms.snapshot(page, a.root)


def named(snap, words):
    return next(f for f in snap.fields if words in f["label"])


def test_a_red_star_is_all_that_says_required(page):
    _, snap = at(page, f"""<label for="a">{STAR % 'mandatory-img'}First Name{SAID}</label><input id="a" type="text">
      <label for="b">Middle Name</label><input id="b" type="text">
      <fieldset><legend><span>{STAR % 'mandatory-img'}Place of Residence</span></legend><label for="c">Country</label><select id="c"><option value="-1000">Not Specified</option><option>United States</option></select></fieldset>
      <fieldset><legend><span>{STAR % 'mandatory-img'}Have you ever been licensed?{SAID}</span></legend>
        <span><label><input type="radio" name="r" value="" checked> Not Specified</label></span><span><label><input type="radio" name="r" value="1"> Yes</label></span>
        <span><label><input type="radio" name="r" value="2"> No</label></span></fieldset>""")
    first, middle, country, licensed = (named(snap, x) for x in ("First Name", "Middle Name", "Country", "licensed"))
    assert first["label"] == "First Name" and first["required"] and not middle["required"] and country["required"] and licensed["required"]
    assert not country["value"] and country["options"] == ["United States"]
    assert answers._nothing_picked(licensed, licensed["value"])  # "Not Specified" stands there from the start: no answer


def test_no_selection_is_no_no(page):
    """HDR: "No Selection" stood in twelve lists, passed for "No", and the site sent the page back."""
    _, snap = at(page, """<label for="q">Are you the relative of a government official?</label><select id="q"><option value="">No Selection</option><option>No</option><option>Yes</option></select>""")
    f = named(snap, "relative")
    assert not f["value"] and f["options"] == ["No", "Yes"]


SOURCE = """<div>Source Tracking</div><label for="x-recruitmentSourceType">%sSource Type</label><select id="x-recruitmentSourceType">
  <option value="">Select One...</option><option>Career Fair</option>%s<option%s>Social Media</option></select>
  <label for="recruitmentSourceDP">Social Media</label><select id="recruitmentSourceDP"><option value="">Select One...</option><option>Facebook</option><option>LinkedIn</option></select>"""


@pytest.mark.parametrize("own, offered", [("<option>Acme Web Site</option>", False), ("", True)])
def test_the_source_is_the_employers_site_when_the_list_has_it(page, own, offered):
    """"Social Media" opens a list of Facebook, LinkedIn and Twitter, none of them the applicant's; an earlier visit's pick doesn't stay either."""
    _, snap = at(page, SOURCE % (STAR % "requiredimg", own, " selected"))
    f = next(f for f in snap.fields if f["label"].endswith("Source Type"))
    assert f["label"] == "How did you hear about this job? — Source Type" and f["required"]
    assert ("Social Media" in f["options"]) == offered and f["value"] == ("Social Media" if offered else "")


def test_the_level_beside_a_school_is_that_schools(page):
    row = lambda n: "".join(f'<label for="x-csef-efi-{n}-frm-dv_cs_education_{i}">{said}</label>' + (  # noqa: E731
        f'<select id="x-csef-efi-{n}-frm-dv_cs_education_{i}"><option>Not Specified</option><option>Bachelor\'s Degree</option><option>Master\'s Degree</option></select>'
        if i == "StudyLevel" else f'<input type="text" id="x-csef-efi-{n}-frm-dv_cs_education_{i}">')
        for i, said in (("Institution", "Institution"), ("Program", "Major"), ("StudyLevel", "Education Level"), ("gpa", "GPA")))
    _, snap = at(page, row(0) + row(1))
    assert [f["label"] for f in snap.fields] == [f"Education {n} — {x}" for n in (1, 2) for x in ("School or University", "Field of Study", "Degree", "GPA")]
    school = lambda name, level: {"school": name, "level": level, "degree": "", "field": "Physics", "start": "2023-09", "end": "2025-05"}  # noqa: E731
    got = resume_fill.resolve(snap.fields, {"education": [school("Riverton University", "master"), school("Lakeside University", "bachelor")], "experience": []})
    levels = [got[f["id"]] for f in snap.fields if f["label"].endswith("Degree")]
    assert levels == ["Master's Degree", "Bachelor's Degree"]


ERROR = '<div class="message-error" role="alert">The value in the field "%s" exceeds the maximum length allowed (25).</div>'


@pytest.mark.parametrize("must", [False, True])
def test_a_text_the_site_finds_too_long(page, must):
    label = "Other education/training/skills"
    body = ERROR % label + f'<label for="t">{STAR % "mandatory-img" if must else ""}{label}</label><textarea id="t">{"Excel, " * 9}</textarea>'
    a, snap = at(page, body)
    assert a.too_long(page, snap)
    f = named(forms.snapshot(page, None), label)
    assert not f["value"] and page.locator("#t").evaluate("e => e.maxLength") == 25
    assert a.relevant(f) == must  # an optional one stays empty, a required one is written again
    assert not a.too_long(page, forms.snapshot(page, None))  # the complaint still stands there: nothing to do twice


def test_duties_too_long_for_the_site_are_cut_and_not_dropped(page):
    """Schneider: "Job Duties" in the complaint is "Work Experience 1 — Job Duties" here, so nothing was shortened."""
    row = lambda n: f"<fieldset><legend>Work Experience {n + 1}</legend>" + "".join(f'<label for="{i}{n}">{said}</label><input type="text" id="{i}{n}" value="{v}">'  # noqa: E731
                                                                                   for i, said, v in (("e", "Employer", f"Acme {n}"), ("d", "Job Duties", "Checked data. " * (8 if n else 1)))) + "</fieldset>"
    a, snap = at(page, ERROR.replace("25", "60") % "Job Duties" + row(0) + row(1))
    long = [f for f in snap.fields if f["label"].endswith("— Job Duties")]
    assert [f["label"] for f in long] == [f"Work Experience {n} — Job Duties" for n in (1, 2)]
    assert a.too_long(page, snap)
    now = forms.snapshot(page, None).fields
    assert [f["value"] for f in now if f["label"].endswith("Job Duties")] == ["Checked data. ", ""]  # the short one stays
    second = named(SimpleNamespace(fields=now), "Work Experience 2 — Job Duties")
    assert a.relevant(second) and second["maxlength"] == 60  # written again, within the limit
    assert not a.too_long(page, forms.snapshot(page, None))


PEOPLE = """<p>%s</p><div id="row"><label for="n">Name</label><input id="n" type="text"><a href="#" id="f-0-cmdRemoveReference" onclick="document.getElementById('row').remove(); return false">Remove Reference</a></div>"""


def test_an_open_reference_nobody_asked_for_goes(page):
    a, _ = at(page, PEOPLE % "List your references below.")
    assert a.prepare(page, SimpleNamespace(row={"id": "1"})) and not forms.snapshot(page, None).fields


@pytest.mark.parametrize("words", ["You must specify 1 reference entry.", "You must specify at least two (2) reference entries."])
def test_a_reference_that_has_to_be_there_is_the_persons(page, words):
    a, _ = at(page, PEOPLE % words)
    with pytest.raises(Blocked, match="推荐人"):
        a.prepare(page, SimpleNamespace(row={"id": "1"}))
    assert page.locator("#n").count() == 1


FILES = """<table class="list"><thead><tr><th>Relevant Files</th><th>Resume</th><th>File Name</th><th>Date</th></tr></thead><tbody>%s</tbody></table><button>Submit</button>"""
ROW = "<tr><td>%s</td><td>Yes</td><td><a href='#'>%s</a></td><td>12/29/26</td></tr>"


@pytest.mark.parametrize("rows, says", [
    ([("Yes", "Resume_A_DE.pdf")], ""), ([("Yes", "Resume_A_DE.pdf"), ("No", "Resume_A_IB.pdf")], ""),
    ([("Yes", "Resume_A_IB.pdf")], "没有这次的简历"), ([("No", "Resume_A_DE.pdf")], "没有这次的简历"), ([], "没有这次的简历"),
    ([("Yes", "Resume_A_DE.pdf"), ("Yes", "Resume_A_IB.pdf")], "另一份简历")])
def test_the_review_page_must_list_this_resume_and_no_other(page, rows, says):
    a, _ = at(page, bar(0, steps=("Review and Submit",)) + FILES % "".join(ROW % r for r in rows))
    ctx = SimpleNamespace(resume_pdf=Path("/x/Resume_A_DE.pdf"), qa=[], seen=[{"label": "q"}], row={"id": "1"}, mode="dry_run")
    said = a.check_before_submit(page, ctx)
    assert (says in " ".join(said)) if says else not said
    assert len(ctx.qa) == (rows[:1] == [("Yes", "Resume_A_DE.pdf")])  # the last check reads it from here when this visit uploaded nothing


TICKS = """<table class="attachment-list"><caption>This section displays the files attached to the candidate record.</caption><thead><tr><th>Relevant Files</th><th>Resume</th><th>File Name</th><th>Date</th></tr></thead><tbody>%s</tbody></table><input type="checkbox" id="z"><label for="z">Text me</label>"""


def listed(files):
    return TICKS % "".join(f'<tr><td><input type="checkbox" id="a{i}"{" checked" * on}></td><td><input type="checkbox" id="b{i}"{" checked" * own}></td>'
                           f"<td><a href='#'>{name}</a></td><td>12/29/26</td></tr>" for i, (on, own, name) in enumerate(files))


@pytest.mark.parametrize("files, after", [
    ([(0, 1, "Resume_A_DE.pdf"), (0, 0, "Resume_A.pdf")], ["a1", "b1"]),  # HDR's second application: neither was attached
    ([(1, 1, "Resume_A_DE.pdf"), (1, 0, "Resume_A.pdf")], ["a1", "b1"]),
    ([(1, 0, "Cover_Letter.pdf"), (0, 0, "Transcript.pdf"), (1, 1, "Resume_A.pdf")], ["a0", "a2", "b2"]),  # other files stay as they are
    ([(0, 1, "Resume_A_DE.pdf")], ["b0"])])  # this one isn't there: check_before_submit() says so
def test_only_this_resume_is_ticked(page, files, after):
    a, snap = at(page, listed(files))
    assert [f["label"] for f in snap.fields if a.relevant(f)] == ["Text me"]  # not the planner's to tick
    a.save(page, SimpleNamespace(resume_pdf=Path("/x/Resume_A.pdf")))
    assert page.evaluate("[...document.querySelectorAll('input:checked')].map((e) => e.id)") == after


AGAIN = """<p>You have changed your email address.</p><label for="p">Password</label><input id="et-flowConfmEditPassword" type="password">
<input type="button" id="et-saveContinueCmdFlowPopUp" value="Confirm" onclick="window.sent = (window.sent || []).concat(document.querySelector('input').value); %s">"""


def test_the_password_is_given_again_for_a_new_address(page, monkeypatch):
    monkeypatch.setattr(accounts, "login", lambda ctx, here: ("alex@example.com", "Secret-1"))
    a, snap = at(page, AGAIN % "document.querySelector('p').remove(); document.querySelector('input').remove()")
    ctx = SimpleNamespace(row={"id": "1", "url": URL, "company": "Acme"}, qa=[])
    assert a.handle_auth(page, snap, ctx) and page.evaluate("window.sent") == ["Secret-1"]


def test_it_is_not_given_for_ever(page, monkeypatch):
    monkeypatch.setattr(accounts, "login", lambda ctx, here: ("alex@example.com", "Secret-1"))
    a, snap = at(page, AGAIN % "")
    ctx = SimpleNamespace(row={"id": "1", "url": URL, "company": "Acme"}, qa=[])
    with pytest.raises(Blocked, match="再输一次密码") as stopped:
        for _ in range(6):
            a.handle_auth(page, snap, ctx)
    assert len(page.evaluate("window.sent")) == 3 and "Secret-1" not in str(stopped.value)


BAR = """<ul class="datatrain-t"><fieldset>%s</fieldset></ul><p id="said">At %s</p>"""
STEP = """<li><div class="datatrain-%s"><span>%s<span class="hidden-audible"> </span></span></div></li>"""
STEPS = ("Additional Attachments", "Personal Information", "eSignature", "Review and Submit")


def bar(at_step, link=True, steps=STEPS):
    def one(i, name):
        if i == at_step:
            return STEP % ("focus", f'<span id="x-{i}-dtPageNameOff">{name}</span>')
        to = f'<a href="#" id="x-{i}-dtGotoPageLink" onclick="window.went = (window.went || []).concat({i}); return false"><span id="x-{i}-dtPageName">{name}</span></a>'
        return STEP % ("no-focus", to if link else f'<span id="x-{i}-dtPageNameOff">{name}</span>')
    return BAR % ("".join(one(i, n) for i, n in enumerate(steps)), steps[at_step])


@pytest.mark.parametrize("seen, says", [([], ["一道题都没有读到", "看不到步骤条"]), ([{"label": "q"}], ["看不到步骤条"])])
def test_a_form_without_the_bar_is_not_sent(page, seen, says):
    """Nothing tells then whether the draft opened on its last page: the file listed there passed for something read."""
    a, _ = at(page, "<span>Step 4 out of 4</span>" + FILES % (ROW % ("Yes", "Resume_A_DE.pdf")))
    ctx = SimpleNamespace(resume_pdf=Path("/x/Resume_A_DE.pdf"), qa=[], seen=seen, row={"id": "1"}, mode="dry_run")
    said = a.check_before_submit(page, ctx)
    assert len(said) == len(says) and all(x in y for x, y in zip(says, said))


def test_two_steps_with_one_name_are_two(page):
    names = ("Questions", "eSignature", "Questions", "Review and Submit")
    ctx = SimpleNamespace(row={"id": "1"}, qa=[{"label": "q", "kind": "text", "value": "a"}], seen=[], resume_pdf=None, mode="dry_run")
    a = None
    for i in (0, 1, 3):  # the site jumps over the third
        a, _ = at(page, bar(i, steps=names), a)
        assert not a.from_the_start(page)
    assert "没有打开看过：Questions（第 2 个）" in " ".join(a.check_before_submit(page, ctx))
    at(page, bar(2, steps=names), a)
    a.from_the_start(page)
    at(page, bar(3, steps=names), a)
    assert "没有打开看过" not in " ".join(a.check_before_submit(page, ctx))


def test_a_draft_is_read_again_from_its_first_step(page):
    """HDR's opened on "Review and Submit": the statement signed on the step before had been read by nobody this time."""
    ctx = SimpleNamespace(row={"id": "1", "url": URL, "company": "Acme"}, qa=[{"label": "q", "kind": "text", "value": "a"}], seen=[], resume_pdf=None, mode="dry_run")
    a, snap = at(page, bar(3))
    assert a.handle_auth(page, snap, ctx) and page.evaluate("window.went") == [0]
    for i in range(3):
        at(page, bar(i), a)
        assert not a.from_the_start(page) and page.evaluate("window.went || []") == []  # from there on it only goes forward
    at(page, bar(3), a)
    assert not a.from_the_start(page) and not [x for x in a.check_before_submit(page, ctx) if "没有打开看过" in x]


@pytest.mark.parametrize("link, went", [(False, []), (True, [0])])
def test_a_step_nobody_opened_stops_it(page, link, went):
    """No way back, or the site opens the last step again: not sent."""
    ctx = SimpleNamespace(row={"id": "1"}, qa=[{"label": "q", "kind": "text", "value": "a"}], seen=[], resume_pdf=None, mode="dry_run")
    a, _ = at(page, bar(3, link))
    assert a.from_the_start(page) == link and page.evaluate("window.went || []") == went
    at(page, bar(3, link), a)
    assert not a.from_the_start(page)
    said = " ".join(a.check_before_submit(page, ctx))
    assert "没有打开看过：Additional Attachments、Personal Information、eSignature" in said and "Review" not in said


def test_the_posting_s_own_submit_is_the_way_in(page):
    """Kaiser's posting says "Submit" where others say "Apply Online"; the form's own Submit keeps its name."""
    way = '<input type="button" id="requisitionDescriptionInterface.UP_APPLY_ON_REQ.row1" value="Submit" onclick="document.body.innerHTML = ' \
          "'<input type=password>'" + '">'
    a, _ = at(page, "<h1>Consulting Intern</h1>" + way + '<input type="button" id="et-ef-content-ftf-submitCmdBottom" value="Submit">')
    a.enter(page, forms.snapshot)
    assert page.locator('input[type="password"]').count() == 1


def test_the_forms_own_submit_is_never_the_way_in(page):
    a, _ = at(page, '<h1>Review</h1><input type="button" id="et-ef-content-ftf-submitCmdBottom" value="Submit" onclick="document.title = \'sent\'">')
    page.evaluate("document.title = ''")
    a.enter(page, forms.snapshot)
    assert page.title() == "" and page.locator("#et-ef-content-ftf-submitCmdBottom").input_value() == "Submit"


@pytest.mark.parametrize("said, word", [("Temporary Password: 8xK2_qPz", "8xK2_qPz"), ("Access Code:<br>8xK2_qPz<br>You will need your user name and access code, to access the page", "8xK2_qPz")])
def test_the_first_password_in_the_mail(page, monkeypatch, said, word):
    """Equitable's mail calls it "Access Code"."""
    monkeypatch.setattr(accounts, "_mailbox", lambda ctx: object())
    monkeypatch.setattr(accounts, "_site_mail", lambda *a: [("Registration Confirmation", f"<p>User Name:<br>a@b.co</p><p>{said}</p><a href='https://acme.taleo.net/x'>login page</a>")])
    from datetime import datetime, timezone
    assert ats_taleo._temporary_password(SimpleNamespace(row={"company": "Acme"}), ats_taleo.site(URL), datetime.now(timezone.utc), page) == word


KAISER = "I certify that the answers I provide are true. I understand that, as a condition of employment, Kaiser Permanente conducts post-offer drug screens, " \
         "background checks, and verification of eligibility to work in the United States using E-Verify."


@pytest.mark.parametrize("more, stops", [("", False), (" I agree to resolve any dispute by binding arbitration and waive my right to a jury trial.", True)])
def test_what_has_to_be_accepted_before_the_sign_in(page, monkeypatch, more, stops):
    monkeypatch.setattr(accounts, "login", lambda ctx, here: ("a@b.co", "x"))
    monkeypatch.setattr(answers, "_keep_terms", lambda f: None)
    a, snap = at(page, f"<div>ACKNOWLEDGEMENT<p>{KAISER}{more}</p></div><input type='button' value='I Accept' onclick=\"document.title='yes'\"><input type='button' value='I Decline'>")
    ctx = SimpleNamespace(row={"company": "Acme", "url": URL}, qa=[])
    page.evaluate("document.title = ''")
    if stops:
        with pytest.raises(Blocked, match="本人决定"):
            a.handle_auth(page, snap, ctx)
    else:
        assert a.handle_auth(page, snap, ctx) and "Acknowledgement" in ctx.qa[0]["label"]
    assert page.title() == ("" if stops else "yes")


def test_a_plain_dry_run_accepts_nothing(page, monkeypatch):
    def no(ctx, here):
        raise Blocked("试运行停在登录/注册页")
    monkeypatch.setattr(accounts, "login", no)
    a, snap = at(page, f"<div>ACKNOWLEDGEMENT<p>{KAISER}</p></div><input type='button' value='I Accept' onclick=\"document.title='yes'\">")
    page.evaluate("document.title = ''")
    with pytest.raises(Blocked):
        a.handle_auth(page, snap, SimpleNamespace(row={"company": "Acme", "url": URL}, qa=[]))
    assert page.title() == ""


ONE_FILE = ("Personal Information", "General Questions", "EEO", "eSignature", "Review and Submit")  # "Resume Upload" stood before them


def _review(page, a=None, steps=ONE_FILE, more="", **kw):
    a, _ = at(page, bar(len(steps) - 1, steps=steps) + "<p>The following information will be submitted</p>" + more, a)
    a._opened = list(steps)
    ctx = SimpleNamespace(**{"resume_pdf": Path("/x/Resume_A_DE.pdf"), "qa": [], "seen": [{"label": "q"}], "row": {"id": "1"}, "mode": "dry_run"} | kw)
    return a, ctx, " ".join(a.check_before_submit(page, ctx))


UP = {"label": "Profile Upload", "kind": "file", "value": "resume", "basis": "resume", "error": None, "nth": 0}


@pytest.fixture
def notes(tmp_path, monkeypatch):
    monkeypatch.setattr(ats_taleo_form.config, "DATA_DIR", tmp_path)
    return tmp_path / "taleo_resumes.json"


def test_an_employer_that_takes_the_resume_in_the_first_step_only(page, notes):
    """Neither a step for files nor a list of them on the review page: what went up at the start is all there is."""
    a, ctx, said = _review(page, qa=[UP])
    assert not said and "Resume_A_DE" in notes.read_text()
    a, ctx, said = _review(page)  # the next visit: the draft opens behind that step
    assert not said and [q["basis"] for q in ctx.qa] == ["kept"]
    assert "没有这次传上去的记录" in _review(page, resume_pdf=Path("/x/Resume_A_IB.pdf"))[2]  # that one never went up
    assert "没有这次传上去的记录" in _review(page, row={"id": "2"})[2]  # nor for another job


@pytest.mark.parametrize("qa", [[], [{**UP, "error": "refused"}], [{**UP, "basis": "kept"}], [{**UP, "value": "cover_letter"}]])
def test_without_an_upload_it_is_not_sent(page, notes, qa):
    assert "没有这次传上去的记录" in _review(page, qa=qa)[2] and not notes.exists()


@pytest.mark.parametrize("kw", [{"steps": ("Additional Attachments", "Personal Information", "Review and Submit")}, {"steps": ("Files", "Review and Submit")},
                                {"more": "<h3>Attachments</h3><p>None</p>"}, {"more": "<table class='list'><thead><tr><th>Relevant Files</th></tr></thead></table>"}])
def test_where_files_have_a_place_of_their_own_they_must_stand_there(page, notes, kw):
    assert "没有这次的简历" in _review(page, qa=[UP], **kw)[2]


def test_the_upload_is_noted_as_soon_as_its_step_is_done(page, notes):
    """A visit that stops at a question further on leaves a draft without that step."""
    steps = ("Resume Upload", *ONE_FILE)
    ctx = SimpleNamespace(resume_pdf=Path("/x/Resume_A_DE.pdf"), qa=[UP], row={"id": "1"})
    a, _ = at(page, bar(0, steps=steps))
    a.from_the_start(page), a.prepare(page, ctx)
    assert not notes.exists()  # chosen, but not saved yet
    at(page, bar(0, steps=ONE_FILE), a)
    a.from_the_start(page), a.prepare(page, ctx)
    assert "Resume_A_DE" in notes.read_text()


@pytest.mark.parametrize("buttons, pressed", [
    ("<a href='#' id=head onclick='window.hit = this.id'>Login</a>|<input type=button id=own value='Returning user' onclick='window.hit = this.id'>", "own"),
    ("|<input type=button id=own value='Sign In' onclick='window.hit = this.id'>", "own")])
def test_the_temporary_password_goes_in_by_the_forms_own_button(page, monkeypatch, buttons, pressed):
    monkeypatch.setattr(accounts, "login", lambda ctx, here: ("alex@example.com", "Secret-1"))
    monkeypatch.setattr(ats_taleo, "_temporary_password", lambda *a: "Temp-1234")
    head, own = buttons.split("|")
    a, snap = at(page, f"<div>{head}</div><label for=u>Username</label><input id=u type=text><label for=p>Password</label><input id=p type=password>{own}")
    a._first_sign_in(page, snap, SimpleNamespace(row={"id": "1", "url": URL, "company": "Acme"}, qa=[]), ats_taleo.site(URL), None)
    assert page.evaluate("window.hit") == pressed and page.input_value("#u") == "alex@example.com" and page.input_value("#p") == "Temp-1234"


def explained(answer, message='You must provide an explanation for the answer "Yes".', said=""):
    """Zions Bank's questions: a box without a star under the one about sponsorship, wanted only once "Yes" is picked."""
    pick = lambda name, on: "".join(f'<span><input type="radio" id="{name}{v}" name="{name}" value="{v}"{" checked" if v == on else ""}><label for="{name}{v}">{v}</label></span>' for v in ("Yes", "No"))  # noqa: E731
    return f"""<div class="errorMessageContent" role="alert">{message}</div>
      <fieldset><legend>1. Are you 18 years of age or older?</legend>{pick("a", "Yes")}</fieldset>
      <fieldset><legend>2. Do you have any relatives employed by the company?</legend>{pick("b", "No")}</fieldset>
      <label for="bt">Please provide additional details</label><textarea id="bt"></textarea>
      <fieldset><legend>5. Will you now or in the future require sponsorship?</legend>{pick("c", answer)}</fieldset>
      <label for="ct">Please provide additional details</label><textarea id="ct">{said}</textarea>"""


def test_an_explanation_the_site_insists_on_is_asked_for(page):
    _, snap = at(page, explained("Yes"))
    box = named(snap, "please explain")
    assert box["label"] == "If Yes, please explain" and box["required"] and page.evaluate("document.getElementById('ct').dataset.jaId") == box["id"]
    other = named(snap, "additional details")  # under a "No"
    assert not other["required"]
    last = answers._question_before(box, snap.fields, {f["id"]: f["value"] for f in snap.fields if f["value"]}, set())
    assert last and "sponsorship" in str(last)


@pytest.mark.parametrize("answer, message, said", [("No", 'You must provide an explanation for the answer "Yes".', ""), ("Yes", "", ""), ("Yes", 'You must provide an explanation for the answer "Yes".', "A reason")])
def test_no_explanation_is_asked_for_otherwise(page, answer, message, said):
    _, snap = at(page, explained(answer, message, said))
    assert not [f for f in snap.fields if f["kind"] == "textarea" and (f["required"] or "explain" in f["label"])]


SUGGESTS = """%s<table><tr><td><label id="lab" for="x-efi-0-frm-dv_cs_education_Institution"><img class="mandatory-img" alt="">School or University<span class="hidden-audible">. Required</span></label>
  <input type="text" class="input-text sugInput-input" id="x-efi-0-frm-dv_cs_education_Institution" title="A drop-down list suggests values matching the text entered" value="%s">
  <input type="hidden" id="x-efi-0-frm-dv_cs_education_Institution-hidden" value="%s"><a href="#" title='Open the selector "School or University"'>Select</a></td></tr>
  <tr><td><label for="x-efi-0-frm-dv_cs_education_Program">Degree Program (if applicable)</label>
  <input type="text" class="input-text sugInput-input" id="x-efi-0-frm-dv_cs_education_Program" value="%s"><input type="hidden" id="x-efi-0-frm-dv_cs_education_Program-hidden" value=""></td></tr></table>
  <select id="x-efi-0-frm-dv_cs_education_StudyLevel"><option>Masters Degree</option></select>
  <script>const ALL = {Institution: ["Central Lincoln University (CWU)", "George Lincoln University", "Lincoln University in St. Louis (Wash U)", "Nanjing University (SZU) 南京大学"],
    Program: ["Aviation Business Administration", "Business", "Business Administration", "Medical Analytics"]};
  for (const e of document.querySelectorAll('.sugInput-input')) e.addEventListener('input', () => { document.querySelectorAll('.sugs').forEach((x) => x.remove()); document.getElementById(e.id + '-hidden').value = '';
    const hits = e.value ? ALL[e.id.split('_').pop()].filter((n) => n.toLowerCase().includes(e.value.toLowerCase())) : []; if (!hits.length) return;
    const d = document.createElement('div'); d.className = 'sugs';
    hits.forEach((n, i) => { const s = document.createElement('div'); s.innerHTML = `<span class="sugInput-sug-span" id="${e.id}-suggestion${i}">${n}</span>`;
      s.onclick = () => { e.value = n; document.getElementById(e.id + '-hidden').value = 'id-' + n; d.remove(); }; d.append(s); });
    setTimeout(() => e.after(d), 300); });</script>"""
REFUSED = """<div>The value you have entered in the field "School or University" is not valid. Please click "Select" and specify the appropriate value.</div>
  <div>The value you have entered in the field "Degree Program (if applicable)" is not valid. Please click "Select" and specify the appropriate value.</div>"""


def test_typed_words_stay_where_the_site_takes_them(page):
    """HDR and Lockton have the same boxes and never complained."""
    _, snap = at(page, SUGGESTS % ("", "Lincoln University in St. Louis", "", "Business Analytics"))
    f = named(snap, "School or University")
    assert f["kind"] == "text" and f["value"] == "Lincoln University in St. Louis"


def test_a_refused_school_is_picked_from_the_list(page):
    """Two applications stopped at a school that stood there, typed and not picked."""
    a, snap = at(page, SUGGESTS % (REFUSED, "Lincoln University in St. Louis", "", "Business Analytics"))
    school, major = named(snap, "School or University"), named(snap, "Field of Study")
    assert (school["kind"], major["kind"]) == ("combobox", "combobox") and not school["value"] and not major["value"] and school["required"]
    assert forms.fill_field(page, school, "Lincoln University in St. Louis", lambda _: None) is None
    assert page.evaluate("document.getElementById('x-efi-0-frm-dv_cs_education_Institution-hidden').value") == "id-Lincoln University in St. Louis (Wash U)"
    a.tidy(page)  # the complaint still stands on the page: what was picked stays
    assert named(forms.snapshot(page, a.root), "School or University")["value"] == "Lincoln University in St. Louis (Wash U)"


def test_a_box_the_site_did_not_refuse_is_left_alone(page):
    _, snap = at(page, SUGGESTS % (REFUSED.split("</div>")[0] + "</div>", "Lincoln University in St. Louis", "", "Business Analytics"))
    assert named(snap, "School or University")["kind"] == "combobox" and named(snap, "Field of Study")["kind"] == "text"
    _, snap = at(page, SUGGESTS % (REFUSED, "Lincoln University in St. Louis (Wash U)", "id-1", ""))  # one that was picked is good
    assert named(snap, "School or University")["value"] == "Lincoln University in St. Louis (Wash U)"


# ---- dates, and certificates nobody has

MONTHS = "".join(f"<option>{m}</option>" for m in ("Month", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"))
YEARS = "".join(f"<option>{y}</option>" for y in ("Year", 2028, 2027, 2026, 2025, 2024))


def day(i, said, star=""):
    """The words point at an id nothing has; the two lists are called "Month" and "Year", for screen readers."""
    return f"""<fieldset class="input-date-time"><legend><label for="{i}"><span>{star}{said}<span class="hidden-audible"> If it will be received in the future, enter the expected date.</span><span class="hidden-audible">&nbsp;</span></span></label></legend>
      <label for="{i}.month" class="hidden-audible">Month</label><select id="{i}.month" title="Month">{MONTHS}</select>
      <label for="{i}.year" class="hidden-audible">Year</label><select id="{i}.year" title="Year">{YEARS}</select><input type="hidden" id="{i}.day"></fieldset>"""


def certificate(star="", words="Do not list expired certifications.", row=True, stuck=False):
    i = "et-page_0-careerSectionCertificationForm-certificationFragmentIter-0"
    box = lambda end, said: f'<label for="{i}-dv_cs_certification_{end}">{said}<span class="hidden-audible"> </span></label><input type="text" id="{i}-dv_cs_certification_{end}">'  # noqa: E731
    return f"<p>{words}</p>" + (f"""<fieldset class="no-border" id="row"><legend><h2>Certification 1</h2></legend>{box("Certification", "Certification")}{box("organization", "Issuing Organization")}{box("numberId", "Number/ID")}
      {day(i + "-dv_cs_certification_dateReceived", "Issue Date", star)}{day(i + "-dv_cs_certification_expirationDate", "Expiration Date")}
      <a href="#" id="{i}-cmdRemoveCertification" onclick="{'' if stuck else "document.getElementById('row').remove();"} return false">Remove Certification</a></fieldset>""" if row else "") + \
        '<a href="#" id="et-page_0-careerSectionCertificationForm-cmdAddCertification" onclick="return false">Add Certification</a>'


def test_a_date_is_named_after_what_it_is_the_date_of(page):
    _, snap = at(page, day("x-csef-efi-0-frm-dv_cs_education_startDate", "Start Date") + day("x-csef-efi-1-frm-dv_cs_education_graduationDate", "Graduation Date", STAR % "mandatory-img")
                 + day("x-we-wei-2-frm-dv_cs_experience_EndDate", "End Date") + day("x-avail", "Date Available to Work")
                 + f"<fieldset><legend>Military Service 1</legend>{day('x-mil-0-from', 'From')}</fieldset>" + certificate())
    dates = [f for f in snap.fields if f["kind"] == "select"]
    assert [f["label"] for f in dates] == [f"{x} — {part}" for x in (
        "Education 1 — Start Date", "Education 2 — Graduation Date", "Work Experience 3 — End Date", "Date Available to Work", "Military Service 1 — From",
        "Certification 1 — Issue Date", "Certification 1 — Expiration Date") for part in ("Month", "Year")]
    assert [bool(f["required"]) for f in dates] == [False, False, True, True] + [False] * 10, "the star stands at the words above, which point at nothing"
    assert [f["label"] for f in snap.fields if f["kind"] == "text"] == [f"Certification 1 — {x}" for x in ("Certification", "Issuing Organization", "Number/ID")]


def with_resume(monkeypatch, **more):
    from jobagent import resume
    monkeypatch.setattr(resume, "structured", lambda kind: {"education": [], "experience": [], **more})
    return SimpleNamespace(row={"id": "1", "resume": "X", "company": "Acme"}, qa=[])


def test_the_empty_certificate_goes(page, monkeypatch):
    """Also with the months of graduation an earlier visit had left in it."""
    ctx = with_resume(monkeypatch)
    a, snap = at(page, certificate())
    page.locator("select").first.select_option("Dec")
    assert a.prepare(page, ctx) and not forms.snapshot(page, None).fields
    assert not a._no_certificate(page, ctx), "nothing left to take away"


@pytest.mark.parametrize("kw", [{"star": STAR % "mandatory-img"}, {"words": "You must specify 1 certification entry."}, {"words": "You must add at least one (1) license.", "row": False}])
def test_a_certificate_that_has_to_be_there_is_the_persons(page, monkeypatch, kw):
    a, _ = at(page, certificate(**kw))
    with pytest.raises(Blocked, match="必须填证书或执照"):
        a.prepare(page, with_resume(monkeypatch))
    assert page.locator("#row").count() == kw.get("row", 1)


def test_a_certificate_row_that_stays_stops_the_job(page, monkeypatch):
    a, _ = at(page, certificate(stuck=True))
    with pytest.raises(Blocked, match="证书那一栏的空表单去不掉"):
        a.prepare(page, with_resume(monkeypatch))


def test_who_has_a_certificate_keeps_the_row(page, monkeypatch):
    a, _ = at(page, certificate())
    assert not a._no_certificate(page, with_resume(monkeypatch, certifications=[{"name": "CFA Level I"}])) and page.locator("#row").count() == 1
