"""One upload box and a letter that has to come along: the resume with the letter behind it, in one PDF. Fictional applicant,
local pages, no network."""
import json
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright
from pypdf import PdfReader
from test_cover_letter import GOOD, POSTING, RESUME, ROW, WANTS_IT, Writer, draft

from jobagent import config
from jobagent.apply import answers, cover_letter, forms, runner
from jobagent.apply.adapters import Greenhouse, Skip, Workday

NAME, LETTER = "Resume_Alex.pdf", "Alex_Rivera_Cover_Letter.pdf"
ONE = '<form><label>%s<input type=file id=r %s onchange="sent.push(files[0].name)"></label>%s<button type=button>%s</button></form><script>window.sent = window.sent || []</script>'
NO_AI = " Please do not use AI to write your application."


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page()
        b.close()


@pytest.fixture(scope="module")
def printed(tmp_path_factory):
    """A resume of two pages."""
    path = tmp_path_factory.mktemp("resume") / NAME
    cover_letter._print("<h1>Alex Rivera</h1><p>Screened 14,005 records</p><p style='break-before:page'>Second page of the resume</p>", path)
    return path


@pytest.fixture
def ctx(monkeypatch, tmp_path, printed):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(answers, "resume_text", lambda path: RESUME)
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    real = runner.resolve_file
    monkeypatch.setattr(runner, "resolve_file", lambda p, row, what, accept: printed if what == "resume" else real(p, row, what, accept))
    profile = {**config.profile()}
    profile["defaults"] = {**profile["defaults"], "cover_letter": "write_when_required"}
    return SimpleNamespace(profile=profile, row=ROW, llm=Writer(draft(GOOD)), posting=POSTING + WANTS_IT, answer_cache={}, field_options={}, corrections={}, resume_pdf=printed,
                           seen=[], binds=[], printed={}, mode="dry_run", qa=[], letter_sent=False, letter_inside=False, letter=None, started=1.0)


def show(page, label="Resume/CV*", box="required", more="", button="Submit Application"):
    page.set_content("<p></p>")
    page.evaluate("window.sent = []")
    page.set_content(ONE % (label, box, more, button))


def fill(page, ctx, adapter=Greenhouse):
    runner._fill_step(page, adapter(), forms.snapshot(page), ROW, ctx, ctx.resume_pdf, ctx.qa)
    return page.evaluate("sent")


def held(page):
    """What the employer gets: the text of each page of the file in the box."""
    data = page.locator("#r").evaluate("async e => Array.from(new Uint8Array(await e.files[0].arrayBuffer()))")
    path = config.DATA_DIR / "got.pdf"
    path.write_bytes(bytes(data))
    return [" ".join(p.extract_text().split()) for p in PdfReader(path).pages]


def test_the_letter_goes_behind_the_resume_in_the_only_box(page, ctx, printed):
    show(page)
    assert fill(page, ctx) == [NAME]  # once, under the resume's own name
    pages = held(page)
    assert len(pages) == 3 and "14,005 records" in pages[0] and pages[1] == "Second page of the resume" and "Dear Hiring Team" in pages[2] and ROW["title"] in pages[2]
    assert [(q["label"], q["value"], q["error"]) for q in ctx.qa] == [("Resume/CV", "resume", None), (runner.IN_RESUME, "cover_letter", None)]
    files = runner._sheet(page, Greenhouse(), ctx, ctx.qa)["files"]
    assert files[0] == {"label": "Resume/CV", "what": "resume", "file": NAME}  # the last check compares it with the resume chosen for the job
    assert files[1]["file"] == LETTER and "14,005 records" in files[1]["text"]
    fill(page, ctx)  # the page once more: this one doesn't show the file's name, so it goes in again, and never the resume alone
    assert len(held(page)) == 3 and len(ctx.llm.asked) == 1 and [q["value"] for q in ctx.qa].count("cover_letter") == 1


def test_the_last_check_sees_the_letter_even_when_the_page_was_drawn_again(page, ctx):
    show(page)
    fill(page, ctx)
    del ctx.qa[:]  # what _fill_step does when the site has drawn the page again
    assert [f["what"] for f in runner._sheet(page, Greenhouse(), ctx, ctx.qa)["files"]] == ["cover_letter", NAME]  # and the resume by the name it shows


@pytest.mark.parametrize("label, box", [
    ("Resume and cover letter as one PDF*", "required"), ("Please combine your cover letter and resume in a single document*", "required"), ("Cover Letter and Resume*", "required"),
    ("Resume and cover letter (one file)", "")])
def test_a_box_that_asks_for_both_in_one(page, ctx, label, box):
    """Whatever the posting says, and wherever the form ends."""
    ctx.posting = POSTING
    show(page, label, box, button="Next")
    assert fill(page, ctx) == [NAME] and len(held(page)) == 3 and [q["value"] for q in ctx.qa] == ["resume", "cover_letter"]


def test_a_box_that_asks_for_both_never_gets_the_resume_alone(page, ctx, monkeypatch):
    show(page, "Resume and cover letter as one PDF*", button="Next")
    ctx.posting = POSTING + NO_AI
    with pytest.raises(Skip, match="^申请表必填 cover letter：要和简历放在一个文件里「Resume and cover letter as one PDF.*要你自己写"):
        fill(page, ctx)
    ctx.posting = POSTING
    monkeypatch.setattr(cover_letter, "PdfWriter", lambda: (_ for _ in ()).throw(ValueError("broken")))
    with pytest.raises(Skip, match="没合成一个 PDF：ValueError broken"):
        fill(page, ctx)
    ctx.profile = {**ctx.profile, "defaults": {**ctx.profile["defaults"], "cover_letter": "skip_job_if_required"}}
    with pytest.raises(Skip, match="^申请表必填 cover letter$"):
        fill(page, ctx)
    assert page.evaluate("sent") == []


@pytest.mark.parametrize("label", ["Resume, Cover Letter, and Transcript (one PDF)*", "Cover letter and resume with two writing samples*", "Cover letter (not your resume)*", "Cover letter. Do not upload your resume*"])
def test_a_third_paper_or_the_letter_by_itself_still_stops(page, ctx, label):
    show(page, label)
    with pytest.raises(Skip, match="^申请表必填 cover letter"):
        fill(page, ctx)
    assert page.evaluate("sent") == []


@pytest.mark.parametrize("posting, more, button, box", [
    (POSTING, "", "Submit Application", "required"),                                                 # nobody wants a letter
    (POSTING + WANTS_IT, "", "Next", "required"),                                                    # a later page may take the letter
    (POSTING + WANTS_IT, "<label>Cover letter<textarea></textarea></label>", "Submit", "required"),  # it has a place of its own
    (POSTING + WANTS_IT + NO_AI, "", "Submit", "required"),                                          # none can be written
    (POSTING + WANTS_IT, "", "Submit", "required accept='.doc,.docx'")])                             # the box takes no PDF
def test_otherwise_the_resume_goes_alone_as_before(page, ctx, posting, more, button, box):
    ctx.posting = posting
    show(page, more=more, button=button, box=box)
    assert fill(page, ctx) == [NAME] and len(held(page)) == 2
    assert "resume" in [q["value"] for q in ctx.qa] and runner.IN_RESUME not in [q["label"] for q in ctx.qa]


def test_a_letter_box_of_its_own_gets_the_letter_as_before(page, ctx):
    show(page, more="<label>Cover Letter<input type=file id=c></label>")
    assert fill(page, ctx) == [NAME] and len(held(page)) == 2 and page.locator("#c").evaluate("e => e.files[0].name") == LETTER


def test_nothing_is_joined_that_does_not_read_back_the_same(ctx, printed, tmp_path, monkeypatch):
    letter = tmp_path / LETTER
    cover_letter._print("<p>Dear Hiring Team</p>", letter)
    before = printed.read_bytes()
    path = cover_letter.join("j1", printed, letter)
    assert path == runner.resolve_file(ctx.profile, ROW, runner.RESUME_AND_LETTER, "") and path.name == NAME and printed.read_bytes() == before
    assert cover_letter.on_file("j1") is None  # it isn't taken for the letter
    with pytest.raises(cover_letter.NoLetter, match="没有 PDF 版"):
        cover_letter.join("j1", tmp_path / "Resume_Alex.docx", letter)
    broken = tmp_path / "broken" / NAME
    broken.parent.mkdir()
    broken.write_bytes(b"%PDF-1.4")
    with pytest.raises(cover_letter.NoLetter, match="没合成"):
        cover_letter.join("j1", broken, letter)
    empty = tmp_path / "empty" / NAME
    empty.parent.mkdir()
    cover_letter._print("<div></div>", empty)  # a picture of a resume: nothing to read
    with pytest.raises(cover_letter.NoLetter, match="不一样"):
        cover_letter.join("j1", empty, letter)


def test_a_letter_the_last_check_refuses_is_written_anew(page, ctx, monkeypatch, tmp_path):
    show(page)
    fill(page, ctx)
    ctx.reviewer, ctx.db_path = lambda row, sheet: ["求职信写错公司"], None
    monkeypatch.setattr(runner.reuse, "drop", lambda *a: None)
    with pytest.raises(runner.Blocked, match="总核对"):
        runner._review(page, Greenhouse(), ctx, ctx.qa, lambda tag: None)
    assert "stopped" in json.loads((tmp_path / "cover_letters/j1/letter.json").read_text())


def test_a_form_given_back_empty_gets_both_again(page, ctx):
    """JazzHR loses its files when it gives a form back."""
    show(page)
    fill(page, ctx)
    show(page)
    assert runner._files_again(page, Greenhouse(), ctx, ctx.qa) == [NAME] and len(held(page)) == 3


def test_workday_takes_the_letter_as_a_file_of_its_own(page, ctx, monkeypatch):
    from test_cover_letter import WORKDAY
    monkeypatch.setattr(Workday, "_entries", lambda self, page: {})
    page.set_content("<p></p>")
    page.set_content(WORKDAY)
    runner._fill_step(page, Workday(), forms.snapshot(page), ROW, ctx, ctx.resume_pdf, ctx.qa)
    assert page.locator("#uploads span").all_inner_texts() == [NAME, LETTER] and not ctx.letter_inside


ASK = "<label>Have you uploaded both your resume and cover letter?*<select required><option>Select One<option>Yes, both<option>No</select></label>"


def test_says_both_are_there(page, ctx):
    show(page, more=ASK)
    fill(page, ctx)
    assert page.locator("select").input_value() == "Yes, both" and len(held(page)) == 3


def test_which_boxes_want_both():
    f = lambda label, note="", kind="file": {"kind": kind, "label": label, "note": note}  # noqa: E731
    assert all(cover_letter.both_in_one(x) for x in (f("Upload your resume and cover letter as one document"), f("Resume and Cover Letter", "Please combine your resume and letter into one PDF"),
                                                     f("Resume and cover letter (both required)"), f("Cover letter/CV"), f("Resume and cover letter in one PDF", "Files must not exceed 5 MB")))
    assert not any(cover_letter.both_in_one(x) for x in (f("Resume/CV and Cover Letter"), f("Cover Letter"), f("Resume"), f("Resume, cover letter and references in one PDF"),
                                                         f("Resume and cover letter in one PDF", "Add your unofficial transcript"), f("Resume and cover letter in one PDF", kind="textarea")))
