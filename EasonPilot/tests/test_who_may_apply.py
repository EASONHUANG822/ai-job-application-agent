"""The whole way with a question of Teamtailor's that rules the applicant out. Made-up applicant, no network."""
import time

from jobagent import config
from jobagent.apply import runner
from jobagent.apply.ats_teamtailor import Teamtailor
from test_reuse import LLM, ROW, _own_cache, browser  # noqa: F401
from test_small_systems import AUTHORIZED, NEARBY, who_may_apply, yes_no


def test_the_job_is_skipped_at_once_and_the_question_named(browser, tmp_path, monkeypatch):  # noqa: F811
    class Here(Teamtailor):
        def open(self, page, row, ctx, snapshot):
            page.set_content(who_may_apply(yes_no("a", AUTHORIZED, "No"), yes_no("b", NEARBY, "No")))

        def handle_auth(self, page, snap, ctx):
            return False
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": Here())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    monkeypatch.setattr(runner, "_shut", lambda page: None, raising=False)
    llm = LLM(**{AUTHORIZED: "Yes", NEARBY: "No", "Email": "alex@example.com"})
    ctx = runner.ApplyContext(llm=llm, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db")
    began = time.monotonic()
    out = runner.apply_job(browser, {**ROW, "ats": "teamtailor"}, ctx)
    assert out.status == "skip" and "网站规定：" in out.reason and NEARBY in out.reason and "不符合就不能申请" in out.reason, (out.status, out.reason)
    assert time.monotonic() - began < 30
