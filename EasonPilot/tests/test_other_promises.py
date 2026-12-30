"""Promises that go by other names than "waive" or "non-compete". The applicant here agreed to arbitration, to checks and to signing later."""
import pytest

from jobagent import config
from jobagent.apply import answers


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    profile = {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True, "release_for_background_checks": True, "inventions_belong_to_employer": True}, "resumes": {"A": "a.pdf"}}
    monkeypatch.setattr(config, "profile", lambda: profile)
    monkeypatch.setattr(answers, "_entries", lambda: [])


@pytest.mark.parametrize("text", [
    "I agree that I will not make any statement to the press about the interview.", "I will not speak to the media about the Company.", "I agree to refrain from disparaging the Company or its officers.",
    "You agree never to disparage Acme.", "I agree that I will not contact any of the Company's clients for one year.", "I will not approach customers I learn of here.",
    "I authorize the Company to deduct the cost of my training from my final paycheck.", "I agree that unreturned equipment may be deducted from my wages.", "I agree that the signing bonus can be recovered from any pay due to me.",
    "I agree that any complaint must be raised within the shorter period stated in the handbook.", "I accept that claims are subject to a shortened time limit."])
def test_these_stop(text):
    assert answers.binding_sentences(text) and answers._open_part(text)


@pytest.mark.parametrize("text", [
    "Please do not contact our employees about your application.", "If you have questions, do not contact the customer service line.", "We will not contact your current employer without your permission.",
    "You will work with media and press teams.", "Federal taxes are withheld from wages by every employer.", "Have you ever spoken to the media about an employer?", "You may not have experience contacting customers, and that is fine.",
    "There are strict time limits for filing a charge with the EEOC.", "I agree that my answers are true.", "Your information will be kept confidential."])
def test_these_do_not(text):
    assert not answers.binding_sentences(text) and not answers._open_part(text)


@pytest.mark.parametrize("text, stops", [
    ("The outcome of the arbitration will be kept confidential.", True), ("Any award shall be kept strictly private.", True), ("Your answers to the survey will be kept confidential.", False)])
def test_a_secret_arbitration_is_more_than_arbitration(text, stops):
    assert bool(answers._worse_beside(f"I agree to submit any dispute to binding arbitration. {text}")) == stops
