"""Between the last check and the Submit click the page may load again: an emptied form is never submitted, nor one the site changed by itself (Lever reading the
resume late put the school address back), and nothing is recorded as clicked. Fictional job, no network."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError
from test_submit_marker import _Adapter, _db, _Page, _row, _snap, home  # noqa: F401

from jobagent.apply import forms, runner
from jobagent.apply.adapters import Failed


def _field(label, value):
    return {"id": label, "kind": "text", "label": label, "value": value, "required": True}


@pytest.mark.parametrize("after, clicks", [("same", 1), ("redrawn", 1), ("changed", 0), ("added", 0), ("empty", 0), ("gone", 0), ("broken", 0)])
def test_submit_is_clicked_only_on_the_form_that_was_checked(home, monkeypatch, after, clicks):  # noqa: F811
    path = home / "jobs.db"
    db = _db(path, "Acme Robotics")
    row, now, clicked = _row(db, "Acme Robotics"), ["same"], []
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": _Adapter())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_fill_step", lambda *a: None)
    monkeypatch.setattr(runner, "_final_audit", lambda page, adapter, ctx, *a: runner._filled(page, adapter, ctx))

    def snapshot(page, root=None):
        if now[0] == "broken":
            raise PlaywrightError("Execution context was destroyed")
        snap = _snap()
        snap.fields = {"same": [_field("First Name", "Alex"), _field("Email", "a@example.test")], "gone": [],
                       "redrawn": [_field("First Name", " alex"), _field("Email", "a@example.test")],
                       "added": [_field("First Name", "Alex"), _field("Email", "a@example.test"), _field("Current company", "Acme Cloud")],
                       "changed": [_field("First Name", "Alex"), _field("Email", "alex@school.example")],
                       "empty": [_field("First Name", ""), _field("Email", "")]}[now[0]]
        return snap
    monkeypatch.setattr(forms, "snapshot", snapshot)
    monkeypatch.setattr(runner, "_person_ticks_box", lambda *a: now.__setitem__(0, after))
    monkeypatch.setattr(runner, "_submit", lambda *a: clicked.append(1) or runner.Outcome("submitted", "ok"))
    ctx = runner.ApplyContext(llm=None, profile={}, mode="submit", mailbox=None, credentials=None, shots_dir=home, db_path=path)
    out = runner.apply_job(SimpleNamespace(new_page=_Page), row, ctx)
    assert len(clicked) == clicks and not ctx.submit_clicked
    assert out.status == ("submitted" if clicks else "failed")
    if not clicks:
        assert "没有点提交" in out.reason and db.latest_attempts(runner.SUBMITTING) == []


def test_a_resume_no_longer_listed_counts_as_lost(monkeypatch, tmp_path):
    listed = [1]
    page = SimpleNamespace(wait_for_timeout=lambda ms: None, get_by_text=lambda name, exact: SimpleNamespace(evaluate_all=lambda js: bool(listed[0])))
    monkeypatch.setattr(forms, "snapshot", lambda page, root: _snap())
    ctx = SimpleNamespace(resume_pdf=tmp_path / "Resume.pdf")
    checked = runner._filled(page, _Adapter(), ctx)
    runner._still_filled(page, _Adapter(), ctx, checked, lambda tag: None)
    listed[0] = 0
    with pytest.raises(Failed, match="Resume.pdf"):
        runner._still_filled(page, _Adapter(), ctx, checked, lambda tag: None)


def test_what_the_site_changes_while_the_judge_reads_is_not_what_was_checked(monkeypatch):
    page, email = SimpleNamespace(wait_for_timeout=lambda ms: None, get_by_text=lambda *a, **k: SimpleNamespace(count=lambda: 0)), ["a@example.test"]

    def snapshot(page, root):
        snap = _snap()
        snap.fields = [_field("Email", email[0])]
        return snap
    monkeypatch.setattr(forms, "snapshot", snapshot)
    monkeypatch.setattr(runner.audit, "run", lambda *a: email.__setitem__(0, "alex@school.example") or ([], []))
    ctx = SimpleNamespace(resume_pdf=None, audit_settled=set(), audit_rounds=0)
    checked = runner._final_audit(page, _Adapter(), ctx, [], lambda tag: None)
    with pytest.raises(Failed, match="自己改了这几格.*Email"):
        runner._still_filled(page, _Adapter(), ctx, checked, lambda tag: None)
