"""A box to agree to stops a job before the last check: the page's words are kept, so that he can be asked with the whole text at hand."""
import pytest

from jobagent import config
from jobagent.apply import runner
from test_reuse import ROW, LLM, Site, _own_cache, browser  # noqa: F401

TERMS = "Background checks include fingerprints sent to the police, and badges may use a scan of your hand."
PAGE = """<form onsubmit="return false"><p>%s</p><label for=q>%s*</label><select id=q required><option value="">Select One</option><option>Yes</option><option>No</option></select>
<label for=r>Resume/CV*</label><input id=r type=file required><button type=submit>Submit Application</button></form>"""


@pytest.fixture
def stop(browser, tmp_path, monkeypatch):  # noqa: F811
    def run(question):
        class A(Site):
            def __init__(self): self.html = PAGE % (TERMS, question)
        monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
        monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
        monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
        ctx = runner.ApplyContext(llm=LLM(**{question: "UNKNOWN"}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path,
                                  db_path=tmp_path / "jobs.db", reviewer=lambda row, sheet: [])
        out = runner.apply_job(browser, ROW, ctx)
        return out, tmp_path / "data" / "debug" / f"terms-{ROW['id']}.txt"
    return run


def test_the_words_around_a_consent_are_kept(stop):
    out, kept = stop("Do you consent to these terms and conditions?")
    assert out.status == "blocked" and "有必填题答不了" in out.reason
    assert TERMS in kept.read_text(encoding="utf-8")


def test_an_ordinary_question_keeps_nothing(stop):
    out, kept = stop("Is your favourite bridge in Springfield?")
    assert out.status == "blocked" and not kept.exists()
