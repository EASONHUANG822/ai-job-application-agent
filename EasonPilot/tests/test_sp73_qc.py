"""Batch 67, seen by somebody who did not write it. Fictional applicant, no network."""
import copy

import pytest

from jobagent import config
from jobagent.apply import answers, audit, runner
from test_reuse import ROW, LLM, Site, _own_cache, browser  # noqa: F401


def stopped(label, value):
    p = copy.deepcopy(config.profile())
    p["work_authorization"]["authorized_for_any_employer"] = False
    return answers._sensitive_conflict({"label": label}, value, p) is not None


@pytest.mark.parametrize("label", [
    "Do you have the legal right to reside and work for any company in the country in which this position is located? (proof of citizenship or resident alien status will be required upon hire).",
    "Are you legally eligible to work for any company?", "Are you legally authorized to work in the United States for any company?",
    "Are you authorized to work in the U.S. for any company without sponsorship?", "Are you legally authorized to work in the U.S. for any American company?"])
def test_any_company_is_any_employer(label):
    assert stopped(label, "Yes") and not stopped(label, "No")


@pytest.mark.parametrize("label", [
    "Are you authorized to work in the United States? Note: you may not work for any company that competes with us during the internship.",
    "Are you legally authorized to work in the United States? This role does not allow you to work for any company other than Acme while employed.",
    "Do you have the legal right to work in the United States? Employment for all companies in our group is at will.",
    "Are you eligible to work in the U.S.? (Acme is an equal opportunity employer; employment for every company of the Acme family is at will.)",
    "Are you legally authorized to work in the United States for Acme? We do not sponsor work for any company.",
    "Are you legally authorized to work for all companies within the Acme family?"])
def test_a_company_only_mentioned_changes_nothing(label):
    assert not stopped(label, "Yes")


COUNTRIES = [f"Country {n:02}" for n in range(60)]
PAGE = """<form onsubmit="return false"><label for=q>%s*</label><select id=q required><option value="">Select One</option>%s</select>
<label for=r>Resume/CV*</label><input id=r type=file required><button type=submit>Submit Application</button></form>"""


@pytest.mark.parametrize(("label", "offered", "pick"), [("Country / Region of Citizenship", COUNTRIES, COUNTRIES[44]),
                                                        ("Work Authorization", ["U.S. Citizen", "Authorized for any employer", "Require work visa sponsorship"], "Require work visa sponsorship")])
def test_the_check_is_never_shown_a_list_without_the_answer(browser, tmp_path, monkeypatch, label, offered, pick):  # noqa: F811
    class A(Site):
        def __init__(self): self.html = PAGE % (label, "".join(f"<option>{o}</option>" for o in offered))
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{label: pick}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path,
                              db_path=tmp_path / "jobs.db", reviewer=lambda row, sheet: [])
    out = runner.apply_job(browser, ROW, ctx)
    _, _, value, options = audit._earlier(out.answers)[label]
    assert value == pick and (not options or pick in options)
