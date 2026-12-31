"""The pay a posting states, when the employer's page can't be read for it but the caller has the description."""
from types import SimpleNamespace

import pytest

from jobagent import config
from jobagent.apply import answers, runner
from test_reuse import LLM, ROW, Site, _own_cache, browser, fill  # noqa: F401
from test_submit_marker import _db, _fake_run, _row


@pytest.mark.parametrize("page_says, on_file, told", [("", "Pay Rate: $25 per hour", {"amount": "25", "per": "hour"}), ("Pay: $20 - $30 an hour.", "Pay Rate: $25.50 per hour", {"amount": "25", "per": "hour"}),
                                                       ("", "Competitive pay", None)])
def test_pay_only_the_description_on_file_states(browser, tmp_path, monkeypatch, page_says, on_file, told):  # noqa: F811
    """Freeman: its page is one big form, so nothing of the posting was read; the form got the applicant's own figure and
    the last check, which had the description, stopped it."""
    seen = []

    class A(Site):
        def __init__(self): self.html = "<form onsubmit='return false'><label for=n>Expected pay*</label><input id=n required><label for=r>Resume/CV*</label><input id=r type=file required><button>Submit Application</button></form>"

        def open(self, page, row, ctx, snapshot):
            super().open(page, row, ctx, snapshot)
            if page_says:
                ctx.profile = {**ctx.profile, "posted_pay": answers.posted_pay(page_says)}
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{"Expected pay": "25"}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db",
                              reviewer=lambda row, sheet: seen.append(ctx.profile.get("posted_pay")) or [], descriptions={ROW["id"]: on_file, "another": "$99 per hour"})
    out = runner.apply_job(browser, ROW, ctx)
    assert out.status == "dry_run", out.reason
    assert seen == [told]


def test_the_descriptions_reach_the_one_who_fills(tmp_path, monkeypatch):
    db, kept = _db(tmp_path / "jobs.db", "Acme"), []
    _fake_run(monkeypatch)
    monkeypatch.setattr(runner, "apply_job", lambda session, row, ctx: kept.append(ctx.descriptions) or runner.Outcome("dry_run", "ok"))
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    jid = _row(db, "Acme")["id"]
    runner.run_apply(db, "dry_run", ids=[jid], target=1, workers=1, llm=SimpleNamespace(usage={}), descriptions={jid: "Pay Rate: $25 per hour"})
    runner.run_apply(db, "dry_run", ids=[jid], target=1, workers=1, llm=SimpleNamespace(usage={}))
    assert kept == [{jid: "Pay Rate: $25 per hour"}, {}]


FILED = "*Pay Range:*\n$23.00 - $30.00\n*Duration & Location:*"


@pytest.mark.parametrize("page, on_file, amount", [
    ("Brand Intern\nPay Range:\n$23.00 - $30.00\nThe pay range for this grade is $35.00 - $57.00 per hour", FILED, "27"),  # The form was filled for $40
    ("Pay Range:\n$35.00 - $45.00", FILED, "40"),                                       # the employer raised it since: the page as it is today
    ("Pay: $20 - $24/hour.", "Pay Rate: $25 per hour", "22"),
    ("Pay: $25 - $30/hour.", "Pay Rate: $25 per hour", "28"),                           # one figure standing on the page proves nothing
    ("Undergraduate: $23.00 - $30.00 per hour\nGraduate: $35.00 - $45.00 per hour", FILED, "40"),  # named for a master's student there
    ("Pay Range:\n$23.00 - $30.00", FILED, "27"), ("", FILED, "27"), ("$22 per hour", "Competitive pay", "22")])
def test_which_copy_of_the_posting_the_pay_comes_from(page, on_file, amount):
    assert answers.job_pay(page, on_file) == {"amount": amount, "per": "hour"}


def test_no_pay_in_either_copy():
    assert answers.job_pay("We pay well", "") == {} and answers.job_pay("", None) == {}


def test_a_figure_torn_apart_by_its_markup():
    """The description of 60f233123016 on file."""
    assert answers.posted_pay("Pay Range: $2 3.00 - $ 30.00") == {"amount": "27", "per": "hour"}
    assert not answers.posted_pay("Pay range: $2 300.00") and not answers.posted_pay("Pay $5 2.00.1 per hour")


def test_the_filler_and_the_last_check_name_one_figure(browser, tmp_path, monkeypatch):  # noqa: F811
    """What the page's own text gave is settled with the description before anything is filled."""
    seen, page = [], "Pay Range:\n$23.00 - $30.00\nOther openings\n$35.00 - $57.00 per hour"

    class A(Site):
        def __init__(self): self.html = "<form onsubmit='return false'><label for=n>Expected pay*</label><input id=n required><label for=r>Resume/CV*</label><input id=r type=file required><button>Submit Application</button></form>"

        def open(self, page_, row, ctx, snapshot):
            super().open(page_, row, ctx, snapshot)
            ctx.posting = page
            ctx.profile = {**ctx.profile, "posted_pay": answers.posted_pay(page)}
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{"Expected pay": "27"}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db",
                              reviewer=lambda row, sheet: seen.append((ctx.profile.get("posted_pay"), answers.job_pay(sheet["posting"], FILED))) or [], descriptions={ROW["id"]: FILED})
    out = runner.apply_job(browser, ROW, ctx)
    assert out.status == "dry_run", out.reason
    assert answers.posted_pay(page) != {"amount": "27", "per": "hour"} and seen == [({"amount": "27", "per": "hour"},) * 2]
