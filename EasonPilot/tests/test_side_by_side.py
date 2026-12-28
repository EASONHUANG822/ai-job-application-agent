"""What waits for Claude goes on beside what waits for the site, and the two last checks go on beside each other.
Local page, fictional answers, no network."""
import json
import threading
from pathlib import Path

import pytest
from playwright.sync_api import Page

from jobagent import config
from jobagent.apply import answers, forms, runner
from test_reuse import ROW, LLM, Site, _own_cache, browser, fill  # noqa: F401 - fixtures

RESUME = "Resume_Alex_Rivera_SDE.docx"
SHIFT = "Which shift do you prefer?"
HTML = """<form><label for=n>First Name*</label><input id=n required><label for=c>City*</label><input id=c required>
<label for=r>Resume/CV*</label><input id=r type=file required onchange="window.sent = (window.sent || 0) + 1">
<label for=s>%s*</label><select id=s required><option value="">Select One<option>Day<option>Evening</select>
<button type=submit>Submit Application</button></form>""" % SHIFT


class Upload(Site):
    def __init__(self):
        self.html = HTML


class Watched(LLM):
    """Says when it is asked for answers and when for the verdict; `verdicts` come first, then "ok"."""

    def __init__(self, *verdicts, **values):
        super().__init__(**{SHIFT: "Day", "City": "Springfield"} | values)
        self.verdicts, self.asking, self.judging, self.go_on = list(verdicts), threading.Event(), threading.Event(), threading.Event()

    def json_chat(self, system, user, max_tokens):
        if "last check before a job application" in system:
            self.judging.set()
            assert self.go_on.wait(10), "the reviewer was not started beside it"
            self.judged += 1
            return self.verdicts.pop(0) if self.verdicts else {"ok": True, "problems": []}
        self.asking.set()
        return super().json_chat(system, user, max_tokens)


@pytest.fixture
def run(browser, tmp_path, monkeypatch):  # noqa: F811
    def go(llm, review=lambda sheet: []):
        sheets = []

        def reviewer(row, sheet):
            sheets.append(sheet)
            llm.go_on.set()
            return review(sheet)
        monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": Upload())
        monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / f"materials/{RESUME}")
        ctx = runner.ApplyContext(llm=llm, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path,
                                  db_path=tmp_path / "jobs.db", reviewer=reviewer)
        return runner.apply_job(browser, ROW, ctx), sheets
    return go


def test_the_reviewer_reads_the_form_while_the_judge_does_and_only_once(run):
    llm = Watched()
    out, sheets = run(llm)
    assert out.status == "dry_run", out.reason
    assert len(sheets) == 1 and llm.judged == 1 and out.answers[-1]["label"] == runner.REVIEW_LABEL


def test_a_form_the_judge_changed_is_reviewed_again(run):
    llm = Watched({"ok": False, "problems": [{"item": 1, "field": "City", "shown": "Springfield", "expected": "Ann Arbor", "fix": "Ann Arbor"}]})
    out, sheets = run(llm)
    shown = [{f["label"]: f["value"] for f in s["fields"]}["City"] for s in sheets]
    assert out.status == "dry_run" and shown == ["Springfield", "Ann Arbor"], (out.reason, shown)


def test_what_the_reviewer_finds_still_stops_it(run):
    out, sheets = run(Watched(), review=lambda sheet: ["公司名写错了"])
    assert out.status == "blocked" and "公司名写错了" in out.reason and len(sheets) == 1


def test_the_resume_goes_up_while_claude_thinks_and_only_once(run, monkeypatch):
    llm, seen = Watched(), {}
    read, plan = Upload.resume_read, answers.plan

    def resume_read(self, page: Page, first=0):
        if first:
            seen["asked while uploading"] = llm.asking.wait(10)
        return read(self, page, first)

    def slow(*a, **k):
        seen.setdefault("thread", threading.current_thread() is threading.main_thread())
        return plan(*a, **k)
    monkeypatch.setattr(Upload, "resume_read", resume_read)
    monkeypatch.setattr(answers, "plan", slow)
    closed = Page.close
    monkeypatch.setattr(Page, "close", lambda self, **k: seen.update(sent=self.evaluate("window.sent")) or closed(self, **k))
    out, sheets = run(llm)
    assert out.status == "dry_run", out.reason
    assert seen["asked while uploading"] and seen["thread"] is False and seen.get("sent") == 1
    assert [q["value"] for q in out.answers if q["kind"] == "file"] == ["resume"]
    assert [f["file"] for f in sheets[-1]["files"]] == [RESUME]


def test_a_resume_the_site_refused_is_sent_again_though_its_name_is_on_the_page(run, monkeypatch):
    """"resume.pdf could not be processed" shows the name too: it was noted as uploaded."""
    real, files = forms.fill_field, []

    def fill(page, f, value, resolve):
        err = real(page, f, value, resolve)
        if f["kind"] == "file":
            files.append(f["label"])
            page.evaluate("(n) => document.body.append(n + ' could not be processed')", Path(RESUME).name)
            return "网站没收下文件" if len(files) == 1 else err
        return err
    monkeypatch.setattr(forms, "fill_field", fill)
    out, _ = run(Watched())
    assert len(files) == 2 and out.status == "dry_run", (files, out.reason)


def test_a_question_comes_with_the_saved_answers_that_are_about_it(monkeypatch):
    monkeypatch.setattr(answers, "extra_answers", lambda: ((r"non-?compete", "No"), (r"relocat", "Yes")))
    ask = {"id": "a", "kind": "radio", "required": True, "options": ["Yes", "No"], "value": ""}
    assert answers._describe({**ask, "label": "Are you bound by a non-compete?"})["known_answers"] == ["No"]
    assert "known_answers" not in answers._describe({**ask, "label": "Do you like tea?"})


@pytest.mark.parametrize("label, shared", [
    ("In an effort to streamline the process, please only apply to one internship. You will be evaluated for all internship\nopportunities during the screening.", False),
    ("Which discipline are you most interested in?", False), ("Which of these three tracks (A, B, C) are you strongest in?", False),
    ("What areas of the business are you most interested in? Check all that apply.", False), ("Select the Team(s) that best align with your interests and experience:", False),
    ("Which office are you applying for?", False), ("Which semester are you applying for?", False), ("What is your office location preference?", False),
    ("Are you able to perform the essential functions of the job for which you are applying?", True),
    ("Are you authorized to work in the United States?", True), ("Gender", True), ("Do you have experience with Python?", True), ("Which U.S. state do you live in?", True)])
def test_which_job_or_team_is_answered_for_each_job_again(label, shared):
    """"Development", picked for one internship, was given again at the one for site reliability."""
    assert answers._shareable({"id": "a", "kind": "radio", "required": True, "options": ["One", "Two"], "value": "", "label": label}) is shared


def test_an_answer_for_one_employer_goes_with_that_employers_question_only(monkeypatch, tmp_path):
    (tmp_path / "answers.yaml").write_text("""
- match: "authorized to work in the country"
  company: DV Trading
  answer: "DV Trading only: the current employer only"
- match: "authorized to work"
  answer: "Yes"
""", encoding="utf-8")
    monkeypatch.setattr(answers.config, "CONFIG_DIR", tmp_path)
    answers.extra_answers.cache_clear()
    try:
        ask = {"id": "a", "kind": "radio", "required": True, "options": [], "value": "", "label": "Are you authorized to work in the country?"}
        assert len(answers._describe(ask, "DV Trading LLC")["known_answers"]) == 2
        pick = {**ask, "options": ["Yes", "No"]}
        assert not answers._shareable(pick) and answers._shareable({**pick, "label": "Are you authorized to work?"})  # nor by way of the shared cache
        assert answers._describe(ask, "Acme")["known_answers"] == ["Yes"] and answers.rules_for(ask["label"]) == ["DV Trading only: the current employer only", "Yes"]
    finally:
        answers.extra_answers.cache_clear()


def test_forms_are_filled_in_with_less_thinking_and_checked_with_the_usual():
    from pathlib import Path
    used, judge = [], LLM(**{"Which shift do you prefer?": "Day"})
    quick = type("Quick", (), {"json_chat": lambda self, *a, **k: used.append("quick") or judge.json_chat(*a, **k)})()
    judge.quick = quick
    field = {"id": "s", "kind": "radio", "label": "Which shift do you prefer?", "required": True, "options": ["Day", "Evening"], "value": ""}
    out = answers.plan([field], judge, config.profile(), ROW, Path(config.ROOT / f"materials/{RESUME}"))
    assert used == ["quick"] and [i.value for i in out.items] == ["Day"]
    essay = {"id": "e", "kind": "textarea", "label": "Why do you want to work here?", "required": True, "options": [], "value": ""}
    answers.plan([essay], judge, config.profile(), ROW, Path(config.ROOT / f"materials/{RESUME}"))
    assert used == ["quick"] and judge.labels[-1] == essay["label"], "an essay gets the usual thinking"
