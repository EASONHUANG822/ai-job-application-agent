"""QC: two jobs, one after the other in one worker (one ApplyContext), forms of two pages."""
import pytest
from jobagent import config
from jobagent.apply import runner
from test_reuse import ROW, LLM, Site, _own_cache, browser, fill  # noqa: F401
CLAUSE = "I hereby waive any and all rights and claims I may have regarding the employer."
TWO = """<form id=f onsubmit="return false"><p>%s</p><label for=n>First Name*</label><input id=n required><button type=button onclick="go()">Next</button></form>
<script>window.tries=0;function go(){ if(%d && !window.tries++){document.body.insertAdjacentHTML('beforeend','<p>one more moment</p>');return}
document.getElementById('f').innerHTML='<p>%s</p><label for=c>City*</label><input id=c required><label for=r>Resume/CV*</label><input id=r type=file required><button type=submit>Submit Application</button>'}</script>"""

@pytest.fixture
def two(browser, tmp_path, monkeypatch):  # noqa: F811
    sheets, pages = [], []
    class A(Site):
        def __init__(self): self.html = pages.pop(0)
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{"City": "Springfield"}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path,
                              db_path=tmp_path / "jobs.db", reviewer=lambda row, sheet: sheets.append(sheet) or [])
    def go(*args):
        pages.append(TWO % args); n = len(sheets); out = runner.apply_job(browser, ROW, ctx)
        assert out.status == "dry_run", out.reason
        return sheets[n:][-1]["binds"]
    return go

def test_a_clause_on_the_first_page_is_seen_at_the_end(two):
    assert two(CLAUSE, 0, "") == [CLAUSE]

def test_seen_once_when_the_page_did_not_turn_at_first_and_both_show_it(two):
    assert two(CLAUSE, 1, CLAUSE) == [CLAUSE]

def test_the_next_employers_form_has_nothing_of_it(two):
    two(CLAUSE, 0, "")
    assert two("Thank you for your interest.", 0, "") == []

OWN = "I am not currently employed, and I have never signed a non-compete, non-solicitation or confidentiality agreement with an employer."
def test_the_applicants_own_answer_on_a_review_page_is_not_a_clause(browser, tmp_path, monkeypatch):  # noqa: F811
    html = """<form id=f onsubmit="return false"><label for=n>Explain your obligations*</label><input id=n required><button type=button onclick="go()">Next</button></form>
<script>function go(){const v=document.getElementById('n').value;document.getElementById('f').innerHTML='<p>'+v+'</p><p>%s</p><label for=r>Resume/CV*</label><input id=r type=file required><button type=submit>Submit Application</button>'}</script>""" % CLAUSE
    sheets = []
    class A(Site):
        def __init__(self): self.html = html
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": A())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{"Explain your obligations": OWN}), profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path,
                              db_path=tmp_path / "jobs.db", reviewer=lambda row, sheet: sheets.append(sheet) or [])
    out = runner.apply_job(browser, ROW, ctx)
    assert out.status == "dry_run", out.reason
    assert any(OWN == f["value"] for f in sheets[-1]["fields"]), sheets[-1]["fields"]
    assert sheets[-1]["binds"] == [CLAUSE]
