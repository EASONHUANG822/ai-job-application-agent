"""Review of batch 34: "a work visa or will require sponsorship" where no sponsorship is needed, "Other" for those who hold a card, "press" as a verb. Fictional applicant."""
import pytest
from test_other_and_either import CITIZEN, DOW, GREEN, NO, OTHER, PLANTE, YES, field, p  # noqa: F401

from jobagent.apply import answers, runner
from jobagent.apply.answers import _sensitive_conflict

H1B = "Will you now or in the future require sponsorship for an employment visa (H-1B, TN)?"
EITHER = "I currently have a work visa or will require employer sponsorship in the future."


@pytest.mark.parametrize("label, v", [
    (H1B, EITHER), (H1B, "Currently have a work visa, or will need sponsorship"), (H1B + " Please do not leave this blank.", YES), (H1B + " Please do not leave this blank.", EITHER),
    ("Are you legally authorized to work in the U.S., and will you now or in the future require sponsorship?", YES)])
def test_either_or_is_no_answer_where_none_is_needed(p, label, v):  # noqa: F811
    assert _sensitive_conflict(field(label, v, NO), v, p)


def test_either_or_goes_where_the_answer_is_that_it_is_needed(p):  # noqa: F811
    assert _sensitive_conflict(field(PLANTE, YES, NO), YES, p) is None and _sensitive_conflict(field(PLANTE, EITHER, NO), EITHER, p) is None
    p["work_authorization"] |= {"requires_sponsorship_now_or_future": True}  # an employer that offers it
    assert _sensitive_conflict(field(H1B, YES, NO), YES, p) is None


@pytest.mark.parametrize("v", [
    OTHER + "; I currently have an Employment Authorization Document", OTHER + " I have an EAD card",
    "OTHER (NOTE: Individuals holding status such as F or J with an Employment Authorization Document (EAD) Card should answer “Other”)",
    "Other: persons in status such as F-1 and holding an EAD card should select Other"])
def test_other_for_those_who_hold_a_card_is_not_his(p, v):  # noqa: F811
    assert _sensitive_conflict(field(DOW, CITIZEN, GREEN, v), v, p)


@pytest.mark.parametrize("text", ["Applicants should not contact the hiring manager, press the Submit button once.", "You may not communicate through the press office; use this form."])
def test_press_is_a_button_as_well(text):
    assert not answers._open_part(text) and not answers.binding_sentences(text)


@pytest.mark.parametrize("shown", ["Upload transcript, e.g. Transcript.pdf", "Please name it LastName_FirstName.pdf", "Transcript Transcript_Template.pdf", "Upload failed: Transcript.pdf", "Sample_Transcript.pdf"])
def test_words_about_a_file_are_no_file(shown):
    assert runner.shown_file(shown) == ""


def test_a_file_that_is_there_keeps_its_name():
    assert runner.shown_file("Transcript_Alex_Rivera.pdf") == "Transcript_Alex_Rivera.pdf"
