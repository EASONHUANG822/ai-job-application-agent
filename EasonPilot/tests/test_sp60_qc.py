"""QC of batch 51: what counts as an attachment left from an earlier visit, years of something else, Akuna's second name.
Fictional applicant, local pages, no network."""
import pytest
from test_letter_in_one_pdf import LETTER, NAME, POSTING, ctx, page, printed  # noqa: F401
from test_cover_letter import ROW
from test_form_says_it_sponsors import AKUNA, _conflict, _sheet
from test_stuck_boxes import profile

from jobagent.apply import answers, forms, runner
from jobagent.apply.adapters import Greenhouse

FORM = """<form><label>Resume/CV*<input type=file id=r required onchange="drawn(this)"></label><br><label>Cover Letter*<input type=file id=c required onchange="drawn(this)"></label>%s
<label>First name<input value=Alex></label><button type=button>Submit Application</button></form><script>function drawn(e) { const l = e.closest('label'), n = e.files[0].name; %s }</script>"""
ANEW = "const s = document.createElement('span'), i = e.cloneNode(); s.textContent = ' ' + n; i.value = ''; e.replaceWith(s); l.appendChild(i);"
OLD = "<label>Additional documents%s<input type=file></label>"
MINE = [("Resume/CV", "resume", NAME), ("Cover Letter", "cover_letter", LETTER)]


def told(page, ctx, more="", then=""):  # noqa: F811
    ctx.posting = POSTING
    page.set_content("<p></p>")
    page.set_content(FORM % (more, then))
    runner._fill_step(page, Greenhouse(), forms.snapshot(page), ROW, ctx, ctx.resume_pdf, ctx.qa)
    return [(f["label"], f["what"], f["file"]) for f in runner._sheet(page, Greenhouse(), ctx, ctx.qa)["files"]]


@pytest.mark.parametrize("then", [
    "", ANEW,  # An employer's way
    "const s = document.createElement('span'); s.textContent = ' ' + n; l.insertBefore(s, e);",
    "const i = e.cloneNode(); i.value = ''; l.textContent = n; l.appendChild(i);",                          # Breezy's
    "l.firstChild.textContent = 'Replace ' + l.firstChild.textContent;",
    "const b = document.createElement('button'); b.type = 'button'; b.textContent = 'Remove'; l.insertBefore(b, e);"])
def test_the_letter_of_this_visit_is_no_old_one(page, ctx, then):  # noqa: F811
    """The words at its box changed with the upload: it was told of a second time, by its name, and the last check stopped the application."""
    assert told(page, ctx, then=then) == MINE


@pytest.mark.parametrize("then", ["", ANEW])
def test_an_old_letter_in_another_box_is_told_of_all_the_same(page, ctx, then):  # noqa: F811
    """Every letter of his has the same file name, whatever job it was written for."""
    files = told(page, ctx, more=OLD % f" {LETTER}", then=then)
    assert files[:2] == MINE and [f[1:] for f in files[2:]] == [(LETTER, LETTER)] and "Additional documents" in files[2][0]


def test_an_old_letter_beside_the_resume_that_holds_the_new_one(monkeypatch):
    monkeypatch.setattr(runner, "_note_letter_inside", lambda ctx, qa: None)
    monkeypatch.setattr(runner.cover_letter, "text", lambda path: "Dear Hiring Team")
    qa = [{"label": "Resume/CV", "kind": "file", "value": "resume", "error": None, "nth": 0}, {"label": runner.IN_RESUME, "kind": "file", "value": "cover_letter", "error": None, "nth": 0}]
    fields = [{"label": "Resume/CV", "kind": "file", "value": NAME, "nth": 0}, {"label": "Cover letter (optional)", "kind": "file", "value": LETTER, "nth": 0}]
    assert _sheet(monkeypatch, fields, qa)[2:] == [("Cover letter (optional)", LETTER, LETTER)]


def test_each_of_several_boxes_with_the_same_words(monkeypatch):
    box = lambda nth, value: {"label": "Additional document", "kind": "file", "value": value, "nth": nth}  # noqa: E731
    qa = [{"label": "Resume", "kind": "file", "value": "resume", "error": None, "nth": 0}, {"label": "Additional document", "kind": "file", "value": "Transcript_Alex_Rivera.pdf", "error": None, "nth": 0},
          {"label": "Additional document", "kind": "file", "value": "x", "error": "too large", "nth": 2}]
    fields = [box(0, "Transcript_Alex_Rivera.pdf"), box(1, "Old_Letter.pdf"), box(2, "Portfolio_Alex.pdf")]
    assert [f[1] for f in _sheet(monkeypatch, fields, qa)] == ["resume", "Transcript_Alex_Rivera.pdf", "Old_Letter.pdf"]


def test_two_inputs_of_one_box_are_one_file(monkeypatch):
    qa = [{"label": "Resume", "kind": "file", "value": "resume", "error": None, "nth": 0}]
    assert _sheet(monkeypatch, [{"label": "Resume", "kind": "file", "value": "r.pdf", "nth": n} for n in (0, 1)], qa) == [("Resume", "resume", "r.pdf")]


@pytest.mark.parametrize("name", ["Resume_Alex_Rivera_Summer_Analyst.pdf", "Resume_Alex.pdf"])
def test_a_name_the_site_wanted_shorter(monkeypatch, name):
    monkeypatch.setattr(runner.forms, "SENT_AS", {"r.pdf": name})
    qa = [{"label": "Resume", "kind": "file", "value": "resume", "error": None, "nth": 0}]
    assert _sheet(monkeypatch, [{"label": f"Resume {name}", "kind": "file", "value": name, "nth": 0}], qa) == [("Resume", "resume", "r.pdf")]


@pytest.mark.parametrize("label, right", [
    ("Can you work in the U.S. without sponsorship over the next 5 years?", "No"),
    ("Can you work in the U.S. without sponsorship for a period of at least five years?", "No"),
    ("Can you work in the U.S. without sponsorship for 4-5 years?", "No"),
    ("Do you have the right to work in the US for at least 5 years without sponsorship?", "No"),
    ("Can you work in the U.S. without sponsorship? This must be so for at least the next 4 years.", "No"),
    ("Can you work in the U.S. without sponsorship for the next 3 years?", "Yes"),
    ("Are you able to work in the U.S. without sponsorship and have you worked in retail for at least 5 years?", "Yes"),
    ("Are you able to work in the U.S. without sponsorship? We have been in business for 10 years.", "Yes"),
    ("Our program lasts for four years. Can you work in the U.S. without sponsorship during the summer?", "Yes"),
    ("Have you been enrolled for at least 4 years and can work in the US without sponsorship?", "Yes"),
    ("Are you able to work in the United States without sponsorship this summer? (Our interns have been with us for 10 years.)", "Yes")])
def test_years_of_work_without_sponsorship_and_other_years(label, right):
    p = profile(requires_sponsorship_now_or_future=False, requires_sponsorship_now=False)
    assert _conflict(label, right, p) is None and _conflict(label, {"Yes": "No", "No": "Yes"}[right], p)


@pytest.mark.parametrize("company, right", [("Akuna Capital University", "Yes"), ("Akuna Capital LLC", "Yes"), ("Akuna Bio", "No"), ("Capital University", "No"), ("Capital One", "No")])
def test_both_names_of_akuna_and_nobody_else(monkeypatch, company, right):
    """jobs.db has one of the two jobs that wait under "Akuna Capital University"; the job board calls both "Akuna Capital"."""
    monkeypatch.setattr(answers, "_entries", lambda: [{"match": "x", "answer": "Yes", "company": "Akuna Capital", "offers_sponsorship": True}])
    p = answers.job_profile(profile(requires_sponsorship_now_or_future=False, requires_sponsorship_now=False, requires_sponsorship_if_offered=True), {"company": company, "screen_json": "{}"})
    asked = AKUNA.replace("States?", "States (e.g. H-1B, TN, E-3)?")
    assert _conflict(asked, right, p) is None and _conflict(asked, {"Yes": "No", "No": "Yes"}[right], p)
