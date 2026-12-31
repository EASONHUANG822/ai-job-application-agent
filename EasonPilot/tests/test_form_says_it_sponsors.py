"""An employer whose own form says it sponsors, "for at least 4 years", and an attachment that was read too late."""
import json

import pytest

from jobagent import config
from jobagent.apply import answers, runner
from test_stuck_boxes import profile

AKUNA = "Do you now, or will you in the future require visa sponsorship to continue working in the United States?"


def _conflict(label, value, p):
    return answers._sensitive_conflict({"label": label, "kind": "combobox", "options": ["Yes", "No"]}, value, p)


@pytest.fixture
def entries(monkeypatch):
    rows = [{"match": "x", "answer": "Yes", "company": "Akuna Capital", "offers_sponsorship": True}, {"match": "y", "answer": "Yes", "company": "Acme"},
            {"match": "z", "answer": "Yes", "company": "Borealis", "offers_sponsorship": "no"}, {"match": "w", "answer": "Yes", "offers_sponsorship": True}]
    monkeypatch.setattr(answers, "_entries", lambda: rows)


@pytest.mark.parametrize("company, right", [("Akuna Capital", "Yes"), ("Acme", "No"), ("Borealis", "No"), ("Other", "No"), ("", "No"), (None, "No")])
def test_only_that_employer_is_taken_to_sponsor(entries, company, right):
    p = profile(requires_sponsorship_now_or_future=False, requires_sponsorship_now=False, requires_sponsorship_if_offered=True)
    mine = answers.job_profile(p, {"company": company, "screen_json": "{}"})
    wrong = {"Yes": "No", "No": "Yes"}[right]
    assert _conflict(AKUNA, right, mine) is None and _conflict(AKUNA, wrong, mine)
    assert _conflict("Will you require sponsorship for this summer internship?", "No", mine) is None  # none needed for the internship, there too
    assert p["work_authorization"]["requires_sponsorship_now_or_future"] is False


def test_a_row_without_a_company_and_a_profile_without_the_rule(entries):
    p = profile(requires_sponsorship_now_or_future=False, requires_sponsorship_if_offered=True)
    assert answers.job_profile(p, {"screen_json": json.dumps({})}) is p and answers.job_profile(p, None) is p
    plain = profile(requires_sponsorship_now_or_future=False, requires_sponsorship_if_offered=False)
    assert answers.job_profile(plain, {"company": "Akuna Capital", "screen_json": "{}"}) is plain


@pytest.mark.parametrize("label, right", [
    ("Are you able to provide proof of eligibility to work in the United States without sponsorship, for at least the next 4 years?", "No"),
    ("Can you work in the U.S. without sponsorship for the next five (5) years?", "No"),
    ("Can you work in the U.S. without sponsorship for at least the next year?", "Yes"),
    ("Are you at least 18 years old and able to work in the U.S. without sponsorship?", "Yes"),
    ("Can you work in the U.S. without sponsorship? This role is for students with 4 years of college", "Yes")])
def test_for_years_is_for_good(label, right):
    p = profile(requires_sponsorship_now_or_future=False, requires_sponsorship_now=False)
    wrong = {"Yes": "No", "No": "Yes"}[right]
    assert _conflict(label, right, p) is None and _conflict(label, wrong, p)


def _sheet(monkeypatch, fields, qa):
    class Page:
        url = "https://acme.example/apply"
        def title(self): return "Apply"
    class Snap: text = ""
    Snap.fields = fields
    class Ctx: profile, row, seen, binds, printed, posting, mode, field_options = {}, {}, [], [], {}, "", "submit", {}
    class Adapter: root = "body"
    monkeypatch.setattr(runner.forms, "snapshot", lambda *a: Snap())
    monkeypatch.setattr(runner.audit, "readback", lambda *a: ([], ""))
    monkeypatch.setattr(runner, "_binding_text", lambda *a: [])
    monkeypatch.setattr(runner, "resolve_file", lambda profile, row, what, accept: runner.Path("r.pdf") if what == "resume" else None)
    return [(f["label"], f["what"], f["file"]) for f in runner._sheet(Page(), Adapter(), Ctx(), qa)["files"]]


def test_a_file_that_is_on_the_page_and_was_never_read_is_told_of(monkeypatch):
    box = lambda label, value: {"label": label, "kind": "file", "value": value}  # noqa: E731
    qa = [{"label": "Resume", "kind": "file", "value": "resume", "error": None}, {"label": "Portfolio", "kind": "file", "value": "p", "error": "too large"}]
    fields = [box("Resume", "Resume_Alex_Rivera.pdf"), box("Additional documents:", "Transcript_Alex_Rivera.pdf"), box("Portfolio", "Old.pdf"), box("Cover Letter", ""),
              box("Other", "file"), box("", "Nameless.pdf"), {"label": "Notes", "kind": "text", "value": "see Transcript.pdf"}]
    assert _sheet(monkeypatch, fields, qa) == [("Resume", "resume", "r.pdf"), ("Additional documents:", "Transcript_Alex_Rivera.pdf", "Transcript_Alex_Rivera.pdf")]


def test_the_setting_is_in_the_applicants_own_list():
    """Akuna's entry, agreed to (war room no. 44)."""
    marked = [e for e in answers._entries() if e.get("offers_sponsorship")]
    assert all(e.get("company") and e["offers_sponsorship"] is True for e in marked)
