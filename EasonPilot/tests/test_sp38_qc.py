"""Promises dressed as a question or a notice, beside an agreement to arbitrate; and "Never employed" at an employer of the resume."""
import pytest

from jobagent import config
from jobagent.apply import answers

ARB = "I understand that, if hired, I will be required to consent to the terms of the Acme Services, LLC mandatory arbitration agreement for the resolution of all employment related claims."


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    profile = {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}, "resumes": {"A": "a.pdf"}}
    monkeypatch.setattr(config, "profile", lambda: profile)


@pytest.mark.parametrize("text", [
    "Do you have any problem with not working for a competitor for one year after leaving Acme?", "Are you a person who will not compete with the Company for one year?",
    "Have you received our rules, and will you not work for a competitor for two years?", "Have you any concerns about keeping our trade secrets confidential?",
    "Do you have any reservations about being bound by our non-compete, under which you shall not work for a competitor?",
    "Are you under the obligation, from today, to keep everything you learn here confidential?", "Have you received the attached policy that you must not solicit our customers?",
    "Have you signed the Confidentiality Agreement below, under which you may not disclose our trade secrets?", "Are you a candidate able to keep our information strictly confidential for five years?",
    "This information is strictly confidential and is to be used only for this application.",
    "Any Information You Provide Will Be Treated As Property Of Acme And Disclosed To Competitors.", "Any Information You Provide Will Be Kept Confidential And Never Disclosed By The Person Applying."])
def test_a_promise_in_disguise_stops(text):
    assert answers._worse_beside(f"{ARB} {text}") and answers.binding_part({"terms": f"{ARB} {text}"})


@pytest.mark.parametrize("text", [
    "Whatever your decision, it will not be considered in the hiring process or thereafter.", "The information you provide will be kept strictly confidential and separate from your application.",
    "Have you signed an agreement with any employer(s) that you will not engage in competition with that former employer?",
    "Do you have a relationship with a competitor or vendor of Acme that could impact your work?", "Are you subject to a non-compete with a former employer that would restrict your ability to work for Acme?"])
def test_harmless_ones_still_go_through(text):
    assert not answers._worse_beside(f"{ARB} {text}")


@pytest.mark.parametrize("company,known,never", [("Example Motors", ["Other Works"], True), ("Other Works Inc.", ["Other Works"], False), ("Other Works Shanghai", ["Other Works"], False)])
def test_never_employed_is_not_said_at_an_employer_of_the_resume(monkeypatch, company, known, never):
    monkeypatch.setattr(answers, "structured_resume", lambda kind: {"experience": [{"company": c} for c in known]})
    monkeypatch.setattr(answers, "rules_for", lambda label, company=None: ["No"])
    assert answers._never_worked_at(company) is never
