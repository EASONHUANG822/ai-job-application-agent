"""Avature's application pages (ats_avature_form.py), as small local pages with a made-up applicant. No network."""
import json
import os
from datetime import datetime
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import accounts, adapters, answers, ats_avature_form, forms, runner
from jobagent.apply.adapters import Blocked, Failed, Skip
from jobagent.apply.ats_avature import Avature

K = "https://jobs.acme.test/en_US/careers/"  # the employer's own address: the job list knows that it is Avature
JOB = K + "JobDetail/Data-Intern/7"
ADDRESS, PASSWORD = "alex.rivera@example.com", "Correct-Horse-9"
PASSWORDS = "<label>Password<input type=password></label><label>Password confirmation<input type=password></label>"


def bar(at, of=3, old=False):
    """The two kinds of bar: an employer's, and an employer's."""
    lis = [f"<li class='{'regStepCurrent' if old else 'list__item--current'}'>" if i == at else "<li>" for i in range(1, of + 1)]
    return f"<ul class='{'registrationSteps' if old else 'list--steps'}'>{'x</li>'.join(lis)}x</li></ul>"


def wizard(body, after="", at=0, button="Continue", top=""):
    """A page of the form: which page it is, where the site goes after it, and the resume that came first."""
    to = f"""<input type=hidden name=referer value='"{K}{after}?jobId=7"'>""" if after else ""
    return (f"{top}<form onsubmit='return false'><input type=hidden name=currentStepIndex value={at}>{to}<input type=hidden name=uploadedResumeId value=5>"
            f"{body}<button type=button onclick='sent()'>{button}</button></form><script>function sent() {{ document.title = 'sent' }}</script>")


NAME = "<label>First Name<input id=n required></label>"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def site(browser, monkeypatch):
    """(page, adapter, ctx) at an address, for {name of the page: html}."""
    accounts._path().unlink(missing_ok=True)
    monkeypatch.setattr(adapters, "settle", lambda page, ms=0: page.wait_for_timeout(60))
    context = browser.new_context()

    def serve(at, pages, **kw):
        context.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=pages.get(r.request.url.split("?")[0].rsplit("/", 1)[-1], "<h1>none</h1>")))
        page = context.new_page()
        page.goto(K + at)
        row = {"id": "job1", "company": "Acme", "url": JOB, "ats": "avature", "resume": "SDE", "title": "Data Intern"}
        ctx = SimpleNamespace(**{"mode": "dry_run", "accounts_in_dry_run": True, "credentials": (ADDRESS, PASSWORD), "profile": config.profile(), "row": row, "headed": False,
                                 "qa": [], "mailbox": None, "guest_tried": False, "resume_pdf": None, "db_path": None, "submit_clicked": False, "part_sent": False} | kw)
        return page, adapters.adapter_for("avature", JOB), ctx
    yield serve
    context.close()
    accounts._path().unlink(missing_ok=True)


def buttons(page, a, ctx):
    """What check() leaves for the runner: the words on the button for the next page, and on the one that sends the application."""
    a.check(page, forms.snapshot(page, None), ctx)
    snap = forms.snapshot(page, None)
    return tuple((b or {}).get("text") for b in (a.next_button(snap), a.submit_button(snap)))


def test_the_employers_own_address_is_avature_too():
    assert isinstance(adapters.adapter_for("avature", JOB), Avature)
    assert adapters.adapter_for("avature", JOB) is not adapters.adapter_for("avature", JOB)  # it remembers things about one job
    assert not isinstance(adapters.adapter_for("other", JOB), Avature)


# ------------------------------------------------------------------ which button sends it

@pytest.mark.parametrize("html, want", [
    (wizard(NAME, "Success", top=bar(1)), ("Continue", None)),
    (wizard(NAME, "Success", top=bar(3), button="Submit"), (None, "Submit")),
    (wizard(NAME, "Success", top=bar(2, old=True), button="Next"), ("Next", None)),
    (wizard(NAME, "Success", top=bar(3, old=True), button="Next"), (None, "Next")),
    (wizard(NAME, "AdditionalQuestions2"), ("Continue", None)),
    (wizard(NAME, "Success"), (None, "Continue")),
    (wizard(NAME), (None, "Continue")),
    (wizard(NAME, "ApplicationForm4", top=bar(4, 5), button="Submit"), (None, "Submit")),
], ids=["Lenovo-1", "Lenovo-last", "Phoenix-2", "Phoenix-last", "Maximus-no-bar", "Maximus-last", "nothing-said", "Delta-survey-after"])
def test_which_button_may_send_the_application(site, html, want):
    assert buttons(*site("ApplicationForm?jobId=7", {"ApplicationForm": html})) == want


@pytest.mark.parametrize("at, first, want", [
    (4, "<button id=3125-save>Save</button>", ("Save", None)), (5, "<button id=3125-save>Save</button>", (None, "Save")), (4, "<button id=keep>Save</button>", (None, None))])
def test_save_goes_on_to_the_next_page(site, at, first, want):
    """An employer's fourth step of five has "Save" and "Save as Draft" and nothing that says Next."""
    form = f"{bar(at, 5)}<form onsubmit='return false'><input type=hidden name=currentStepIndex value=3>{NAME}{first}<button id=3125-partialSave>Save as Draft</button></form>"
    assert buttons(*site("ApplicationForm?jobId=7", {"ApplicationForm": form})) == want


@pytest.mark.parametrize("after, want", [("ApplicationReview", ("Save", None)), ("Success", (None, "Save"))])
def test_save_in_a_draft_without_a_bar(site, after, want):
    """The same page in a draft: no bar over it, but the form says that the review comes next."""
    form = wizard(NAME, after, at=1).replace("<button type=button onclick='sent()'>Continue</button>", "<button id=3125-save>Save</button><button id=3125-partialSave>Save as Draft</button>")
    assert buttons(*site("ApplicationForm?jobId=7", {"ApplicationForm": form})) == want


def click_submit(page, a, ctx, text):
    a.check(page, forms.snapshot(page, None), ctx)
    return runner._submit(page, a, a.submit_button(forms.snapshot(page, None)), ctx, [], [], lambda tag: None)


@pytest.mark.parametrize("button, part_sent", [("Next", False), ("Submit", True)])
def test_a_page_after_the_one_taken_for_the_last_is_filled_too(site, button, part_sent):
    """An employer's last step can hold several pages; an employer has a survey behind its "Submit"."""
    second = wizard("<label>Gender<input></label>", "Success", top=bar(3), at=1, button="Next")
    first = wizard(NAME, "Success", top=bar(3), button=button).replace("document.title = 'sent'", "location.href = 'Second'")
    page, a, ctx = site("ApplicationForm?jobId=7", {"ApplicationForm": first, "Second": second})
    assert click_submit(page, a, ctx, button) is None and page.url.endswith("/Second")
    assert ctx.submit_clicked is ctx.part_sent is part_sent


def test_the_page_after_the_last_is_a_success(site):
    last = wizard(NAME, "Success", top=bar(3), button="Next").replace("document.title = 'sent'", "location.href = 'Success'")
    page, a, ctx = site("ApplicationForm?jobId=7", {"ApplicationForm": last, "Success": "<h1>Thank you for applying</h1>"})
    a.new_account = a.site(ctx), ADDRESS
    assert click_submit(page, a, ctx, "Next").status == "submitted"
    assert list(accounts.accounts()) == ["avature:jobs.acme.test"]  # made with the application, so remembered only now


def test_a_form_sent_back_is_not_a_success(site):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": "<p>Thank you for your application. Please answer:</p>" + wizard(NAME)})
    assert not a.is_success(forms.snapshot(page, None))


# ------------------------------------------------------------------ the new account

def test_the_new_password_is_filled_and_never_shown_to_the_llm(site):
    page, a, ctx = site("Register?jobId=7", {"Register": f"<a href='{K}Login?jobId=7'>Login</a>" + wizard(NAME + PASSWORDS, "AdditionalQuestions")})
    assert not a.handle_auth(page, forms.snapshot(page, None), ctx)  # a step of the application, not a page of its own
    a.prepare(page, ctx)
    assert page.locator("input[type=password]").evaluate_all("es => es.map(e => e.value)") == [PASSWORD] * 2
    assert [f["label"] for f in forms.snapshot(page, None).fields if a.relevant(f)] == ["First Name"] and page.input_value("#n") == ""
    assert not a.handle_auth(page, forms.snapshot(page, None), ctx) and not accounts.accounts()  # nothing is registered yet


@pytest.mark.parametrize("top, saved", [("<a href='MyProfile'>My profile</a>", True), ("<a href='https://jobs.acme.test/en_US/careers/Login'>Login</a>", False)])
def test_the_account_counts_once_the_site_shows_us_signed_in(site, top, saved):
    page, a, ctx = site("AdditionalQuestions?jobId=7", {"AdditionalQuestions": top + wizard(NAME)})
    a.new_account = a.site(ctx), ADDRESS
    assert not a.handle_auth(page, forms.snapshot(page, None), ctx) and bool(accounts.accounts()) is saved


def refused(why):
    return f"<a href='{K}Login?jobId=7'>Login</a><div class='error' role=alert>{why}</div>" + wizard(NAME + PASSWORDS)


def test_a_password_the_site_refuses_is_the_persons(site):
    page, a, ctx = site("Register?jobId=7", {"Register": refused("The password doesn't meet the security requirements")})
    a.new_account = a.site(ctx), ADDRESS
    with pytest.raises(Blocked, match="不符合") as e:
        a.handle_auth(page, forms.snapshot(page, None), ctx)
    assert PASSWORD not in str(e.value) and not accounts.accounts()


def test_an_address_the_site_knows_signs_in_instead(site):
    page, a, ctx = site("Register?jobId=7", {
        "Register": refused("An account with this email address already exists"), "7": f"<a href='{K}ApplicationMethods?jobId=7'>Apply now</a>",
        "ApplicationMethods": f"<a href='{K}Login?jobId=7'>Login</a><form id=manualRegisterMethodsForm><label>From Device<input type=file></label></form>",
        "Login": "<form><label>Email<input type=email></label><label>Password<input type=password></label><button type=button onclick=\"location='ApplicationForm'\">Login</button></form>",
        "ApplicationForm": wizard(NAME)})
    a.new_account = a.site(ctx), ADDRESS
    for _ in range(4):
        if not a.handle_auth(page, forms.snapshot(page, None), ctx):
            break
    assert page.url == K + "ApplicationForm" and a.new_account is None and list(accounts.accounts()) == ["avature:jobs.acme.test"]


def test_the_sites_own_error_page_stops(site):
    page, a, ctx = site("Error", {"Error": "<h1>Page not found</h1>"})
    with pytest.raises(Failed, match="打不开"):
        a.handle_auth(page, forms.snapshot(page, None), ctx)


APPLIED = "<p>You have already applied to this position. <a href='{0}Profile'>Click here</a> to view your application status or continue your application.</p>".format(K)
MINE = "<table><tr><td><a href='{0}ApplicationForm3?jobId=70'>Application Not Complete</a><tr><td><a href='{0}ApplicationForm3?jobId=7'>{1}</a></table>"


def test_a_draft_from_an_earlier_run_is_filled_again_from_its_first_questions(site):
    """An employer says "already applied" of a draft too: the real run after a trial would have been given up as done."""
    page, a, ctx = site("ApplicationConfirmation?jobId=7", {
        "ApplicationConfirmation": APPLIED, "Profile": MINE.format(K, "Application Not Complete (Step 2 of 3)"), "ApplicationForm2": wizard(NAME)})
    snap = forms.snapshot(page, None)
    assert a.already_applied(snap) is None and a.handle_auth(page, snap, ctx) and page.url == K + "ApplicationForm2?jobId=7"
    page.goto(K + "ApplicationConfirmation?jobId=7")
    with pytest.raises(Failed, match="草稿"):  # led back again: not round in circles
        a.handle_auth(page, forms.snapshot(page, None), ctx)


def test_an_application_that_was_sent_is_not_a_draft(site):
    page, a, ctx = site("ApplicationConfirmation?jobId=7", {"ApplicationConfirmation": APPLIED, "Profile": MINE.format(K, "Application submitted")})
    with pytest.raises(Skip, match="已经申请过"):
        a.handle_auth(page, forms.snapshot(page, None), ctx)


def test_a_robot_box_on_an_early_page_is_the_persons(site, monkeypatch):
    page, a, ctx = site("Register?jobId=7", {"Register": wizard(NAME)})
    a.save(page, ctx)
    real = forms.snapshot
    monkeypatch.setattr(forms, "snapshot", lambda *args: SimpleNamespace(**vars(real(*args)) | {"captcha_box": "open"}))
    with pytest.raises(Blocked, match="只能你本人点"):
        a.save(page, ctx)
    assert page.title() != "sent"


# ------------------------------------------------------------------ what goes in the boxes

SKILLS = ("<label id=s-label for=s>Skills</label><select id=s multiple class=select2-hidden-accessible style='position:absolute;width:1px;height:1px;border:0;padding:0'>"
          "%s</select><span class='select2-selection select2-selection--multiple' role=combobox tabindex=0 aria-labelledby=s-label>%s"
          "<input class=select2-search__field id=s-search__field></span>")


def skills(*tags):
    return SKILLS % ("".join(f"<option selected>{t}</option>" for t in tags), "".join(f"<li class=select2-selection__choice title='{t}'>{t}</li>" for t in tags))


def test_only_the_resumes_own_skills_stay(site, monkeypatch):
    monkeypatch.setattr(ats_avature_form, "structured", lambda kind: {"skills": {"All": ["Python (pandas, NumPy)", "SQL", "Go", "Docker"]}})
    tags = ["Python", "Hardwood Flooring", "Pandas Library", "Structured Query Language", "Python", "Debt", "Go", "Docker"]
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(skills(*tags))})
    assert a.prepare(page, ctx)
    kept = page.locator("#s").evaluate("s => [...s.selectedOptions].map(o => o.text)")
    assert kept == ["Python", "Pandas Library", "Structured Query Language", "Go", "Docker"]
    page.locator("li.select2-selection__choice").evaluate_all("(es, kept) => es.forEach((e, i) => { if (!kept.includes(e.title) || i === 4) e.remove() })", kept)
    assert not a.prepare(page, ctx)  # nothing left to do
    box, = [f for f in forms.snapshot(page, None).fields if a.relevant(f)]  # its search box isn't another field
    assert box["value"] == ", ".join(kept) and a.filled(box)


def test_the_skills_box_that_only_its_section_names(site, monkeypatch):
    """Murphy-Hoffman's label over the box is empty, "Skills" stands above the section: 62 tags stayed, "Wind Energy" and "Mining" among them."""
    monkeypatch.setattr(ats_avature_form, "structured", lambda kind: {"skills": {"All": ["Python", "SQL", "Go", "Docker", "Excel"]}})
    box = skills("Python", "Wind Energy", "SQL", "Mining", "Go", "Docker", "Microsoft Excel").replace(">Skills</label>", "></label>")
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(f"<fieldset><legend>Skills</legend>{box}</fieldset><fieldset><legend>Languages</legend><label id=l-label for=l></label>"
                                                                      "<select id=l multiple class=select2-hidden-accessible><option selected>Welsh</option></select></fieldset>")})
    assert a.prepare(page, ctx)
    assert page.locator("#s").evaluate("s => [...s.selectedOptions].map(o => o.text)") == ["Python", "SQL", "Go", "Docker", "Microsoft Excel"]
    assert page.locator("#l").evaluate("s => [...s.selectedOptions].map(o => o.text)") == ["Welsh"]


def test_a_nameless_list_beside_the_skills_box_is_left_alone(site, monkeypatch):
    monkeypatch.setattr(ats_avature_form, "structured", lambda kind: {"skills": {"All": ["Python", "SQL", "Go", "Docker", "Excel"]}})
    nameless = "<div><label id=l-label for=l></label><select id=l multiple class=select2-hidden-accessible><option selected>Welsh</option></select></div>"
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(f"<fieldset><legend>Languages & Skills</legend>{nameless}</fieldset>{skills('Python', 'Mining', 'SQL', 'Go', 'Docker', 'Microsoft Excel')}")})
    assert a.prepare(page, ctx)
    assert page.locator("#l").evaluate("s => [...s.selectedOptions].map(o => o.text)") == ["Welsh"]
    assert "Mining" not in page.locator("#s").evaluate("s => [...s.selectedOptions].map(o => o.text)")


NOW = "<label>Current Employer<input id=e value='ACME ROBOTS'></label><label>Current Position<input id=p value='Data Intern'></label><label>Company<input id=c value='Acme Robots'></label>"


@pytest.mark.parametrize("end, left", [("2026-07", ["", "", "Acme Robots"]), ("present", ["ACME ROBOTS", "Data Intern", "Acme Robots"]), ("Present", ["ACME ROBOTS", "Data Intern", "Acme Robots"]),
    ("2099-05", ["ACME ROBOTS", "Data Intern", "Acme Robots"])])  # still there: the day it is to end has not come
def test_a_job_that_has_ended_is_not_the_present_one(site, monkeypatch, end, left):
    """The site puts the newest job on the resume into "Current Employer"."""
    monkeypatch.setattr(ats_avature_form, "structured", lambda kind: {"experience": [{"company": "Acme Robots", "title": "Data Intern", "end": end}, {"company": "Beta", "title": "Clerk", "end": "2025-08"}]})
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(NOW)})
    assert a.prepare(page, ctx) is (end == "2026-07")
    assert page.evaluate("[e.value, p.value, c.value]") == left
    page.fill("#e", "Beta")  # what is answered there afterwards stays
    assert not a.prepare(page, ctx) and page.input_value("#e") == "Beta"


def test_the_word_university_is_no_school(site, monkeypatch):
    """All that Mission Pet Health's site had read of the two schools was "university"."""
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard("<label>School<input value=university></label>")})
    f, = [f for f in forms.snapshot(page, None).fields if a.relevant(f)]
    monkeypatch.setattr(answers.config, "settings", lambda: {"applying": {"structured_resume": True}})
    monkeypatch.setattr(answers, "structured_resume", lambda kind: {"education": [{"school": "Riverton University"}]})
    monkeypatch.setattr(answers.resume_fill, "resolve", lambda ask, data, page: {f["id"]: "Riverton University"})
    done = answers.plan([f], None, ctx.profile, {"id": "1", "resume": "SDE", "company": "Acme", "title": "Data Intern"}, None)
    assert [(it.value, it.basis) for it in done.items] == [("Riverton University", "resume-data")] and not done.kept


def test_the_tags_already_chosen_are_not_the_choices(site):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(skills("Hardwood Flooring") + "<ul role=listbox><li role=option>English</li><li role=option>Chinese</li></ul>")})
    assert "Hardwood Flooring" not in page.evaluate(forms._OPTIONS_JS)


# Under the skills box stand seven buttons that call themselves options, all the time
PILLS = ("<div id=9_semanticSuggestions class=SemanticSuggestions role=region><div class=SemanticSuggestionsContainer role=listbox>"
         + "".join(f"<span aria-label='{t}'><button id=9_{i} type=button role=option class=tc_formButton onclick='document.title = this.id'>{t}</button></span>"
                   for i, t in enumerate(("Advertising", "Algorithms", "Canada", "Apache"))) + "</div></div>")


def test_the_suggestions_under_the_skills_are_no_choices(site):
    """Country offered "Advertising" and "Algorithms" in front of its first ten names, and State, still empty, those alone."""
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(PILLS + SEARCHED % (", ".join(f"'{n}'" for n in [*COUNTRIES, "Canada"]), 10))})
    assert page.evaluate(forms._OPTIONS_JS) == []  # nothing is open
    f, = [f for f in forms.snapshot(page, None).fields if f["kind"] == "combobox"]
    forms.load_dropdown_options(page, [f])
    assert f["searches"] and not f["options"]  # a list to be searched, as without the buttons
    page.click("#sel")
    page.wait_for_timeout(100)
    assert page.evaluate(forms._OPTIONS_JS)[:2] == ["Afghanistan", "Åland Islands"]
    page.keyboard.press("Escape")
    assert forms._fill_combobox(page, f, "Canada") is None  # a button is called so as well
    assert page.locator("#sel").inner_text() == "Canada" and not page.title().startswith("9_")
    assert page.evaluate(forms._OPTIONS_JS) == []


def test_a_list_of_buttons_elsewhere_is_still_a_list(site):
    """Only Avature's own box of suggestions is left out: options may be buttons in a listbox at another site."""
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(PILLS.replace("SemanticSuggestions", "choices"))})
    assert page.evaluate(forms._OPTIONS_JS) == ["Advertising", "Algorithms", "Canada", "Apache"]


def untitled(n, words, *options, hidden=True, desc=True):
    """A question whose own title is empty but for its star, under a block of text of its own."""
    told = f"<div class='fieldSpec TextField' id=t{n}><div class='{'description WizardFieldDescription' if desc else 'x'}'>{words} <font>*</font></div><div class=tc_formField></div></div>" if words else ""
    return (f"{told}<div class='fieldSpec {'fieldSpec--label--hidden' if hidden else ''} RadioButtonListFormField isRequired'><fieldset role=presentation>"
            f"<legend class='requiredField WizardEmptyLabel' id=q{n}-label><span aria-hidden=true> *</span></legend><div id=q{n} role=radiogroup aria-required=true aria-labelledby=q{n}-label>"
            + "".join(f"<div class=cb><input type=radio name=q{n} id=q{n}_{i}><label for=q{n}_{i}>{o}</label></div>" for i, o in enumerate(options)) + "</div></fieldset></div>")


def test_the_words_of_a_question_can_stand_in_a_block_above_it(site):
    """Sandisk's "match score" consent and its privacy notice: both were read as questions without words, which stop the job."""
    consent = "I have read the <a href=/x>Notice</a> and I provide consent for my profile to be used in a match score. Opting out will still allow me to apply."
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard("<fieldset><div class='fieldSpec TextField'><div class=WizardFieldDescription>Consent Form</div></div>"
                                            + untitled(1, consent, "Yes", "No") + "<div></div>" + untitled(2, "I acknowledge that I have read the Privacy Notice.", "I Acknowledge") + "</fieldset>")})
    one, two = [f for f in forms.snapshot(page, None).fields if f["kind"] == "radio"]
    assert one["label"] == "I have read the Notice and I provide consent for my profile to be used in a match score. Opting out will still allow me to apply."
    assert one["required"] and one["options"] == ["Yes", "No"] and two["required"]
    assert (two["label"], two["options"]) == ("I acknowledge that I have read the Privacy Notice.", ["I Acknowledge"])


def test_a_question_without_words_near_it_still_has_none(site):
    """Another question's box, a title that isn't hidden, a block that isn't the site's own text: nothing is taken from there."""
    first = untitled(1, "Do you like tea?", "Yes", "No")
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard("<fieldset>" + first + untitled(2, "", "Yes", "No") + untitled(3, "Seen?", "Yes", "No", hidden=False)
                                            + untitled(4, "Seen?", "Yes", "No", desc=False) + "</fieldset>")})
    assert [f["label"] for f in forms.snapshot(page, None).fields if f["kind"] == "radio"] == ["Do you like tea?", "", "", ""]


def planned(site, monkeypatch, body, said, end="2026-07"):
    """What answers.plan puts into the boxes of `body` when the planner says `said` to each of them."""
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(body)})
    jobs = [{"company": "Acme Robots", "title": "Data Intern", "start": "2026-04", "end": end}, {"company": "Beta", "title": "Clerk", "start": "2025-06", "end": "2025-08"}]
    monkeypatch.setattr(answers, "structured_resume", lambda kind: {"experience": jobs, "education": []})
    monkeypatch.setattr(answers, "_shared_get", lambda key: None)
    monkeypatch.setattr(answers, "_shared_put", lambda key, a: None)
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "")
    fields = [f for f in forms.snapshot(page, None).fields if a.relevant(f)]
    llm = SimpleNamespace(json_chat=lambda system, user, max_tokens=0: {"answers": {f["id"]: {"value": said[f["label"]], "basis": "resume"} for f in fields}})
    done = answers.plan(fields, llm, ctx.profile, {"id": "1", "resume": "SDE", "company": "Acme", "title": "Data Intern", "url": JOB}, None)
    return {it.field["label"]: it.value for it in done.items}


@pytest.mark.parametrize("end, employer, position", [("2026-07", "N/A", "N/A"), ("present", "Acme Robots", "Data Intern")])
def test_a_required_box_for_the_present_job_gets_none_when_there_is_none(site, monkeypatch, end, employer, position):
    """Sandisk insists on both boxes: once cleared, the planner filled the ended internship in again."""
    body = "<label>Current Employer *<input required></label><label>Current Position *<input required></label><label>Current/Most Recent Employer *<input required></label>"
    got = planned(site, monkeypatch, body, {"Current Employer": "ACME ROBOTS", "Current Position": "Data Intern", "Current/Most Recent Employer": "Acme Robots"}, end)
    assert forms.norm(got["Current Employer"]) == forms.norm(employer) and got["Current Position"] == position
    assert got["Current/Most Recent Employer"] == "Acme Robots"  # asks for the last one as well


def test_what_else_is_said_about_the_present_job_stays(site, monkeypatch):
    body = "<label>Current Employer<input></label><label>Current Title *<input required></label>"
    assert planned(site, monkeypatch, body, {"Current Employer": "Acme Robots", "Current Title": "Graduate Student"}) == {"Current Title": "Graduate Student"}
    body = "<fieldset><label for=e id=e-label>Current Employer *</label><input id=e required aria-describedby=h><p id=h>If none, give your most recent employer</p></fieldset>"
    assert planned(site, monkeypatch, body, {"Current Employer": "Acme Robots"}) == {"Current Employer": "Acme Robots"}


@pytest.mark.parametrize("label, stays, becomes", [
    ("Annual Gross Salary Expectation", "38", "79040"), ("Hourly pay expectation", "38", "38"), ("Annual salary expectation", "80000", "80000")])
def test_the_hourly_figure_is_not_a_years_pay(site, monkeypatch, label, stays, becomes):
    monkeypatch.setattr(answers, "expected_pay", lambda profile: {"amount": 38, "per": "hour"})
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(f"<label>{label}<input id=pay value={stays}></label>")})
    ctx.profile = ctx.profile | {"posted_pay": {"amount": 38, "per": "hour"}}
    ctx.qa = [{"label": label, "value": "$38 per hour"}]
    a.check(page, forms.snapshot(page, None), ctx)
    assert page.input_value("#pay") == becomes and (ctx.qa[0]["value"] == "79040") is (becomes == "79040")


def test_a_list_for_several_answers_takes_them_all(site):
    """An employer: "select all that apply" got a single answer."""
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(
        "<label for=m>Which do you know (select all that apply)? *</label><select id=m multiple required><option>Python</option><option selected>SAS</option><option>SQL</option></select>")})
    f, = [f for f in forms.snapshot(page, None).fields if a.relevant(f)]
    assert (f["kind"], f["options"], f["value"], f["required"]) == ("checkbox", ["Python", "SAS", "SQL"], ["SAS"], True)
    assert forms.fill_field(page, f, [], None) is None and forms.fill_field(page, f, ["Python", "SQL"], None) is None
    assert page.locator("#m").evaluate("s => [...s.selectedOptions].map(o => o.text)") == ["Python", "SQL"]


def test_the_employers_own_site_is_a_source():
    assert answers.own_site_option("Maximus", ["Indeed", "Maximus_Website"]) == "Maximus_Website"
    assert answers.own_site_option("Delta", ["Delta Career Site", "Other"]) == "Delta Career Site"
    assert answers.own_site_option("NVIDIA", ["Kaggle", "NVIDIA.COM"]) == "NVIDIA.COM" and answers.own_site_option("PTC", ["Indeed", "PTC Corp Site"]) == "PTC Corp Site" and answers.own_site_option("NVIDIA", ["NVIDIA employee"]) is None
    assert answers.own_site_option("Acme", ["Other company website", "Acme employee referral"]) is None
    assert answers.own_site_option("Meijer", ["Direct Source", "Job Board: Circa", "JobRx", "jobs.meijer.com"]) == "jobs.meijer.com"
    cwan = "https://clearwateranalytics.wd1.myworkdayjobs.com/x/job/1"
    assert answers.own_site_option("CWAN", ["Glassdoor", "Clearwater Analytics Website"], cwan) == "Clearwater Analytics Website"
    assert answers.own_site_option("CWAN", ["Glassdoor Website", "Clearwater Website", "monster.com", "jobs.cwan.evil.com"], cwan) is None
    som = "https://som.wd5.myworkdayjobs.com/external/job/1"
    assert answers.own_site_option("Skidmore, Owings & Merrill (SOM)", ["CareerBuilder.com", "HotJobs.com", "SOM.com", "SOM Employee / Partner"], som) == "SOM.com"
    assert answers.own_site_option("Shaw Industries Group", ["ZipRecruiter", "Shawinc.jobs"], "https://shawinc.wd1.myworkdayjobs.com/1") == "Shawinc.jobs"
    assert answers.own_site_option("Shaw Industries Group", ["indeed.jobs", "Shawinc.jobs"], "https://example.com/1") is None
    assert answers.own_site_option("Skidmore, Owings & Merrill (SOM)", ["som.org"], som) is None and answers.own_site_option("Acme", ["jobs.com"], "https://jobs.icims.com/1") is None
    assert answers.own_site_option("Meijer", ["indeed.com", "meijer.jobboard.com"], "https://meijer.wd5.myworkdayjobs.com/1") is None


@pytest.mark.parametrize("company, options, url, gets", [
    ("halifaxhealth", ["Saw on Twitter feed", "Halifax Health Website"], "", "Halifax Health Website"), ("Bain Capital, LP", ["Bain Capital Website"], "https://baincapital.wd1.myworkdayjobs.com/x/1", "Bain Capital Website"),
    ("acmecorp", ["Simply HIred", "RLI Website"], "", "RLI Website"), ("Freddie Mac", ["Indeed.com", "Freddie Mac Talent Advisor", "Freddiemac.com/Careers"], "", "Freddiemac.com/Careers"), ("Baird", ["Indeed", "Bairdcareers.com"], "", "Bairdcareers.com"), ("Baird", ["Indeed", "Hubbardcareers.com", "Careers.com"], "", None),
    ("ACCIONA", ["Corporate Website Acciona Energía France", "Corporate Website Mostostal", "Corporate Website Acciona"], "", "Corporate Website Acciona"),
    ("SitusAMC", ["CareerBuilder", "SitusAMC Careers"], "", "SitusAMC Careers"), ("Taylor Morrison", ["Taylor Morrison Career Page(s)"], "", "Taylor Morrison Career Page(s)"),
    ("Pacific Coast Building Products", ["Agency", "Referral", "Website"], "", "Website"), ("Aramark", ["Internet Resources", "Our Website", "Referral"], "", "Our Website"),
    ("Nissan", ["Career Builder", "Career Website"], "", "Career Website"), ("Ardent Mills", ["Website - Indeed", "Website - Corporate Website"], "", "Website - Corporate Website"),
    # somebody else's site, or no site at all
    ("Adobe", ["Career Fair - Virtual", "Adobe Career Academy"], "", None), ("Elevance Health", ["Career Fair", "Former Associate"], "", None), ("KLA", ["Job Board: Facebook", "Social Network: X.com"], "", None),
    ("Acme", ["Acme", "Acme Employee", "Other Site", "Jobs", "Job Site", "Company Jobs", "Careers", "Other Company Website", "Google Website"], "", None),
    ("The Career Group", ["Group Website Jobs", "Career Fair Website"], "", None)])
def test_the_employers_own_site_however_it_is_written(company, options, url, gets):
    """The employer's own site was on most of the lists."""
    assert forms.own_site_option(company, options, url) == gets


def test_a_registration_page_whose_button_says_confirm(browser):
    """Cancel and Confirm under the new account's boxes."""
    from jobagent.apply import accounts
    page = browser.new_page()
    page.set_content("""<h1>Registration</h1><form><label>Email<input type="email"></label><label>Password<input type="password" autocomplete="new-password"></label>
      <label>Password confirmation<input type="password" autocomplete="new-password"></label><button type="reset">Cancel</button><button>Confirm</button></form>""")
    out = page.evaluate(accounts._FORMS_JS)
    assert out["register"] and out["register_button"] and page.locator('[data-ja-acc="new-go"]').inner_text() == "Confirm"


def test_a_box_whose_label_lies_under_something_is_ticked_itself(browser):
    """An employer."""
    from jobagent.apply import forms
    page = browser.new_page()
    page.set_content("""<div style="position:relative"><input type="checkbox" id="c" data-ja-id="f1"><label for="c">I agree</label>
      <div style="position:absolute;inset:0;background:#fff"></div></div>""")
    forms._set_input_checked(page, "f1")
    assert page.locator("#c").is_checked()


SEARCHED = """<label for=c id=c-label>Country/Region of citizenship *</label><div><select id=c class=select2-hidden-accessible
 style='position:absolute;width:1px;height:1px;border:0;padding:0'><option></option></select>
 <span class='select2-container' id=box><span class='select2-selection select2-selection--single' role=combobox aria-haspopup=true aria-required=true tabindex=0
 aria-labelledby=c-label id=sel>Select an option</span></span></div>
 <span class='select2-container' id=drop></span>
 <script>const ALL = [%s], sel = document.getElementById('sel'), drop = document.getElementById('drop');
 const li = (t, c) => `<li class='select2-results__option ${c || ''}' role=option>${t}</li>`;
 const PAGE = %d; let shown = PAGE, last = '';
 const show = (q) => { const hits = ALL.filter((t) => t.toLowerCase().startsWith(q.toLowerCase()));
   if (q !== last) shown = PAGE; last = q;
   drop.querySelector('ul').innerHTML = hits.slice(0, shown).map((t) => li(t)).join('') + (hits.length > shown ? li('Loading more results…', 'select2-results__option--load-more') : '') || li('No results found'); };
 const shut = () => { drop.innerHTML = ''; drop.classList.remove('select2-container--open'); };
 sel.onclick = () => { drop.classList.add('select2-container--open'); drop.innerHTML = "<input class='select2-search__field' type=search><ul class='select2-results__options' style='height:40px;overflow:auto' role=listbox></ul>";
   last = null; const ul = drop.querySelector('ul'); ul.onscroll = () => { if (ul.scrollTop && ul.scrollTop + ul.clientHeight >= ul.scrollHeight - 5) setTimeout(() => { shown += PAGE; show(last); }, 300); };
   show(''); const i = drop.querySelector('input'); let late; i.focus();
   i.oninput = () => { clearTimeout(late); late = setTimeout(() => { drop.querySelector('ul').innerHTML = li('Searching…', 'loading-results'); setTimeout(() => show(i.value), 200); }, 800); }; };
 drop.onclick = (e) => { if (!e.target.matches('li')) return; sel.textContent = e.target.textContent;
   document.getElementById('c').innerHTML = `<option value=1 selected>${e.target.textContent}</option>`; shut(); };
 document.onkeydown = (e) => { if (e.key === 'Escape') shut(); };</script>"""
COUNTRIES = ["Afghanistan", "Åland Islands", "Antarctica", "Antigua and Barbuda", "Argentina", "Armenia", "Aruba", "Australia", "Austria", "Azerbaijan",
             *(f"Country {n}" for n in range(60)), "Chile", "China", "Macao, China", "Sweden"]
RACES = ["American Indian", "Asian", "Black", "Hispanic", "Pacific Islander", "White", "Two or more races", "Prefer not to say"]


def searched(site, names, page_of=10):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(SEARCHED % (", ".join(f"'{n}'" for n in names), page_of))})
    f, = [f for f in forms.snapshot(page, None).fields if f["kind"] == "combobox"]
    forms.load_dropdown_options(page, [f])
    return page, f


def test_the_first_ten_are_not_the_whole_list(site):
    page, f = searched(site, COUNTRIES)
    assert f["searches"] and not f["options"]  # none of them is offered as if it were a choice of ten
    assert forms._fill_combobox(page, f, "China") is None
    assert page.locator("#sel").inner_text() == "China"
    now, = [f for f in forms.snapshot(page, None).fields if f["kind"] == "combobox"]
    assert now["value"] == "China"


def test_what_the_search_does_not_find_is_not_picked(site):
    page, f = searched(site, COUNTRIES)
    assert "找不到" in forms._fill_combobox(page, f, "Nanjing")
    assert page.locator("#sel").inner_text() == "Select an option"


def test_a_short_list_is_read_as_it_is(site):
    page, f = searched(site, ["Yes", "No"])
    assert f["options"] == ["Yes", "No"]
    assert forms._fill_combobox(page, f, "No") is None and page.locator("#sel").inner_text() == "No"


def test_a_box_turned_into_a_hidden_one_is_gone(site):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard("<label>Contact Number<input id=n></label>")})
    f, = [f for f in forms.snapshot(page, None).fields if f["label"].startswith("Contact")]
    assert forms.all_there(page, f)
    page.evaluate("document.getElementById('n').type = 'hidden'")
    assert not forms.all_there(page, f)


def test_a_box_for_digits_gets_no_sentence(site):
    """"Less than 1 year (about 3 months ...)" lost its letters and read 13 years."""
    from types import SimpleNamespace

    from jobagent.apply import runner
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard("<label>How many years of relevant experience do you have?<input id=n inputmode=decimal "
                                                                     "oninput=\"this.value = this.value.replace(/[^0-9.]/g, '')\"></label>")})
    f, = [f for f in forms.snapshot(page, None).fields if "years" in f["label"]]
    assert f["kind"] == "number"
    assert runner._put(page, f, SimpleNamespace(value="Less than 1 year (about 3 months)"), ctx, {}) and page.locator("#n").input_value() == ""
    assert runner._put(page, f, SimpleNamespace(value="1"), ctx, {}) is None and page.locator("#n").input_value() == "1"


def test_a_list_that_comes_three_at_a_time_is_read_to_its_end(site):
    """Only the first three races were read, and the question was said to have no answer."""
    page, f = searched(site, RACES, 3)
    assert f["options"] == RACES
    assert forms._fill_combobox(page, f, "Prefer not to say") is None and page.locator("#sel").inner_text() == "Prefer not to say"


def test_the_form_gone_from_its_own_address_is_sent(site):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": "<h1>Thank you for applying</h1>"})
    assert not a.is_success(forms.snapshot(page, None))  # nothing known about the form that was there
    a.page_no = "ApplicationForm 2"
    assert a.is_success(forms.snapshot(page, None))


@pytest.mark.parametrize("n, many", [(8, 3), (45, 5)])
def test_the_last_few_of_a_list_are_read_too(site, n, many):
    names = [f"Choice {i:02d}" for i in range(n)]
    assert searched(site, names, many)[1]["options"] == names


def test_us_dollars_are_not_a_coin(site):
    """"USD" picked "USD Coin"."""
    page, f = searched(site, [f"Money {i}" for i in range(70)] + ["USD Coin", "United States Dollar"])
    assert forms._fill_combobox(page, f, "USD") is None and page.locator("#sel").inner_text() == "United States Dollar"
    assert forms.best_option("USD", ["USD Coin", "Euro"]) is None and forms.best_option("USD", ["USD Coin", "US Dollar (USD)"]) == "US Dollar (USD)"
    assert forms.best_option("USD", ["CAD", "USD"]) == "USD" and forms.best_option("USD", ["USD - United States Dollar", "EUR"]) == "USD - United States Dollar"


def test_a_school_is_never_one_with_a_similar_name(site):
    page, f = searched(site, [f"College {i}" for i in range(70)] + ["Lincoln University of Health"])
    assert "找不到" in forms._fill_searched(page, f, "Lincoln University in St. Louis", True, None)
    page, f = searched(site, [f"College {i}" for i in range(70)] + ["Lincoln University of Health", "Lincoln University-St Louis"])
    assert forms._fill_searched(page, f, "Lincoln University in St. Louis", True, None) is None


def test_a_list_without_its_search_box_is_clicked(site):
    page, f = searched(site, ["Yes", "No", "Maybe"])
    page.add_style_tag(content=".select2-search__field { display: none !important }")
    assert forms._fill_combobox(page, f, "No") is None and page.locator("#sel").inner_text() == "No"


@pytest.mark.parametrize("label, said, want", [
    ("Expected hourly rate", "$25 per hour", "25"), ("Expected annual salary", "$25 per hour", ""), ("Salary", "$52,000 per year", "52000"),
    ("Years of experience", "Less than 1 year", ""), ("Pay", "$25 to $30 per hour", ""), ("Pay", "Negotiable", "")])
def test_the_one_figure_for_a_box_of_digits(label, said, want):
    assert runner._only_figure(label, said) == want


@pytest.mark.parametrize("label, value, stops", [
    ("Are you legally authorized to work in this country?", "I am authorized to work for any employer and do not require sponsorship", True),
    ("Are you authorized to work for any employer in the U.S.?", "No, I am not authorized to work for any employer", False),
    ("Are you authorized to work for any employer in the U.S. and do not need sponsorship?", "Yes", True)])
def test_a_not_elsewhere_takes_nothing_back(label, value, stops):
    profile = {"work_authorization": {"authorized_for_any_employer": False, "authorized_to_work_us": True, "requires_sponsorship_now_or_future": False}, "eeo": {}}
    assert bool(answers._sensitive_conflict({"kind": "combobox", "label": label}, value, profile)) is stops


@pytest.mark.parametrize("value, stops", [
    ("I am authorized to work in this country for any employer", True), ("I require sponsorship to work in this country", False),
    ("Yes", True), ("No", False)])
def test_never_for_any_employer_when_the_question_names_them_all(value, stops):
    """Four work statuses and no Yes / No, under a question that says "all employers"."""
    profile = {"work_authorization": {"authorized_for_any_employer": False, "authorized_to_work_us": True, "requires_sponsorship_now_or_future": False}, "eeo": {}}
    f = {"kind": "combobox", "label": "Are you authorized to work for all employers in the United States on a full-time basis, or only for your current employer?"}
    assert bool(answers._sensitive_conflict(f, value, profile)) is stops


# ------------------------------------------------------------------ a second password, for sites that find the first too short

@pytest.fixture
def second(monkeypatch):
    monkeypatch.setattr(accounts, "backup_password", lambda: "Longer-Horse-Battery-9")
    accounts._second_path().unlink(missing_ok=True)
    accounts._second_now.clear()
    yield "Longer-Horse-Battery-9"
    accounts._second_now.clear()
    accounts._second_path().unlink(missing_ok=True)


def test_the_second_password_stays_with_the_account_made_with_it(site, second):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": ""})
    here = a.site(ctx)
    assert accounts.switch_password(here, PASSWORD)
    accounts.remember(here, ADDRESS, "程序注册")
    accounts._second_now.clear()  # another run
    assert accounts.login(ctx, here) == (ADDRESS, second) and not accounts.switch_password(here, second)
    assert PASSWORD not in accounts._second_path().read_text() and second not in accounts._second_path().read_text()


def test_an_account_that_is_there_already_keeps_its_password(site, second):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": ""})
    here = a.site(ctx)
    accounts.remember(here, ADDRESS, "网站说已经注册过")
    assert not accounts.switch_password(here, PASSWORD) and accounts.login(ctx, here) == (ADDRESS, PASSWORD)


def test_one_password_may_be_the_start_of_the_other(site, monkeypatch):
    monkeypatch.setattr(accounts, "backup_password", lambda: "Alpha-9-Longer!42")
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": "<p>Alpha-9-Longer!42 and Alpha-9</p>"})
    assert "Longer" not in accounts.page_source(page, ("a@b.co", "Alpha-9"), "Alpha-9-Longer!42")
    said = accounts.bad_password(a.site(ctx), "password Alpha-9-Longer!42 is too weak", "Alpha-9")
    assert "Longer" not in said and "Alpha" not in said


def test_an_account_from_an_earlier_try_is_signed_in_to(site, monkeypatch):
    """An employer says so on its error page: it was taken for a posting that is gone, three times."""
    page, a, ctx = site("Error", {"Error": "<a href='/en_US/careers/Login'>Login</a><h1>An error has occurred</h1><p>Can't create user: There is an existing account with the email address you entered.</p>"})
    here, opened = a.site(ctx), []
    a.new_account, ctx.resume_step, ctx.qa = (here, ADDRESS), True, [{"label": "First Name", "value": "Alex"}]
    monkeypatch.setattr(adapters.Adapter, "open", lambda self, *x: opened.append(1))
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is True
    assert opened and accounts.known(here, ADDRESS) and a.new_account is None
    assert not ctx.resume_step and ctx.qa == []  # the site kept nothing: the resume is given again
    with pytest.raises(Failed, match="Page not found"):  # the same page without a new account
        a.handle_auth(page, forms.snapshot(page, None), ctx)


THERE = "<a href='/en_US/careers/Login'>Login</a><h1>An error has occurred</h1><p>Can't create user: There is an existing account with the email address you entered.</p>"


@pytest.mark.parametrize("right", [True, False])
def test_from_the_error_page_to_the_sign_in_and_back(site, right):
    """An employer's own way: /Error, the posting, /Job-Application, /Login?, then the form. With another password on that account it ends there."""
    go = "location='ApplicationForm'" if right else "document.querySelector('p').innerText = 'Invalid username or password'"
    page, a, ctx = site("Error", {
        "Error": THERE, "7": f"<a href='{K}Job-Application?folderId=7'>Apply now</a>",
        "Job-Application": f"<a href='{K}Login'>Login</a><form id=manualRegisterMethodsForm><label>From Device<input type=file></label></form>",
        "Login": f"<form><p></p><label>Email<input type=email></label><label>Password<input type=password></label><button type=button onclick=\"{go}\">Login</button></form>",
        "ApplicationForm": "<a href='MyProfile'>My profile</a>" + wizard(NAME)})
    a.new_account, seen = (a.site(ctx), ADDRESS), []
    try:
        for _ in range(9):
            seen.append(page.url.rsplit("/", 1)[-1].split("?")[0])
            if not a.handle_auth(page, forms.snapshot(page, None), ctx):
                break
        assert right and seen[-1] == "ApplicationForm"
    except Blocked as e:
        assert not right and "登录不" in str(e)
    assert seen[:3] == ["Error", "Job-Application", "Login"] and len(seen) <= 5


def test_the_present_job_is_cleared_again_after_starting_over(site, monkeypatch):
    """The resume is given once more, so the site reads it once more: "Current Employer" is the past internship again."""
    monkeypatch.setattr(ats_avature_form, "structured", lambda kind: {"experience": [{"company": "Acme Robots", "title": "Data Intern", "end": "2026-07"}]})
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(NOW), "Error": THERE})
    monkeypatch.setattr(adapters.Adapter, "open", lambda self, *x: page.goto(K + "ApplicationForm"))
    assert a.prepare(page, ctx) and page.input_value("#e") == ""
    page.goto(K + "Error")
    a.new_account = a.site(ctx), ADDRESS
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is True and page.input_value("#e") == "ACME ROBOTS"
    a.prepare(page, ctx)
    assert page.evaluate("[e.value, p.value, c.value]") == ["", "", "Acme Robots"]


@pytest.mark.parametrize("tried", [False, True])
def test_starting_over_happens_once(site, monkeypatch, tried):
    """No sign-in link, or one whose password is refused: the form was filled, the account asked for and refused, again and again to step 25."""
    page, a, ctx = site("Error", {"Error": THERE})
    here, opened = a.site(ctx), []
    monkeypatch.setattr(adapters.Adapter, "open", lambda self, *x: opened.append(1))
    accounts._state(ctx, here).signin_tried = tried
    with pytest.raises(Blocked, match="已经有这个邮箱的账号"):
        for _ in range(2):
            a.new_account = here, ADDRESS
            a.handle_auth(page, forms.snapshot(page, None), ctx)
    assert len(opened) == (0 if tried else 1) and accounts.known(here, ADDRESS)


def test_a_menu_on_the_error_page_is_no_account(site, monkeypatch):
    """"Already registered?" stands above every page. Taken for an answer, the employer would be kept as one with an account for good."""
    page, a, ctx = site("Error", {"Error": "<nav>Already registered? <a href='/en_US/careers/Login'>Log in</a></nav><h1>An error has occurred</h1><p>Page not found</p>"})
    a.new_account = a.site(ctx), ADDRESS
    monkeypatch.setattr(adapters.Adapter, "open", lambda self, *x: None)
    with pytest.raises(Failed, match="Page not found"):
        a.handle_auth(page, forms.snapshot(page, None), ctx)
    assert not accounts.accounts()


def test_the_link_in_the_email_comes_before_the_rest_of_the_form(site, monkeypatch):
    """The account was made, and "no application form on this page" was all the program said."""
    page, a, ctx = site("Home", {"Home": "<p>Your account has been successfully created.</p><p>To activate your account and continue, please verify your email address using the link in the validation email we just sent.</p>"})
    here, done = a.site(ctx), []
    a.new_account = here, ADDRESS
    monkeypatch.setattr(accounts, "_verify", lambda page, ctx, site, st, back="": done.append((st.created, st.since)))
    monkeypatch.setattr(adapters.Adapter, "open", lambda self, *x: done.append("open"))
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is True
    assert done[0][0] and done[0][1] and done[1] == "open" and accounts.known(here, ADDRESS) and a.new_account is None


UNDER = ("<label>Password<input type=password aria-invalid=true aria-describedby='d e-errorMessage' value=Correct-Horse-9></label><p id=d>Your password must: have 10 characters</p>"
         "<p id=e-errorMessage>(!) The password doesn't meet the security requirements: Have at least 12 characters</p><label>Password confirmation<input type=password></label>")


def test_the_applicants_second_password_is_tried_once(site, second):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(UNDER)})
    here = a.site(ctx)
    a.new_account = here, ADDRESS
    assert a._account_made(page, ctx, here) is False  # on with this page: prepare() enters the other one
    a.prepare(page, ctx)
    assert page.locator("input[type=password]").evaluate_all("es => es.map(e => e.value)") == [second] * 2
    assert accounts.login(ctx, here) == (ADDRESS, second) and accounts.login(ctx, accounts.Site("x", "avature:other")) == (ADDRESS, PASSWORD)
    assert not accounts._second_path().exists()  # nothing is written down before there is an account
    with pytest.raises(Blocked, match="密码不符合") as e:  # refused as well: nothing else to try, and neither is shown
        a._account_made(page, ctx, here)
    assert second not in str(e.value) and accounts.login(ctx, here) == (ADDRESS, PASSWORD)  # better ones may be written down later


def test_without_a_second_password_it_is_the_persons(site, monkeypatch):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(UNDER)})
    a.new_account = a.site(ctx), ADDRESS
    with pytest.raises(Blocked, match="password2"):
        a._account_made(page, ctx, a.site(ctx))


def test_the_second_password_is_read_and_masked(site, tmp_path):
    f = tmp_path / "credentials.txt"
    f.write_text("email: a@b.co\npassword: one\npassword2: Two-22\n")
    assert runner.read_backup_password(f) == "Two-22" and runner.read_credentials(f) == ("a@b.co", "one")
    f.write_text("email: a@b.co\npassword: one\npassword2:\nnote: x\n")
    assert runner.read_backup_password(f) == ""
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": "<p>one Two-22</p>"})
    assert "Two-22" not in accounts.page_source(page, ("a@b.co", "one"), "Two-22")


THIRD = "qv7Wm!2zKp9xTb4Rj"


@pytest.fixture
def third(second, monkeypatch):
    """An employer and Jacobs refuse both."""
    monkeypatch.setattr(accounts, "third_password", lambda: THIRD)
    accounts._third_path().unlink(missing_ok=True)
    accounts._third_now.clear()
    yield THIRD
    accounts._third_now.clear()
    accounts._third_path().unlink(missing_ok=True)


def test_the_third_password_comes_after_the_second(site, second, third):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": wizard(UNDER)})
    here, typed = a.site(ctx), lambda: page.locator("input[type=password]").evaluate_all("es => es.map(e => e.value)")
    a.new_account = here, ADDRESS
    for now in (second, third):
        assert a._account_made(page, ctx, here) is False
        a.prepare(page, ctx)
        assert typed() == [now] * 2 and accounts.login(ctx, here) == (ADDRESS, now)
    assert accounts.login(ctx, accounts.Site("x", "avature:other")) == (ADDRESS, PASSWORD)
    assert not accounts._second_path().exists() and not accounts._third_path().exists()
    with pytest.raises(Blocked, match="密码不符合") as e:
        a._account_made(page, ctx, here)
    assert not any(p in str(e.value) for p in (PASSWORD, second, third)) and "password3" not in str(e.value)
    assert accounts.login(ctx, here) == (ADDRESS, PASSWORD)


def test_the_third_password_stays_with_the_account_made_with_it(site, second, third, monkeypatch):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": ""})
    here, other = a.site(ctx), accounts.Site("x", "avature:other")
    assert accounts.switch_password(here, PASSWORD) and accounts.switch_password(here, second)
    accounts.remember(here, ADDRESS, "程序注册")
    assert not accounts._second_now and not accounts._third_now  # another run
    assert accounts.login(ctx, here) == (ADDRESS, third) and not accounts.switch_password(here, third) and accounts.login(ctx, here) == (ADDRESS, third)
    assert accounts.switch_password(other, PASSWORD)  # one that will do with the second keeps the second
    accounts.settled(other)
    assert accounts.login(ctx, other) == (ADDRESS, second) and accounts._listed(accounts._third_path()) == {here.key}
    assert not any(p in f.read_text() for p in (PASSWORD, second, third) for f in (accounts._second_path(), accounts._third_path()))


def test_sites_with_the_second_password_keep_it_when_a_third_is_written_down(site, second, third):
    """second_password.json as it was before there was a third."""
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": ""})
    here = a.site(ctx)
    accounts._second_path().write_text(json.dumps([here.key]))
    assert accounts.login(ctx, here) == (ADDRESS, second)


def test_a_third_password_without_a_second(site, third, monkeypatch):
    monkeypatch.setattr(accounts, "backup_password", lambda: "")
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": ""})
    here = a.site(ctx)
    assert accounts.switch_password(here, PASSWORD) and accounts.login(ctx, here) == (ADDRESS, third) and not accounts.switch_password(here, third)
    assert accounts.login(ctx, here) == (ADDRESS, PASSWORD)


def test_with_two_passwords_refused_the_person_is_told_about_a_third(site, second, monkeypatch):
    monkeypatch.setattr(accounts, "third_password", lambda: "")
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": ""})
    said = accounts.bad_password(a.site(ctx), f"{second} is too weak", second)
    assert "password3" in said and second not in said


def test_the_third_password_is_read_and_masked(site, tmp_path, second, third):
    f = tmp_path / "credentials.txt"
    f.write_text("email: a@b.co\npassword: one\npassword2: Two-22\npassword3: Three-333\n")
    assert [runner.read_backup_password(f, n) for n in (2, 3)] == ["Two-22", "Three-333"] and runner.read_credentials(f) == ("a@b.co", "one")
    f.write_text("email: a@b.co\npassword: one\npassword2: Two-22\npassword3:\nnote: x\n")
    assert [runner.read_backup_password(f, n) for n in (2, 3)] == ["Two-22", ""]
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": f"<p>one {second} {third}</p>"})
    source = accounts.page_source(page, ("a@b.co", PASSWORD), *accounts.spare_passwords())
    assert second not in source and third not in source
    assert third not in accounts._quiet(f"password {third} is too weak", PASSWORD)


# ------------------------------------------------------------------ what counts as sent

@pytest.mark.parametrize("at, body, sent", [
    ("Success", "<h1>Thank you for applying</h1>", True),
    ("Home", "<h1>Thank you for your interest in Acme.</h1><a href=x>Search jobs</a>", False),
    ("Home", "<h1>Your application has been received.</h1>", True),
    ("Home", "<h1>Thank you for your interest in Acme. See the jobs you have applied for.</h1>", False),
    ("Profile", "<p>Data Intern: Incomplete</p><p>Analyst: Application submitted 12/20</p>", False),
    ("Confirmation2", wizard("<p>Thank you for your application. One last step: certify.</p>", button="I certify and send"), False),
    ("Home", "<p>We have received your application.</p>", True), ("Home", "<p>Submission successful</p>", True),
    ("Home", "<p>Thank you for taking the time to apply!</p>", True), ("Thanks", "<p>Thank you</p>", True),
    ("ApplicationForm5", wizard("<p>Thank you for your application so far.</p><label>City<input required></label>", button="Save and finish"), False),
    ("ApplicationForm5", wizard("<p>Thank you for applying. Read the terms below.</p>", button="Save and finish"), False),
    ("AdditionalQuestions2", wizard("<p>Thank you for applying</p>", button="Save and finish"), False)])
def test_only_the_sites_own_word_counts_as_sent(site, at, body, sent):
    page, a, ctx = site(at, {at: body})
    assert a.is_success(forms.snapshot(page, None)) is sent


def test_a_draft_under_a_folder_number_is_found_too(site):
    page, a, ctx = site("Profile", {"Profile": f"<a href='{K}ApplicationForm4?folderId=309497'>Not complete</a><a href='{K}ApplicationForm4?folderId=1'>Not complete</a>"})
    from jobagent.apply import ats_avature
    assert page.evaluate(ats_avature._DRAFT_JS, "309497").endswith("ApplicationForm4?folderId=309497") and not page.evaluate(ats_avature._DRAFT_JS, "5")


def test_please_specify_after_the_source_question_names_the_source():
    """"Other", and then N/A under it. The same words after another question stay as they are."""
    fields = [{"id": "1", "kind": "combobox", "label": "How did you hear about Two Sigma?"}, {"id": "2", "kind": "text", "label": "Please specify."},
              {"id": "3", "kind": "combobox", "label": "School"}, {"id": "4", "kind": "text", "label": "Please specify."}]
    plan = answers.Plan()
    plan.items = [answers.Item(f, v, "default") for f, v in zip(fields, ("Other", "N/A", "Other", "N/A"))]
    answers._one_source(plan, fields, {"defaults": {"how_did_you_hear_other": "Online job board"}})
    assert [it.value for it in plan.items] == ["Other", "Online job board", "Other", "N/A"]


def test_with_an_account_the_login_at_the_top_comes_first(site):
    """The ways to apply had no sign-in of their own, and the form then said "There's an existing record with that email."."""
    page, a, ctx = site("ApplicationMethods", {"ApplicationMethods": f"<a href='{K}Login'>Login</a><a href='Register?folderId=7'>Self-complete</a>",
                                              "Login": "<form><label>Email<input name=u></label><label>Password<input type=password></label><button>Log in</button></form>"})
    here = a.site(ctx)
    assert not a._sign_in_first(page, ctx, here)  # no account yet: on with the form
    accounts.remember(here, ADDRESS, "程序注册")
    assert a._sign_in_first(page, ctx, here) and page.url.endswith("/Login")
    assert accounts._EXISTS.search("There's an existing record with that email.")


def test_please_specify_that_comes_up_only_after_other_was_picked():
    page = [{"id": "1", "kind": "combobox", "label": "How did you hear about Two Sigma?", "value": "Other"}, {"id": "2", "kind": "text", "label": "Please specify."}]
    plan = answers.Plan()
    plan.items = [answers.Item(page[1], "N/A", "default")]
    answers._one_source(plan, page, {"defaults": {"how_did_you_hear_other": "Online job board"}})
    assert plan.items[0].value == "Online job board"


def test_a_draft_offered_on_the_posting_is_gone_on_with(site):
    """Signed in, the posting has "Complete application" where Apply was."""
    page, a, ctx = site("JobDetail/7", {"7": f"<p>Your application for this job is not complete</p><a href='{K}ContinueApplication?folderId=7'>Complete application</a>",
                                        "ContinueApplication": f"<script>location.replace('{K}ApplicationForm4?folderId=7')</script>", "ApplicationForm4": wizard(NAME), "ApplicationForm2": wizard(NAME)})
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is True
    page.wait_for_timeout(300)
    assert "/ApplicationForm" in page.url and a.drafted


def test_a_draft_on_the_posting_starts_with_the_resume_where_it_can(site):
    page, a, ctx = site("JobDetail/7", {"7": f"<a href='{K}ContinueApplication?folderId=7'>Complete application</a>", "ApplicationMethods": "<label>Resume<input type=file></label>"})
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is True and page.url.endswith("/ApplicationMethods?folderId=7") and a.drafted


def test_a_draft_offered_as_the_form_itself_starts_with_the_resume_too(site):
    """Its "Complete Application" leads to the fourth step of five. An "Apply" to the same address is no draft."""
    page, a, ctx = site("JobDetail/7", {"7": f"<a href='{K}ApplicationForm?jobId=7'> Complete Application </a>", "ApplicationMethods": "<label>Resume<input type=file></label>"})
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is True and page.url.endswith("/ApplicationMethods?jobId=7") and a.drafted
    page.set_content(f"<a href='{K}ApplicationForm?jobId=7'>Apply</a>")
    fresh = adapters.adapter_for("avature", JOB)
    assert fresh.handle_auth(page, forms.snapshot(page, None), ctx) is not True and not fresh.drafted


KNOWN = ("<h1>Thank you for your interest in Acme.</h1><p>Alex, since you have already submitted your personal information, the application process will be simpler. "
         "After clicking Apply, you'll also have the option to upload an updated resume.</p><a href='{0}ApplicationMethods?jobId=7'>Apply</a><a href='{0}Profile'>My Profile</a>").format(K)


@pytest.mark.parametrize("words, goes_on", [(KNOWN, True), (f"<h1>Thank you for applying.</h1><a href='{K}ApplicationMethods?jobId=9'>Apply</a>", False)])
def test_the_page_that_greets_a_known_applicant_is_gone_through_once(site, words, goes_on):
    """An employer's second posting: Apply led to a page with an Apply of its own, and the program saw no form."""
    page, a, ctx = site("ApplicationConfirmation?jobId=7", {"ApplicationConfirmation": words, "ApplicationMethods": "<label>Resume<input type=file></label>"})
    assert not a.is_success(forms.snapshot(page, None)) or not goes_on
    assert (a.handle_auth(page, forms.snapshot(page, None), ctx) is True and "/ApplicationMethods" in page.url) == goes_on
    if goes_on:
        page.goto(K + "ApplicationConfirmation?jobId=7")
        assert a.handle_auth(page, forms.snapshot(page, None), ctx) is not True


@pytest.mark.parametrize("shown, noted", [("CV / Resume * <b>Resume_Alex_SDE.pdf</b>", 1), ("CV / Resume *", 0)])
def test_the_resume_a_draft_already_has_is_noted_by_its_name(site, tmp_path, shown, noted):
    page, a, ctx = site("ApplicationForm2", {"ApplicationForm2": wizard(f"<div>{shown}</div>" + NAME)}, resume_pdf=tmp_path / "Resume_Alex_SDE.pdf")
    for _ in range(2):
        a._resume_there(page, ctx)
    assert [q["value"] for q in ctx.qa] == ["resume"] * noted


def test_a_draft_without_its_own_addresses_goes_back_step_by_step(site):
    step = lambda at, to: bar(at) + wizard(NAME, at=at) + f"<button onclick=\"location.href='{K}{to}'\">&lt; Previous</button>"  # noqa: E731
    page, a, ctx = site("JobDetail/7", {"7": f"<a href='{K}ContinueApplication?folderId=7'>Complete application</a>", "ContinueApplication": step(3, "Two"), "Two": step(2, "One"), "One": step(1, "Zero")})
    assert a.handle_auth(page, forms.snapshot(page, None), ctx) is True
    assert page.url.endswith("/One")


@pytest.mark.parametrize("label, said, want", [
    ("How many years of experience do you have?", "10 months", ""), ("Expected monthly salary", "$25 per hour", ""), ("Notice period (days)", "2 weeks", ""),
    ("How many years of experience do you have?", "3 years", "3"), ("Expected pay", "$25 per hour", "25"), ("Notice period", "2 weeks", "")])
def test_a_figure_in_another_unit_is_no_answer(label, said, want):
    assert runner._only_figure(label, said) == want


def test_please_specify_the_llm_left_open_is_answered_too():
    page = [{"id": "1", "kind": "combobox", "label": "How did you hear about us?", "value": "Other"}, {"id": "2", "kind": "text", "label": "Please specify.", "required": True}]
    plan = answers.Plan()
    plan.unknown = ["Please specify."]
    answers._one_source(plan, page, {"defaults": {"how_did_you_hear_other": "Online job board"}})
    assert not plan.unknown and [it.value for it in plan.items] == ["Online job board"]


@pytest.mark.parametrize("asks, before, said, want", [
    ("If Other, please explain:", "How did you hear about this position?", ["Other"], "Online job board"), ("If you selected Other, please specify", "How did you hear about us?", "Other", "Online job board"),
    ("If Other, please explain:", "Which job site?", "Other", "N/A"), ("If Other, please explain:", "How did you hear about this position?", ["Job Sites (e.g. Indeed)"], "N/A"),
    ("Please explain any gaps", "How did you hear about this position?", "Other", "N/A")])
def test_if_other_please_explain_names_the_source_too(asks, before, said, want):
    """N/A under its Other, and the last check stopped it."""
    page = [{"id": "1", "kind": "checkbox_group", "label": before}, {"id": "2", "kind": "text", "label": asks, "required": True}]
    plan = answers.Plan()
    plan.items = [answers.Item(page[0], said, "fact"), answers.Item(page[1], "N/A", "default")]
    answers._one_source(plan, page, {"defaults": {"how_did_you_hear_other": "Online job board"}})
    assert plan.items[1].value == want


def test_a_title_that_offers_mr_is_not_a_job_title():
    """"Data Product Intern" for a list of Miss/Mrs., Mr., Dr."""
    from jobagent.apply import resume_fill
    data = {"experience": [{"company": "Acme", "title": "Data Intern"}], "education": []}
    company = {"id": "c", "kind": "text", "label": "Company", "nth": 0}
    asked = lambda options: {"id": "t", "kind": "combobox", "label": "Title", "nth": 0, "options": options}  # noqa: E731
    assert "t" not in resume_fill.resolve([company, asked(["Miss/Mrs.", "Mr.", "Mr./Mrs.", "Dr.", "Prof."])], data)
    assert resume_fill.resolve([company, asked([])], data)["t"] == "Data Intern"


@pytest.mark.parametrize("note, plain", [("Please enter 10 numeric character phone number. ie. 9045556789", True), ("Digits only", True), ("Format: (904) 555-6789", False), ("", False)])
def test_a_phone_box_that_wants_ten_digits_gets_them(note, plain):
    """Sent back for "(314) 555-0100"."""
    profile = config.profile()
    got = answers._deterministic({"id": "1", "kind": "tel", "label": "Mobile Number", "note": note, "required": True}, profile, None).value
    phone = profile["contact"]["phone"]
    assert got == ("".join(c for c in phone if c.isdigit()) if plain else phone)


def test_a_file_saved_earlier_is_not_yet_this_applications(site, tmp_path):
    page, a, ctx = site("ApplicationForm", {"ApplicationForm": "<select><option>Upload a new file</option><option>Resume_Alex.pdf</option></select><input type=file>"})
    assert not runner._uploaded(page, tmp_path / "Resume_Alex.pdf")
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<span>Resume_Alex.pdf</span>')")
    assert runner._uploaded(page, tmp_path / "Resume_Alex.pdf")


def test_the_password_goes_to_no_other_site(site):
    """"Employee login" at the top led to another site, and the password was typed there."""
    page, a, ctx = site("ApplicationMethods", {"ApplicationMethods": "<a href='https://other.test/Login'>Employee login</a>", "Login": f"<form>{PASSWORDS}</form>"})
    here = a.site(ctx)
    accounts.remember(here, ADDRESS, "程序注册")
    assert not a._sign_in_first(page, ctx, here) and "acme.test" in page.url
    page.goto("https://other.test/Login")
    with pytest.raises(Blocked, match="别的网站"):
        a.handle_auth(page, forms.snapshot(page, None), ctx)
    assert page.locator("input[type=password]").first.input_value() == ""


def test_a_draft_with_another_resume_stops(site, tmp_path):
    page, a, ctx = site("ApplicationForm2", {"ApplicationForm2": wizard("<div>CV / Resume * <b>Resume_Alex_AIE.docx</b></div>" + NAME)}, resume_pdf=tmp_path / "Resume_Alex_SDE.pdf")
    a.drafted = True
    with pytest.raises(Failed, match="AIE"):
        a._resume_there(page, ctx)


SECOND = "ApplicationAdditionalQuestions?jobId=7"
HELD = "<li><span>Resume:</span> <a href='/file/1' title='Download'>Resume_Alex_SDE.pdf</a></li>"


@pytest.mark.parametrize("profile, noted", [
    (HELD, 1), ("<p>Resume_Alex_SDE.pdf (80 KB, 12/30/2026)</p>", 1), ("<button>Download Resume_Alex_SDE.pdf</button>", 1), ("<p>Resume: Resume_Alex_SDE.pdf</p><p>Cover_Letter_Alex.pdf</p>", 1),
    ("<p>You applied for Data Intern on 12/30/2026</p>", 0),                             # an earlier application is no proof
    ("<p>We accept .pdf and .docx</p>", 0), ("<a href='/en_US/careers/EditProfile?id=1'>Edit my resume</a>", 0),
    ("<form><input type=password></form>" + HELD, 0)])                                   # signed out by now
def test_the_resume_the_account_holds_is_noted_only_by_its_name(site, tmp_path, profile, noted):
    """The second application starts at the employer's questions, and the last check saw no resume."""
    page, a, ctx = site(SECOND, {"ApplicationAdditionalQuestions": f"<a href='{K}Profile' style='display:none'>My profile</a>" + wizard(NAME, after="Success"), "Profile": profile}, resume_pdf=tmp_path / "Resume_Alex_SDE.pdf")
    page.locator("#n").fill("Alex")
    for _ in range(2):
        a.check(page, forms.snapshot(page, None), ctx)
    assert [(q["kind"], q["value"], q["basis"]) for q in ctx.qa] == [("file", "resume", "kept")] * noted
    assert page.locator("#n").input_value() == "Alex" and "/ApplicationAdditionalQuestions" in page.url and len(page.context.pages) == 1


@pytest.mark.parametrize("profile", ["<p>Resume_Alex_AIE.pdf</p>", "<p>Old_Resume_Alex_SDE.pdf</p>", HELD + "<p>Resume_Alex_AIE.docx</p>"])
def test_another_resume_in_the_account_stops(site, tmp_path, profile):
    page, a, ctx = site(SECOND, {"ApplicationAdditionalQuestions": wizard(NAME, after="Success"), "Profile": profile}, resume_pdf=tmp_path / "Resume_Alex_SDE.pdf")
    with pytest.raises(Failed, match="该用 Resume_Alex_SDE.pdf"):
        a.check(page, forms.snapshot(page, None), ctx)
    assert not ctx.qa


TWICE = ("<button title='Open Resume_Alex_SDE.pdf'>Open Resume_Alex_SDE.pdf</button><button>Preview Resume_Alex_SDE.pdf</button><span>Resume_Alex_SDE.pdf</span>"
         "<input type=hidden value='aq/resume_alex_sde-wdhDKSf8Oxa8lDjh.pdf'><input type=hidden value='dz/resume_alex_sde-8A-LCRQQ6INJBMNg.pdf'>")
ONCE = TWICE.replace("dz/resume_alex_sde-8A-LCRQQ6INJBMNg.pdf", "")


@pytest.mark.parametrize("profile, how, made, noted", [
    (ONCE, "", 0, 1),                      # one file: which version it is, _went_up_here says
    (TWICE, "程序注册", 1, 1),              # the account is younger than this version of the resume, and so is everything in it
    (TWICE, "程序注册", -1, 0),             # one of the two may be the old version
    (TWICE, "网站说已经注册过", 1, 0), (TWICE, "登录成功", 1, 0), (TWICE, "", 0, 0)])  # somebody else may have uploaded there earlier
def test_the_sites_own_names_for_the_file_are_that_file(site, tmp_path, profile, how, made, noted):
    """"Open …" and "Preview …" are the words on its buttons, aq/… and dz/… the names it keeps the file under, one for each of the two
    boxes the first application uploaded it to."""
    pdf = tmp_path / "Resume_Alex_SDE.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    page, a, ctx = site(SECOND, {"ApplicationAdditionalQuestions": wizard(NAME, after="Success"), "Profile": profile}, resume_pdf=pdf)
    if how:
        accounts.remember(a.site(ctx), ADDRESS, how)
        at = datetime.fromisoformat(accounts.accounts()[a.site(ctx).key]["since"]).timestamp() - made * 3600
        os.utime(pdf, (at, at))
    a.check(page, forms.snapshot(page, None), ctx)
    assert [(q["kind"], q["value"], q["basis"]) for q in ctx.qa] == [("file", "resume", "kept")] * noted


@pytest.mark.parametrize("name, same", [
    ("aq/resume_alex_sde-wdhDKSf8Oxa8lDjh.pdf", True), ("dz/resume_alex_sde-8A-LCRQQ6INJBMNg.pdf", True),
    ("aq/resume_alex_sde_data_science-wdhDKSf8Oxa8lDjh.pdf", False), ("aq/resume_alex-wdhDKSf8Oxa8lDjh.pdf", False), ("aq/resume_alex_sde-wdhDKSf8Oxa8lDjh.docx", False),
    ("aq/resume_alex_sde-data_engineering.pdf", False), ("aq/resume_alex_sde-data-engineerin2.pdf", False),  # words, not random signs
    ("resume_alex_sde-wdhDKSf8Oxa8lDjh.pdf", False), ("Resume_Alex_SDE.pdf", False), ("aq/resume_alex_sde-v2.pdf", False)])
def test_which_stored_names_are_this_resume(name, same):
    assert ats_avature_form._stored_as(name, "Resume_Alex_SDE.pdf") is same


@pytest.mark.parametrize("other", ["<p>Open Resume_Alex_AIE.pdf</p>", "<input type=hidden value='dz/resume_alex_aie-8A-LCRQQ6INJBMNg.pdf'>", "<p>Old Resume_Alex_SDE.pdf</p>"])
def test_the_name_of_another_resume_among_them_stops(site, tmp_path, other):
    page, a, ctx = site(SECOND, {"ApplicationAdditionalQuestions": wizard(NAME, after="Success"), "Profile": TWICE + other}, resume_pdf=tmp_path / "Resume_Alex_SDE.pdf")
    with pytest.raises(Failed, match="该用 Resume_Alex_SDE.pdf"):
        a.check(page, forms.snapshot(page, None), ctx)
    assert not ctx.qa


def test_the_account_is_not_asked_while_a_page_follows_or_the_resume_went_up(site, tmp_path):
    asked = []
    for after, qa in (("AdditionalQuestions2", []), ("Success", [{"kind": "file", "value": "resume", "label": "Resume"}])):
        page, a, ctx = site(SECOND, {"ApplicationAdditionalQuestions": wizard(NAME, after=after), "Profile": HELD}, resume_pdf=tmp_path / "Resume_Alex_SDE.pdf", qa=qa)
        page.on("request", lambda r: asked.append(r.url))
        a.check(page, forms.snapshot(page, None), ctx)
    assert not any("/Profile" in u for u in asked)


@pytest.mark.parametrize("drafted", [True, False])
@pytest.mark.parametrize("said", ["Attach your resume as a .pdf", "Please have your resume ready (max 5 MB, .pdf or .docx)", "Upload resume on the next page. Accepted formats: .doc, .docx, .pdf"])
def test_words_about_file_types_are_not_a_resume(site, tmp_path, said, drafted):
    page, a, ctx = site("ApplicationForm2", {"ApplicationForm2": wizard(f"<div>{said}</div>" + NAME)}, resume_pdf=tmp_path / "Resume_Alex_SDE.pdf")
    a.drafted = drafted
    a._resume_there(page, ctx)
    assert not ctx.qa


@pytest.mark.parametrize("job, at, ok", [
    ("https://siemens.avature.net/externaljobs/JobDetail/1", "https://jobs.siemens.com/en_US/externaljobs/Login", True),
    ("https://siemens.avature.net/externaljobs/JobDetail/1", "https://jobs.siemens.com.evil.test/Login", False),
    ("https://siemens.avature.net/externaljobs/JobDetail/1", "https://jobs.notsiemens.com/Login", False),
    ("https://siemens.avature.net/externaljobs/JobDetail/1", "https://siemens.evil.com/Login", False),
    ("https://siemens.avature.net/externaljobs/JobDetail/1", "http://jobs.siemens.com/Login", False),
    ("https://siemens.avature.net/externaljobs/JobDetail/1", "https://siemens.top/Login", False),
    ("https://uop.avature.net/careers/JobDetail/1", "https://www.uop.com/Login", False), ("https://delta.avature.net/en_US/careers/JobDetail/1", "https://www.delta.com/Login", False),
    ("https://careers.avature.net/JobDetail/1", "https://careers.com/Login", False), ("https://uop.avature.net/careers/JobDetail/1", "https://www.uop.com/careers/Login", False), ("https://siemens.avature.net/externaljobs/JobDetail/1", "https://jobs.siemens.com/externaljobs/Login?jobId=1", True),
    ("https://careers.twosigma.com/careers/JobDetail/1", "https://careers.twosigma.com/careers/Login", True),
    ("https://careers.twosigma.com/careers/JobDetail/1", "https://careers.com/Login", False),
    ("https://twosigma.avature.net/careers/JobDetail/1", "https://careers.twosigma.com/careers/Login", True),  # Its form was filled without an account
    ("https://twosigma.avature.net/careers/JobDetail/1", "https://www.twosigma.com/careers/Login", False),
    ("https://uop.avature.net/careers/JobDetail/1", "https://careers.twosigma.com/careers/Login", False)])
def test_which_addresses_are_the_employers(job, at, ok):
    a = adapters.adapter_for("avature", job)
    a._know_home(SimpleNamespace(row={"url": job}))
    assert a._ours(at) is ok


def test_a_job_link_that_leads_to_another_site_gets_no_password(site):
    page, a, ctx = site("JobDetail/7", {"JobDetail": "", "Login": "<form><label>Email<input type=email></label><label>Password<input type=password></label><button>Log in</button></form>"})
    accounts.remember(a.site(ctx), ADDRESS, "程序注册")
    page.goto("https://other.test/Login")  # already there at the first look
    with pytest.raises(Blocked, match="别的网站"):
        a.handle_auth(page, forms.snapshot(page, None), ctx)
    assert page.locator("input[type=password]").first.input_value() == ""


@pytest.mark.parametrize("said, there", [
    ("There is an existing record with that email address.", True), ("Can't create user: There is an existing account with the email address you entered.", True),
    ("If there is an existing account with the email address you entered, we will send a link", False), ("There's an existing record with that email.", True), ("No existing account with that email was found", False),
    ("We could not find an existing account for this email. Register below.", False), ("If you have an existing account with your email, log in", False),
    ("If there is an existing account with your email, log in", False), ("No account with this email was found.", False), ("We couldn't find an account with this email. Create one below.", False),
    ("An account with this email address was found", True), ("You have an account with this email. Please sign in.", True), ("You already have an account with this email", True),
    ("You cannot create an account with this email because it is taken.", True), ("Create an account with this email", False), ("You don't have an account with this email", False), ("If you have an account with this email, sign in", False), ("You have already created an account with this email", True)])
def test_what_says_that_there_is_an_account(said, there):
    assert bool(accounts._EXISTS.search(said)) is there


def test_a_page_named_after_a_survey_is_no_survey_over_the_page(browser):
    """Koch: <body class="... body--tax_survey"> around the employer's questions. Every button counted as a survey's, Continue too."""
    page, a = browser.new_page(), ats_avature_form.AvatureForm()
    try:
        page.set_content(f"<body class='body body--tax_survey'>{wizard(NAME)}<div class=qualtrics-survey><button>Next</button></div></body>")
        page.evaluate("document.body.className = 'body body--tax_survey'")
        snap = forms.snapshot(page, None)
        assert [(b["text"], b["overlay"]) for b in snap.buttons] == [("Continue", False), ("Next", True)]
        assert adapters.Adapter.next_button(a, snap)["text"] == "Continue"
    finally:
        page.close()


def test_the_words_of_an_accessibility_widget_are_not_the_forms(browser):
    """Koch again: the widget writes "Checkbox field" into the empty label of "I Agree", if it is quicker than we are."""
    said = "<span data-uw-reader-element style='position:absolute;height:1px;width:1px;overflow:hidden'>Checkbox field</span>"
    page = browser.new_page()
    try:
        for widget, more in (("", ""), (said, "aria-label=hidden-control-element data-uw-hidden-control=hidden-control-element")):
            page.set_content(f"""<form><fieldset><legend>I Agree<span aria-hidden=true> *</span></legend><label for=a>{widget}</label><input id=a type=checkbox required {more}></fieldset>
              <label for=c>{widget}City</label><input id=c></form>""")
            assert [f["label"] for f in forms.snapshot(page, None).fields] == ["I Agree", "City"], widget
        # a label around its box, and a name the site gave the box itself
        page.set_content(f"""<form><label>City {said}<input></label><input type=checkbox aria-label="I accept the terms" data-uw-hidden-control="hidden-control-element"></form>""")
        assert [f["label"] for f in forms.snapshot(page, None).fields] == ["City", "I accept the terms"]
    finally:
        page.close()


def test_kochs_last_page_is_part_of_the_form():
    """A name, a date and "I Agree" are no application by themselves: the program left the page for the posting."""
    a, asks = ats_avature_form.AvatureForm(), [{"kind": "checkbox_single", "label": "I Agree", "value": False}]
    at = lambda name: SimpleNamespace(url=f"{K}{name}?jobId=7", fields=asks, buttons=[], text="", errors=[])  # noqa: E731
    assert all(a.has_form(at(n)) for n in ("CompleteApplication", "YourInformationApply", "Register", "ApplicationForm2"))
    assert not any(a.has_form(at(n)) for n in ("JobDetail/Data-Intern/7", "Profile", "SearchJobs"))
