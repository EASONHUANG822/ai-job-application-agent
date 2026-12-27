"""The letter a form insists on: only what the resume and the facts say, one page, none where AI is not wanted. Fictional applicant,
local pages, no network."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, screen
from jobagent.apply import answers, cover_letter, forms, runner
from jobagent.apply.adapters import Greenhouse, Skip
from jobagent.jd import JobDetail

SOURCES = """Built the team's Excel valuation model and checked inputs against three course files.
Used a reverse DCF to test the case price of $171.50 per share.
Screened 14,005 records to identify 1,885 robotics firms
Availability: Summer 2027"""
RESUME = f"Alex Rivera\n{SOURCES}"
POSTING = "Acme Studios is hiring a data analyst intern in Austin for 10 weeks. You will organize datasets and prepare weekly reports. " * 4
NAMED = "The Data Analyst internship at Acme Studios covers organizing datasets."
FILLER = "The posting lists organizing datasets and preparing reports for the finance team over the whole summer as daily duties. " * 14
GOOD = ("I screened 14,005 records to identify 1,885 robotics firms, and this internship also covers organizing datasets.", "Screened 14,005 records to identify 1,885 robotics firms")
ROW = {"id": "j1", "company": "Acme Studios", "title": "Data Analyst Intern (Austin) - Summer 2027", "resume": "SDE", "ats": "greenhouse", "url": "https://x.test/1"}


def draft(*pairs, named=NAMED, filler=FILLER):
    return {"paragraphs": [f"{named} {filler}", " ".join(s for s, _ in pairs)], "backing": [{"sentence": s, "source": b} for s, b in pairs if b], "forbids_ai": ""}


def wrong(*pairs, **kw):
    return " / ".join(cover_letter.problems(draft(*pairs, **kw), SOURCES, "Acme Studios", ROW["title"]))


def test_a_letter_that_keeps_to_the_sources_passes():
    assert wrong(GOOD, ("I checked the inputs of the valuation model against three course files.", "checked inputs against three course files")) == ""


@pytest.mark.parametrize("pair, says", [
    (("I screened 15,000 records.", "Screened 14,005 records"), "15000"),
    (("I am available for all 10 weeks.", "Availability: Summer 2027"), "facts: 10"),   # the posting's figure is not the applicant's
    (("I led a team of analysts at a bank.", ""), "no source line"),
    (("I led a team of analysts at a bank.", "Led a team of analysts"), "not in the resume"),
    (("This work is why I am interested in finance.", "Used a reverse DCF"), "motives or feelings"),
    (("I checked a valuation model with Claude.", "checked inputs against three course files"), "AI tools"),
    (("I wrote this letter without any AI help.", ""), "AI tools"),
    (("I do not need visa sponsorship.", ""), "visa"),
    (("I worked at [Company].", "Used a reverse DCF"), "placeholder")])
def test_what_is_made_up_or_does_not_belong_is_found(pair, says):
    assert says in wrong(GOOD, pair)


def test_the_employer_and_the_job_have_to_be_named():
    assert "Acme Studios, is missing" in wrong(GOOD, named="The Data Analyst internship covers organizing datasets.")
    assert "not named" in wrong(GOOD, named="The Marketing internship at Acme Studios covers organizing datasets.")
    assert "words" in wrong(GOOD, filler="") and "words" in wrong(GOOD, filler=FILLER * 2)
    studio = cover_letter.problems(draft(GOOD, named="The 3M Data Analyst internship at 3M covers organizing datasets."), SOURCES, "3M", "Data Analyst Intern")
    assert studio == []  # a figure in the employer's own name


class Writer:
    def __init__(self, *replies):
        self.replies, self.asked, self.systems = list(replies), [], []

    def json_chat(self, system, user, **kw):
        self.systems.append(system)
        self.asked.append(user)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def compose(llm, posting=POSTING, asked=""):
    return cover_letter.write(llm, "", RESUME, ROW["company"], ROW["title"], posting, asked)


def test_a_bad_draft_is_corrected_once():
    bad, good = draft(GOOD, ("I led a bank.", "")), draft(GOOD)
    llm = Writer(bad, good)
    assert "14,005" in " ".join(compose(llm)) and len(llm.asked) == 2 and "no source line" in llm.asked[1] and "I led a bank" in llm.asked[1]
    with pytest.raises(cover_letter.NoLetter, match="两稿"):
        compose(llm := Writer(bad))
    assert len(llm.asked) == 2


@pytest.mark.parametrize("rule, asked, stops", [
    ("Please do\nnot\nuse ChatGPT for your application.", "", True), ("", "Write it in your own words", True),
    ("Read more about appropriate hiring manager, recruiting team, and candidate AI at CRA", "", True),  # An employer
    ("Do not use AI during interviews.", "", False), ("We use AI to match people with jobs.", "", False)])
def test_no_letter_where_ai_is_not_wanted(rule, asked, stops):
    llm = Writer(draft(GOOD))
    if not stops:
        assert compose(llm, f"{POSTING}\n{rule}", asked)
        return
    with pytest.raises(cover_letter.NoLetter, match="要你自己写"):
        compose(llm, f"{POSTING}\n{rule}", asked)
    assert not llm.asked
    with pytest.raises(cover_letter.NoLetter, match="from a person"):  # one that only the writer noticed
        compose(Writer({**draft(GOOD), "forbids_ai": "We value letters from a person."}), f"{POSTING} We value letters from a person.")


@pytest.fixture
def ctx(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(answers, "resume_text", lambda path: RESUME)
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    profile = {**config.profile()}
    profile["defaults"] = {**profile["defaults"], "cover_letter": "write_when_required"}
    return SimpleNamespace(profile=profile, row=ROW, llm=Writer(draft(GOOD)), posting=POSTING, answer_cache={}, field_options={}, corrections={}, resume_pdf=None,
                           seen=[], binds=[], printed={}, mode="dry_run", qa=[])


def prepare(ctx, **kw):
    return cover_letter.prepare(ctx.llm, ctx.profile, {**ROW, **kw}, Path("r.pdf"), ctx.posting)


def test_one_page_with_every_word_kept_and_used_again(ctx, tmp_path, monkeypatch):
    path = prepare(ctx)
    said = cover_letter.text(path)
    assert path == tmp_path / "cover_letters" / "j1" / "Alex_Rivera_Cover_Letter.pdf" == runner.resolve_file(ctx.profile, ROW, "cover_letter", "")
    assert "14,005 records" in said and "Dear Hiring Team" in said and ROW["title"] in said and [p.name for p in path.parent.glob("*.pdf")] == [path.name]
    told = ctx.llm.systems[0]
    assert "F-1" not in told and "Decline" not in told and "555" not in told and "Ann Arbor" in told
    assert prepare(ctx) == path and len(ctx.llm.asked) == 1
    cover_letter.reject("j1", ["求职信里写错了公司名"])   # the last check refused it: another one, which knows why
    prepare(ctx)
    assert len(ctx.llm.asked) == 2 and "写错了公司名" in ctx.llm.asked[1]
    monkeypatch.setattr(answers, "resume_text", lambda path: RESUME + "\nA new line")
    prepare(ctx)
    assert len(ctx.llm.asked) == 3  # the resume has changed since


def test_a_posting_that_cannot_be_read_gets_no_letter(ctx, monkeypatch):
    ctx.posting = ""
    monkeypatch.setattr(cover_letter.jd, "fetch_detail", lambda *a: None)
    with pytest.raises(cover_letter.NoLetter, match="读不到岗位描述"):
        prepare(ctx)
    monkeypatch.setattr(cover_letter.jd, "fetch_detail", lambda *a: JobDetail(POSTING, "greenhouse"))
    assert prepare(ctx).exists()


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page()
        b.close()


FORM = """<form><label>Resume/CV*<input type=file id=r required></label><label>Cover Letter%s<input type=file id=c %s></label></form>"""


def fill(page, ctx, resume, qa):
    return runner._fill_step(page, Greenhouse(), forms.snapshot(page), ROW, ctx, resume, qa)


@pytest.fixture
def resume(tmp_path, monkeypatch):
    path, real = tmp_path / "Resume_Alex.pdf", runner.resolve_file
    path.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(runner, "resolve_file", lambda p, row, what, accept: path if what == "resume" else real(p, row, what, accept))
    return path


def test_the_letter_is_uploaded_and_shown_to_the_last_check(page, ctx, resume):
    page.set_content(FORM % ("*", "required"))
    fill(page, ctx, resume, ctx.qa)
    up = "e => e.files[0] && e.files[0].name"
    assert page.locator("#r").evaluate(up) == "Resume_Alex.pdf" and page.locator("#c").evaluate(up) == "Alex_Rivera_Cover_Letter.pdf"
    assert [(q["label"], q["value"], q["error"]) for q in ctx.qa] == [("Resume/CV", "resume", None), ("Cover Letter", "cover_letter", None)]
    files = runner._sheet(page, Greenhouse(), ctx, ctx.qa)["files"]
    assert files[0] == {"label": "Resume/CV", "what": "resume", "file": "Resume_Alex.pdf"}  # as before
    assert files[1]["file"] == "Alex_Rivera_Cover_Letter.pdf" and "14,005 records" in files[1]["text"]


@pytest.mark.parametrize("why, fields, dropped", [("求职信写错公司", ["Cover Letter"], True), ("求职信写错公司", None, True), ("毕业时间不对", ["Graduation"], False)])
def test_a_letter_the_last_check_refuses_is_not_sent_again(page, ctx, resume, monkeypatch, tmp_path, why, fields, dropped):
    class Problem(str):
        pass
    page.set_content(FORM % ("*", "required"))
    fill(page, ctx, resume, ctx.qa)
    problem = Problem(why)
    problem.fields = fields
    ctx.reviewer, ctx.db_path = lambda row, sheet: [problem], None
    monkeypatch.setattr(runner.reuse, "drop", lambda *a: None)
    with pytest.raises(runner.Blocked, match="总核对"):
        runner._review(page, Greenhouse(), ctx, ctx.qa, lambda tag: None)
    record = json.loads((tmp_path / "cover_letters/j1/letter.json").read_text())
    assert ("stopped" in record) is dropped and ("made_for" in record) is not dropped


def test_only_a_box_that_insists_gets_one(page, ctx, resume):
    page.set_content(FORM % ("", ""))
    fill(page, ctx, resume, ctx.qa)
    assert [q["value"] for q in ctx.qa] == ["resume"] and not ctx.llm.asked


def test_without_the_setting_or_a_letter_the_job_is_skipped_as_before(page, ctx, resume):
    page.set_content(FORM % ("*", "required"))
    ctx.posting += "Please do not use AI to write your application."
    with pytest.raises(Skip, match="^申请表必填 cover letter：.*要你自己写"):
        fill(page, ctx, resume, [])
    ctx.profile = config.profile()
    with pytest.raises(Skip, match="^申请表必填 cover letter$"):
        fill(page, ctx, resume, [])
    ctx.profile = {**ctx.profile, "defaults": {**ctx.profile["defaults"], "cover_letter": "write_when_required"}}
    page.set_content('<form><label>Resume and Cover Letter (one file)*<input type=file required></label></form>')
    with pytest.raises(Skip, match="^申请表必填 cover letter$"):  # the letter alone would leave the resume out
        fill(page, ctx, resume, [])
    page.set_content('<form><label>Cover Letter*<input type=file required accept=".doc,.docx"></label></form>')
    with pytest.raises(Skip, match="不收 PDF"):
        fill(page, ctx, resume, [])


@pytest.mark.parametrize("setting, note, reason", [
    ("write_when_required", "", None), ("write_when_required", "<p>Please do <b>not</b> use ChatGPT for your cover letter.</p>", "要你自己写"),
    ("skip_job_if_required", "", "申请表必填 cover letter"), (None, "", "申请表必填 cover letter")])
def test_screening_lets_a_required_letter_through_only_when_it_can_be_written(setting, note, reason):
    class Screened(Exception):
        pass

    class Llm:
        def json_chat(self, *a, **kw):
            raise Screened
    profile = {**config.profile(), "defaults": {**config.profile()["defaults"], "cover_letter": setting}}
    row = {"company": "Acme", "title": "Data Intern", "locations": "[]", "terms": "[]", "source": "x", "date_posted": 0, "url": "", "ats": "greenhouse"}
    detail = JobDetail("Submit a cover letter.", "greenhouse", [{"label": "Cover Letter", "required": True, "description": note, "fields": [{"type": "input_file"}]}])
    if reason is None:
        with pytest.raises(Screened):
            screen.screen(row, Llm(), profile, "Summer 2027", 9000, detail)
    else:
        out = screen.screen(row, Llm(), profile, "Summer 2027", 9000, detail)
        assert out.stage == "skip" and reason in out.reason and out.reason.startswith("申请表必填 cover letter")


def test_a_second_box_that_wants_more_than_the_letter_is_never_sent_empty():
    box = lambda label, required=True, kind="file": {"label": label, "kind": kind, "required": required}  # noqa: E731
    letter, both = box("Cover Letter"), box("Cover letter and writing sample (one PDF)")
    assert cover_letter.left_empty([box("Resume"), letter], [letter]) == ""
    assert cover_letter.left_empty([letter, both], [letter]) == both["label"]
    assert cover_letter.left_empty([letter, box("Cover letter and writing sample", required=False), box("Resume and cover letter")], [letter]) == ""


def test_a_box_for_the_resume_and_a_letter_takes_the_resume():
    # Skipped as "a letter is required" with the resume already in the box
    f = lambda label, required=True, i=0: {"id": f"q{i}", "kind": "file", "label": label, "required": required, "value": "", "nth": 0}  # noqa: E731
    value = lambda x: answers._deterministic(x, {}, ROW).value  # noqa: E731
    assert value(f("Resume/CV and Cover Letter — Upload a file (5MB max)")) == "resume"
    assert value(f("Resume & Cover Letter")) == value(f("Resume and/or cover letter")) == "resume"
    assert value(f("Cover Letter")) == value(f("Cover letter (not your resume)")) == ""
    assert value(f("Upload your resume and cover letter as one document")) == ""  # the resume alone won't do
    assert {value(f(x)) for x in ("Resume, Cover Letter, and Transcript", "Resume and cover letter (both required)", "Please upload both your resume and cover letter",
                                  "Resume and cover letter as 1 PDF", "Resume and cover letter consolidated in a PDF", "Resume, cover letter and writing sample",
                                  "Additional documents other than your resume (cover letter, portfolio)", "Cover letter. Do not upload your resume. Cover letter only")} == {""}
    assert value({**f("Resume and Cover Letter"), "note": "Please combine your resume and letter into one PDF"}) == ""
    assert not cover_letter.box(f("Resume/CV and Cover Letter"))

    def put(*fields):
        out = answers.plan(list(fields), SimpleNamespace(json_chat=lambda *a, **k: {"answers": {}}), config.profile(), ROW, Path("r.pdf"), {})
        return [it.field["label"] for it in out.items if it.value == "resume"], out.cover_letter_required
    assert put(f("Resume/CV and Cover Letter")) == (["Resume/CV and Cover Letter"], False)
    assert put(f("Resume/CV"), f("Resume and Cover Letter", False, 1)) == (["Resume/CV"], False)  # extras: left empty
    assert put(f("Resume and Cover Letter", False)) == (["Resume and Cover Letter"], False)
