"""Batch 49, looked at again by somebody else: promises in words the list didn't know, a resume left in a draft under the name of the one with the letter
in it, questions about citizenship that look like one about the right to work, pay lists about something else. Fictional applicant, no network."""
import time

import pytest
from test_letter_in_one_pdf import NAME, POSTING, ctx, fill, held, page, printed, show  # noqa: F401

from jobagent import config
from jobagent.apply import answers, cover_letter, forms, runner
from jobagent.apply.adapters import Greenhouse

AGREED = {"release_for_background_checks": True, "inventions_belong_to_employer": True, "arbitration": True, "sign_later_if_hired": True}


@pytest.fixture
def yes(monkeypatch):
    p = {**config.profile(), "agreements": AGREED}
    monkeypatch.setattr(config, "profile", lambda: p)
    monkeypatch.setattr(answers, "_entries", lambda: [])


@pytest.mark.parametrize("text", [
    # the commonest sentence of all: "third party" doesn't make it another employer's secret
    "I will not disclose any confidential information to any third party.", "I agree to keep all Company information confidential and not to share it with any third party.",
    "I agree to keep client account information confidential.", "I agree to keep my login credentials and Company information confidential.",
    "I accept a duty of confidentiality to the Company.", "I will not tell anyone what I learn about the Company's business.",
    "I will not work for any other company in the same industry for one year.", "I have no right to sue the Company.", "No lawsuit may be brought by me against the Company.",
    "I assume all risk of injury during the interview.", "The Company is not liable for any injury I suffer.", "I agree to a bench trial of any dispute.",
    "I agree that my training costs must be repaid if I leave within a year.", "I agree to make the Company whole for any loss.", "I will pay the Company's attorneys' fees.",
    "I agree that all ideas I share become the property of the Company.", "I agree to arbitration. Only individual relief may be awarded."])
def test_a_promise_in_other_words(yes, text):
    assert answers.binding_sentences(text)


@pytest.mark.parametrize("text", [
    "I must be able to maintain the confidentiality of patient information.", "I will not require the Company to pay for relocation.", "I must pay for my own housing and relocation.",
    "I will not bring or use trade secrets belonging to others.", "You agree to maintain the confidentiality of your account and password.",
    "You agree not to post anything defamatory or obscene on this website.", "I agree to arbitration."])
def test_nothing_is_taken_on(yes, text):
    assert not answers.binding_sentences(text)


@pytest.mark.parametrize("text", ["I agree to\n" * 4500, "I agree to disclose nothing, " * 1700, "you agree not to disclose or share or use " * 1200])
def test_a_very_long_text_takes_no_time(yes, text):
    start = time.monotonic()
    answers.binding_sentences(text)
    assert time.monotonic() - start < 3  # 5.5 s and more before; about 1 s at the most now


LINE = "<p>Uploaded: Resume_Alex.pdf</p>"
INSIDE = "<span>Resume_Alex.pdf</span>"


def left_from_a_joined_one(ctx, printed):  # noqa: F811
    path = cover_letter.behind(ctx.row["id"], printed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(printed.read_bytes())


@pytest.mark.parametrize("label, button", [("Resume/CV*", "Submit Application"), ("Resume and cover letter as one PDF*", "Next")])
@pytest.mark.parametrize("where", ["beside", "in the box"])
def test_the_name_in_a_draft_does_not_tell_whether_the_letter_is_in_it(page, ctx, monkeypatch, label, button, where):  # noqa: F811
    """A site that keeps files (Breezy) shows the resume's name. The letter wasn't sent, or it was the one the last check had stopped, and nobody was told."""
    p = {**ctx.profile, "resumes": {"da": {"pdf": f"materials/{NAME}"}}}
    monkeypatch.setattr(config, "profile", lambda: p)
    show(page, label if where == "beside" else f"{label} {INSIDE}", more=LINE if where == "beside" else "", button=button)
    assert fill(page, ctx) == [NAME] and len(held(page)) == 3 and ctx.letter_inside
    assert [f["what"] for f in runner._sheet(page, Greenhouse(), ctx, ctx.qa)["files"]] == ["resume", "cover_letter"]


def test_an_old_letter_does_not_go_along_unseen(page, ctx, printed):  # noqa: F811
    ctx.posting = POSTING  # no letter this time
    left_from_a_joined_one(ctx, printed)
    show(page, more=LINE)
    assert fill(page, ctx) == [NAME] and len(held(page)) == 2 and not ctx.letter_inside
    assert fill(page, ctx) == [NAME] and [q["value"] for q in ctx.qa] == ["resume"]  # the page once more: it is this visit's now


def test_a_letter_that_could_not_be_written_is_not_tried_again_on_every_look_at_the_page(page, ctx, monkeypatch):  # noqa: F811
    p, tried = {**ctx.profile, "resumes": {"da": {"pdf": f"materials/{NAME}"}}}, []
    monkeypatch.setattr(config, "profile", lambda: p)
    monkeypatch.setattr(runner, "_letter_for", lambda *a: tried.append(1) or (_ for _ in ()).throw(cover_letter.NoLetter("no")))
    show(page)
    assert fill(page, ctx) == [NAME] and fill(page, ctx) == [NAME] and len(tried) == 1 and not ctx.letter_inside


def test_a_letter_written_anew_replaces_the_one_in_the_draft(page, ctx):  # noqa: F811
    """The last check reads the new one; the old one, which it had stopped, stood in the draft under the same name."""
    show(page, more="<label>Cover Letter*<input type=file id=c required onchange='sent.push(files[0].name)'></label><p>Alex_Rivera_Cover_Letter.pdf</p>")
    ctx.started = time.time() - 1
    assert "Alex_Rivera_Cover_Letter.pdf" in fill(page, ctx) and page.locator("#c").evaluate("e => e.files.length") == 1


def test_a_resume_in_a_draft_stays_where_no_letter_ever_was(page, ctx):  # noqa: F811
    ctx.posting = POSTING
    show(page, more=LINE)
    assert fill(page, ctx) == [] and [q["value"] for q in ctx.qa] == ["resume"]


@pytest.mark.parametrize("said", ["FirstName_LastName.pdf", "Lastname_Firstname_Resume.pdf", "Full Name.docx"])
def test_a_pattern_for_the_name_is_no_file(said):
    assert forms.file_there(said) == ""


def clash(label, value):
    p = config.profile()
    p = {**p, "work_authorization": {**p["work_authorization"], "authorized_to_work_in_us": True, "us_citizen_or_permanent_resident": False, "authorized_for_any_employer": False}}
    return answers._sensitive_conflict({"id": "a", "kind": "select", "label": label, "options": ["Yes", "No"], "required": True}, value, p)


@pytest.mark.parametrize("label", [
    "Are you a US citizen or foreign national with a green card and the right to work?", "Are you a U.S. citizen or alien who holds a green card giving the right to work in the U.S.?",
    "Must be US citizens or non-citizens holding LPR status with right to work. Do you meet this?", "Are you a U.S. citizen or alien with a permanent right to work in the United States?",
    "US citizens or aliens who have a legal right to work are eligible. Are you a U.S. person as defined by ITAR?", "Are you a U.S. citizen or lawful alien with right to work for any employer?",
    "US citizens or aliens who have a legal right to work are eligible. Do you hold a green card?"])
def test_a_green_card_is_more_than_the_right_to_work(label):
    assert clash(label, "Yes") and not clash(label, "No")


@pytest.mark.parametrize("label", ["Are you a US citizen or an alien who has the legal right to work in the United States?", "Are you a U.S. citizen or a person with the legal right to work in the U.S.?"])
def test_an_alien_who_may_work(label):
    assert clash(label, "No") and not clash(label, "Yes")


YEARLY = ["Select One", "Less than $30,000", "$30,000 - $39,999", "$40,000 - $49,999", "$50,000 - $59,999", "$60,000 - $79,999", "$80,000+"]


def pick(label, options):
    return answers.pay_band({"kind": "select", "label": label, "options": options}, {"defaults": {"salary_expectation": "Negotiable"}, "posted_pay": {"amount": "27", "per": "hour"}})


@pytest.mark.parametrize("label", ["What salary did you earn? Expected range", "What is the least pay you would accept for the desired job?", "Desired pay per pay period", "What is your desired salary in CAD?",
                                   "Expected salary (gross, in EUR)", "Expected overtime pay", "Expected pay increase", "What salary do you expect in five years?", "On-target compensation (OTE) expected"])
def test_another_kind_of_pay_stays_with_the_planner(label):
    assert pick(label, YEARLY) == "" and pick("Desired salary", YEARLY) == "$50,000 - $59,999"


@pytest.mark.parametrize("label, options", [
    ("Salary expectations", ["0-25", "25-50", "50-75", "75-100", "100+"]),                                        # thousands: he would have asked for 25 to 50
    ("Desired salary", ["Less than $5,000", "$5,000 - $7,500", "$7,501 - $10,000", "$10,000+"]),                    # by the month
    ("How many hours do you expect to work? Pay is hourly", ["0-20", "21-30", "31-40"])])
def test_ranges_of_something_else(label, options):
    assert pick(label, options) == ""


def test_ranges_by_the_hour_are_still_known():
    assert pick("Desired pay", ["$15 - $20", "$21 - $25", "$26 - $30"]) == "$26 - $30" and pick("Desired hourly pay", ["15-20", "21-25", "26-30"]) == "26-30"
