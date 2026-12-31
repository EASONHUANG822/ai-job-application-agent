"""Sentences that bind nobody today stopped the form: "If hired, I agree to sign …" and "I confirm that I am not bound by any
non-compete". What is signed now, or gives something up beside it, stops as before. Fictional applicant."""
import pytest

from jobagent import config
from jobagent.apply import answers


@pytest.fixture(autouse=True)
def his_yes(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}})
    monkeypatch.setattr(answers, "extra_answers", lambda: ())


def stops(text):
    box = {"id": "a", "kind": "checkbox_single", "label": "I agree", "terms": text}
    said = bool(answers.binding_sentences(text)), bool(answers.binding_part(box))
    assert said[0] == said[1], said
    return said[0]


@pytest.mark.parametrize("text", [
    "If I am hired, I agree to sign the Company's confidentiality agreement.",
    "If hired, I agree to sign a confidentiality agreement.",
    "If employed, I agree to execute a non-disclosure agreement.",
    "Upon hire, I agree to sign the Company's non-competition agreement.",
    "If I am offered employment, I also agree to enter into a confidentiality and non-solicitation agreement.",
    "I am not subject to any non-compete agreement.",
    "I confirm that I am not bound by any non-compete agreement.",
    "I hereby certify that I am not bound by any confidentiality or non-compete agreement with a former employer.",
    "I represent and affirm that I have not signed any non-solicitation agreement with my previous company."])
def test_nothing_is_signed_today(text):
    assert not stops(text)


@pytest.mark.parametrize("text", [
    "I agree to sign the Company's confidentiality agreement.",
    "As a condition of employment, I agree to sign the Company's confidentiality agreement.",
    "If hired, I agree to sign the attached non-compete agreement.",
    "If hired, I agree to sign a confidentiality agreement, which I accept now.",
    "If hired, I agree to sign a non-compete agreement and not to compete for one year.",
    "If hired, I agree not to disclose confidential information and hereby waive my right to sue.",
    "If I am hired, I agree to keep confidential all trade secrets.",
    "I agree that, if hired, I will sign a confidentiality agreement and repay training costs.",
    "If I am offered an interview, I agree to sign a non-compete agreement.",
    "Whether hired or not, I agree to sign the Company's confidentiality agreement.",
    "I agree to the Company's confidentiality agreement and if hired I agree to sign it.",
    "If I am hired, I agree to enter into an arbitration agreement and class action waiver.",
    "I am not bound by any confidentiality agreement.",
    "I confirm that I have not signed any confidentiality agreement with any company.",
    "I am not subject to any non-compete agreement other than the Company's.",
    "I am not subject to any non-compete agreement. I agree not to compete with the Company.",
    "I certify that I am not bound by any non-compete agreement and I agree to sign the attached one."])
def test_what_binds_him_today_stops(text):
    assert stops(text)


def test_without_his_yes_it_stops(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {}})
    assert stops("If hired, I agree to sign a confidentiality agreement.")
