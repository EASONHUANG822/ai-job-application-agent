"""The words over a Paycor form are not a confirmation; the page after it is."""
from types import SimpleNamespace

import pytest

from jobagent.apply.ats_paycor import Paycor
from jobagent.apply.ats_teamtailor import Teamtailor


def snap(text, *buttons, url="https://recruitingbypaycor.com/career/SubmitResume.action"):
    return SimpleNamespace(text=text, url=url, title="", fields=[], buttons=[{"id": b, "text": b} for b in buttons], errors=[], wizard=None)


@pytest.mark.parametrize("words", ["Thank you for your interest. Please complete the fields below and click \"Submit\".",
                                   "a confirmation email with the subject line: Thank you for applying to Boats Group!"])
def test_the_words_over_the_form_are_no_confirmation(words):
    assert not Paycor().is_success(snap(words, "Submit"))
    assert Paycor().is_success(snap(words))


def test_paycors_own_confirmation_page_counts_whatever_the_employer_wrote_on_it():
    """Sent, and taken for unsure. All 53 confirmed applications ended on this address."""
    words, done = "We appreciate your interest in joining the team and the effort you put into your application.", "https://recruitingbypaycor.com/career/ShowConfirmation.action"
    assert Paycor().is_success(snap(words, url=done)) and Paycor().is_success(snap(words, url=done + "?x=1"))
    assert not Paycor().is_success(snap(words)) and not Paycor().is_success(snap(words, "Submit", url=done))


def test_teamtailor_goes_by_its_address():
    there = "https://x.teamtailor.com/jobs/1-a/applications/00000000-0000-0000-0000-000000000000/thanks"
    assert Teamtailor().is_success(snap("", "Submit application", url=there))
    assert not Teamtailor().is_success(snap("Thank you for your interest in us", "Submit application", url="https://x.teamtailor.com/jobs/1-a/applications/new"))
