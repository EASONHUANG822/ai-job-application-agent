"""One question for two things, without "before" or "ever". Fictional applicant."""
from datetime import datetime, timedelta

import pytest

from jobagent import config, history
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


@pytest.fixture
def board_says(tmp_path, monkeypatch):
    """What 找岗位's board knows of Acme Health; applications.csv holds one application to it under another name."""
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    history.append(config.APPLICATIONS_CSV, [{"申请时间": "2026-12-20 10:00", "公司名称": "Acme Health Group of Ohio", "岗位名称": "Audit Intern", "状态": history.SUBMITTED}])
    monkeypatch.setattr(answers, "also_sent", {})
    return lambda *sent: answers.also_sent.update({history.company_key("Acme Health, Inc."): list(sent)})


def _said(label=ASKED):
    return answers._deterministic({"id": "a", "label": label, "kind": "radio", "required": True, "options": ["Yes", "No"], "value": ""}, config.profile(), ROW).value


def test_what_the_board_knows_counts_too(board_says):
    """Sent under another name, by the applicant himself, or never confirmed: No was wrong each time."""
    assert _said() == "No" and answers.applied_fact("Acme Health").endswith(": none")
    board_says((datetime(2026, 12, 20, 10, 1), "Audit Intern"))
    assert _said() == "Yes" and answers.applied_note("Acme Health") == "December 20, 2026: Audit Intern"
    board_says((datetime.now(), ""))  # not confirmed: Yes, but no day and no title are told
    assert _said() == "Yes" and answers.applied_note("Acme Health") == "" and "yes, outside" in answers.applied_fact("Acme Health")
    answers.also_sent.clear()
    assert _said() == "No"


@pytest.mark.parametrize("when, half_a_year, month", [(timedelta(days=3), "Yes", "Yes"), (timedelta(days=60), "Yes", "No"), (timedelta(days=400), "No", "No"), (None, "Yes", "No")])
def test_the_window_the_question_names(board_says, when, half_a_year, month):
    board_says((when and datetime.now() - when, "Data Intern"))
    assert _said("Have you applied to us within the past 6 months?") == half_a_year and _said("Have you applied to us within the past 30 days?") == month
    assert _said() == "Yes"


def test_the_same_application_is_named_once(board_says):
    history.append(config.APPLICATIONS_CSV, [{"申请时间": "2026-12-22 09:00", "公司名称": "Acme Health", "岗位名称": "Data Intern", "状态": history.SUBMITTED}])
    board_says((datetime(2026, 12, 22, 9, 2), "Data Intern"), (datetime(2026, 12, 1), "Tax Intern"))
    assert answers.applied_note("Acme Health") == "December 1, 2026: Tax Intern; December 22, 2026: Data Intern"
