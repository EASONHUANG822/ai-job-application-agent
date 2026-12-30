"""Oracle on an employer's own address, rounds of filling and Snap's note. Made-up mails and pages, no network."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import site_pace
from jobagent.apply import answers, ats_oracle, forms, runner
from jobagent.apply.adapters import Lever

WA = {"requires_sponsorship_now_or_future": False, "requires_sponsorship_now": False, "requires_sponsorship_undated": False, "cpt_counts_when_named": True, "f1_counts_when_named": True}
Q = "Will you require sponsorship now or in the future? "


@pytest.mark.parametrize("note,needs", [
    ('Candidates in F1 OPT/CPT status should answer "Yes" when they anticipate they will require sponsorship to continue employment beyond their OPT/CPT status.', False),
    ('Candidates in F-1 OPT status should answer “Yes” if they anticipate they will require visa sponsorship after their OPT period.', False),
    ('Candidates in F1 status should answer "Yes" when they anticipate they will require CPT sponsorship to continue beyond their F-1 status.', True),
    ('F-1 students should answer "Yes" if they will require CPT or OPT.', True),
    ('Candidates in F1 OPT/CPT status should answer "Yes" when they anticipate they will require sponsorship beyond their OPT status. All F-1 visa holders should answer "Yes".', True),
    ('Sponsorship includes F-1 CPT and OPT. Candidates in F1 OPT/CPT status should answer "Yes" when they anticipate they will require sponsorship beyond their OPT/CPT status.', True)])
def test_only_the_note_about_later_is_left_out(note, needs):
    assert answers._needs_sponsorship(Q + note, WA) is needs


def test_oracle_on_an_own_address_keeps_oracles_pace():
    own = "https://careers.example.edu/hcmUI/CandidateExperience/en/sites/Jobs/job/202053"
    assert site_pace.system(own) == site_pace.system("https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/1") == "oraclecloud.com"
    assert site_pace.system("https://careers.example.edu/jobs/1") == "example.edu"


@pytest.mark.parametrize("url,expected", [("https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/1", "acme.fa"),
                                          ("https://careers.example.edu/hcmUI/CandidateExperience/en/sites/Jobs/job/1", "")])
def test_an_own_address_names_no_sender(monkeypatch, url, expected):
    seen = []

    def wait(box, site, *a):
        seen.append(site)
    monkeypatch.setattr(ats_oracle, "wait_for_code", wait)
    page = SimpleNamespace(url=url, locator=lambda s: SimpleNamespace(inner_text=lambda: "We sent a code to alex@example.com"))
    ctx = SimpleNamespace(profile={"contact": {"email": "alex@example.com"}}, mailbox=SimpleNamespace(address="alex@example.com"), row={"company": "Example"}, code_active=False,
                          oracle_asked=datetime.now(timezone.utc) - timedelta(seconds=5))
    monkeypatch.setattr("jobagent.code_access.mailbox", lambda address: None)
    with pytest.raises(ats_oracle.Blocked, match="没有收到"):
        ats_oracle.Oracle()._give_code(page, ctx, [])
    assert seen == [expected]


def test_an_optional_question_left_out_ends_the_rounds(monkeypatch, tmp_path):
    planned = []
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    monkeypatch.setattr(answers, "plan", lambda todo, *a: planned.append(len(todo)) or answers.Plan(items=[answers.Item(f, "Springfield", "fact") for f in todo], kept=[]))
    with sync_playwright() as p:
        page = p.chromium.launch().new_page()
        page.set_content("<form><label for=a>City*</label><input id=a required><fieldset><legend>Have you attached both your cover letter and resume?</legend>"
                         "<label><input type=radio name=z value=1>Yes</label><label><input type=radio name=z value=0>No</label></fieldset></form>")
        ctx = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, resume_pdf=None, row={}, qa=[])
        runner._fill_step(page, Lever(), forms.snapshot(page), {}, ctx, tmp_path / "r.pdf", [])
    assert planned == [1]
