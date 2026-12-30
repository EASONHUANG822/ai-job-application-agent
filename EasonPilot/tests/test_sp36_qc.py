"""Work first, then the application: only when it is about this employer."""
import pytest

from jobagent import config
from jobagent.apply import answers
from jobagent.apply.forms import norm

ENOVATION = "Have you ever been employed and/or applied for employment by this company? If so, please provide the approximate dates and position."


@pytest.mark.parametrize("label", [
    "Have you ever worked for or applied to one of our vendors?", "Have you worked for or applied for a position with any of our customers?", "Have you worked for or applied for a job at any bank?",
    "Have you ever been employed by or applied for employment with an affiliate of KPMG?", "Have you ever worked for or applied to the U.S. Department of Defense?",
    "Have you previously worked for or applied for a position with your current employer?", "Have you ever been employed by or applied to a company that competes with us?",
    "Have you ever worked for or applied to our external auditor, Ernst & Young?", "Have you worked for or applied to three or more companies this year?",
    "Have you ever interviewed or applied for positions with other firms?", "Have you worked with or applied to graduate school?"])
def test_somebody_else(label):
    assert not answers._asks_if_applied(norm(label))


@pytest.mark.parametrize("label", [ENOVATION, "Have you ever worked for or applied to our company?", "Have you worked for or applied for a position at Acme or any of its affiliates?",
                                   "Have you been employed by or applied for a job with Acme University Health?", "Have you ever worked for or applied for a summer internship with us?"])
def test_this_employer(label):
    assert answers._asks_if_applied(norm(label))


@pytest.mark.parametrize("sent,kind,options,said", [
    (False, "radio", ["Yes", "No"], "No"), (True, "radio", ["Yes", "No"], None),   # a Yes has to say more: not decided here
    (False, "textarea", [], None), (True, "textarea", [], None)])                   # answers.yaml or the applicant
def test_one_that_wants_dates(monkeypatch, sent, kind, options, said):
    monkeypatch.setattr(answers, "applied_before", lambda company, label, profile=None: sent)
    got = answers._deterministic({"id": "a", "label": ENOVATION, "kind": kind, "required": True, "options": options, "value": ""}, config.profile(),
                                 {"company": "Acme", "title": "Intern", "resume": "SDE"})
    assert (got and got.value) == said
