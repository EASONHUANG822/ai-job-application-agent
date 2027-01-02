"""The same through the real loop that fills a form: no certificate row is left when "Save and Continue" is pressed, and right answers at a
Teamtailor form that always prints its sentence are no reason to skip the job. Made-up applicant, no network."""
import pytest

from jobagent import config
from jobagent.apply import runner
from jobagent.apply.ats_taleo import Taleo
from jobagent.apply.ats_teamtailor import Teamtailor
from test_reuse import LLM, ROW, _own_cache, browser  # noqa: F401
from test_small_systems import AUTHORIZED, NEARBY, who_may_apply, yes_no
from test_sp80_qc import rows


def run(browser, tmp_path, monkeypatch, base, html, ats, **said):  # noqa: F811
    seen = []

    class Here(base):
        def open(self, page, row, ctx, snapshot):
            page.expose_function("told", lambda n: seen.append(n))
            page.set_content(html)

        def handle_auth(self, page, snap, ctx):
            return False
    monkeypatch.setattr(runner, "adapter_for", lambda a, url="": Here())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    monkeypatch.setattr(runner, "_shut", lambda page: None, raising=False)
    ctx = runner.ApplyContext(llm=LLM(**said), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db")
    return runner.apply_job(browser, {**ROW, "ats": ats}, ctx), seen


def test_no_empty_row_is_left_when_the_page_is_turned(browser, tmp_path, monkeypatch):  # noqa: F811
    html = """<div id="content"><form><label for="mail">Email</label><input id="mail" type="text">%s
      <input type="button" value="Save and Continue" id="et-page_0-next" onclick="told(document.querySelectorAll('a[id$=cmdRemoveCertification]').length)"></form></div>""" % rows(3)
    _, seen = run(browser, tmp_path, monkeypatch, Taleo, html, "taleo", Email="alex@example.com")
    assert seen and seen[0] == 0, seen


@pytest.mark.parametrize("nearby, status", [("Yes", "dry_run"), ("No", "skip")])
def test_a_sentence_that_is_always_printed(browser, tmp_path, monkeypatch, nearby, status):  # noqa: F811
    html = who_may_apply(yes_no("a", AUTHORIZED, "No"), yes_no("b", NEARBY, "No")).replace("getElementById('note').hidden = ", "getElementById('note').hidden = false && ")
    out, _ = run(browser, tmp_path, monkeypatch, Teamtailor, html, "teamtailor", **{AUTHORIZED: "Yes", NEARBY: nearby, "Email": "alex@example.com", "Why this role?": "Because."})
    assert out.status == status, (out.status, out.reason)
