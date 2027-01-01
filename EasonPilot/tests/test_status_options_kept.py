"""Which status was picked says little without the others on the list."""
import sqlite3

import pytest

from jobagent import config
from jobagent.apply import runner
from test_reuse import ROW, LLM, Site, _own_cache, browser  # noqa: F401

PAGE = """<form onsubmit="return false"><label for=q>%s*</label><select id=q required><option value="">Select One</option>%s</select>
<label for=r>Resume/CV*</label><input id=r type=file required><button type=submit>Submit Application</button></form>"""
STATUSES = ["U.S. Citizen", "Authorized for any employer", "Require work visa sponsorship (now or in the future)"]


@pytest.mark.parametrize(("label", "offered", "kept"), [("Work Authorization", STATUSES, STATUSES), ("Favourite Bridge", ["Old", "New", "Burnt"], None)])
def test_the_list_of_statuses_is_kept_with_the_answer(browser, tmp_path, monkeypatch, label, offered, kept):  # noqa: F811
    class A(Site):
        def __init__(self): self.html = PAGE % (label, "".join(f"<option>{o}</option>" for o in offered))
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    sheets = []
    ctx = runner.ApplyContext(llm=LLM(**{label: offered[-1]}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path,
                              db_path=tmp_path / "jobs.db", reviewer=lambda row, sheet: sheets.append(sheet) or [])
    out = runner.apply_job(browser, ROW, ctx)
    mine = next(q for q in out.answers if q["label"] == label)
    assert mine["value"] == offered[-1] and mine.get("options") == (kept and [*kept])
