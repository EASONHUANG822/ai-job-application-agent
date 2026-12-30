"""One question for two things, without "before" or "ever". Fictional applicant."""
import pytest

from jobagent import config
from jobagent.apply import answers
from jobagent.apply.forms import norm

ASKED = "Have you applied for work or been employed by Acme Health?"
ROW = {"id": "j", "company": "Acme Health", "title": "Intern", "url": "https://jobs.example/1", "ats": "workday", "resume": "SDE", "screen_json": "{}"}


@pytest.mark.parametrize("label", [ASKED, "Have you applied for a position with us or worked here?", "Have you applied to us or been employed by us?",
                                   "Have you applied and/or worked here?"])
def test_it_asks_whether_an_application_went_there(label):
    assert answers._asks_if_applied(norm(label))


@pytest.mark.parametrize("label", ["Have you applied machine learning or worked with SQL?", "Have you applied for an H-1B or been employed on one?",
                                   "Have you been employed by Acme?", "Have you applied Python or worked with R?"])
def test_something_else(label):
    assert not answers._asks_if_applied(norm(label))


@pytest.mark.parametrize("sent, said", [(True, "Yes"), (False, "No")])
def test_the_record_decides(monkeypatch, sent, said):
    monkeypatch.setattr(answers, "applied_before", lambda company, label, profile=None: sent)
    f = {"id": "a", "label": ASKED, "kind": "combobox", "required": True, "options": ["Yes", "No"], "value": ""}
    assert answers._deterministic(f, config.profile(), ROW).value == said


HIGHLINE = ("Have you previously worked for or applied for a position with the Company, in any of our locations, either as an employee or through an "
            "employment agency?")


@pytest.mark.parametrize("label", [HIGHLINE, "Have you worked for or applied to Acme?", "Have you ever been employed by or applied for employment with Acme Health?",
                                   "Have you ever worked here or applied here?", "Have you ever interviewed with or applied to us?"])
def test_work_first_and_then_the_application(label):
    assert answers._asks_if_applied(norm(label))


@pytest.mark.parametrize("label", ["Have you ever worked for or applied to a competitor of ours?", "Have you worked for or applied to the federal government?",
                                   "Have you ever worked with or applied machine learning?", "Have you worked for or applied to another bank?",
                                   "Have you ever been employed by or applied for a position with any government agency?",
                                   "Have you ever worked for or applied for an H-1B visa with Acme?", "Have you ever worked for Acme?"])
def test_work_first_but_something_else(label):
    assert not answers._asks_if_applied(norm(label))


@pytest.mark.parametrize("sent, said", [(True, "Yes"), (False, "No")])
def test_the_record_decides_there_too(monkeypatch, sent, said):
    monkeypatch.setattr(answers, "applied_before", lambda company, label, profile=None: sent)
    f = {"id": "a", "label": HIGHLINE, "kind": "radio", "required": True, "options": ["Yes", "No"], "value": ""}
    assert answers._deterministic(f, config.profile(), ROW).value == said
