"""QC of batch 71: boxes parked above a scrolled pane, Phenom's standing hints and hidden complaints.
Fictional applicant, local pages, no network."""
import pytest

from jobagent import config
from jobagent.apply import answers, forms
from jobagent.apply.ats_phenom import Phenom
from test_phenom import LONG, ROW, browser, job, site  # noqa: F401
from test_reuse import LLM

LAST, TALL = "<label for=last>last</label><input id=last>", '<p style="height:7000px">x</p>'


def box(style=""):
    return f'<label for=trap>trap</label><input id=trap style="{style}">'


@pytest.mark.parametrize("pane, inner, read_too", [
    ("height:300px;overflow:auto", box(), True),
    ("height:300px;overflow:auto;position:relative", f'<div style="position:absolute;top:0">{box()}</div>', True),  # moves with the pane
    ("height:300px;overflow:auto;transform:translateX(0)", f'<div style="position:absolute;top:0">{box()}</div>', True),
    ("height:300px;overflow:auto", box("position:absolute;top:-400px"), False),  # parked above the page, whatever the pane does
    ("height:300px;overflow:auto", f'<div style="position:absolute;top:-5000px"><div>{box()}</div></div>', False),
    ("height:300px;overflow:auto;position:relative", f'<div style="position:fixed;top:-200px">{box()}</div>', False),  # a header that is pushed out of sight
    ("height:300px;overflow:auto;position:relative", box("position:absolute;top:-300px"), False),
    ("height:300px;overflow:auto", box("position:absolute;left:-9999px"), False)])
def test_a_scrolled_pane_shows_no_box_that_is_parked(site, pane, inner, read_too):  # noqa: F811
    page = site(f'<!doctype html><div id=p style="{pane}">{inner}{TALL}{LAST}</div>')
    page.evaluate("document.getElementById('p').scrollTop = 99999")
    assert page.evaluate("document.getElementById('trap').getBoundingClientRect().bottom < 0 || document.getElementById('trap').getBoundingClientRect().right < 0")
    assert [f["label"] for f in forms.snapshot(page, None).fields] == (["trap", "last"] if read_too else ["last"])


# ---------------------------------------------------------------- Phenom


@pytest.mark.parametrize("beside, said, wrong", [
    ("", "<p class='help-block'>Maximum characters allowed: 500</p>", []), ("", "<span>Maximum characters allowed 12/500</span>", []),  # there from the start
    ("", "<div class='error-detail'>Maximum characters allowed: 500</div>", ["写得太长"]), ("", "<p style='color:#c00'>Maximum characters allowed 500</p>", ["写得太长"]),
    ("", "<div>Maximum length exceeded</div>", ["写得太长"]), ("", "<div>Max length allowed is 200 characters.</div>", ["写得太长"]),
    ("<p style='visibility:hidden'>Unable to upload resume</p>", "", []), ("<p style='opacity:0'>Unable to upload resume</p>", "", []),
    ("<div style='height:0;overflow:hidden'><p>Unable to upload resume</p></div>", "", []),
    ("<a>Resume_Alex_Rivera.pdf (82 KB)</a><p>Unable to upload resume</p>", "", []),
    ("<p>Unable to upload Resume_Alex_Rivera.pdf</p>", "", ["简历没有传上去"]), ("<p>Unable to upload <b>Resume_Alex_Rivera.pdf</b></p>", "", ["简历没有传上去"])])
def test_only_a_complaint_that_is_seen_counts(site, tmp_path, beside, said, wrong):  # noqa: F811
    page, a = site(LONG.replace("INSIDE", beside).replace("FILE", "").replace("SAID", said)), Phenom()
    (resume := tmp_path / "Resume_Alex_Rivera.pdf").write_bytes(b"%PDF-1.4")
    page.set_input_files("input[type=file]", str(resume))
    got = a.check(page, forms.snapshot(page, a.root), job(row=ROW))
    assert len(got) == len(wrong) and all(w in g for w, g in zip(wrong, got))


# ---------------------------------------------------------------- a list of languages nobody could read


@pytest.mark.parametrize("says, value", [("English; Chinese (Mandarin) – Native", "English"), ("English", "English"),
                                         ("The applicant speaks Chinese and English and may pick either of the two", None)])
def test_the_first_language_the_planner_names(monkeypatch, says, value):
    monkeypatch.setattr(answers, "rules_for", lambda label, employer="": ["The applicant's languages are Chinese (Mandarin, native) and English. Where the list has several kinds: Mandarin"])
    f = {"id": "f1", "kind": "combobox", "label": "Language", "required": False, "value": "", "options": [], "note": ""}
    out = answers.plan([f], LLM(Language=says), config.profile(), ROW, config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    assert [i.value for i in out.items] == ([value] if value else [])
