"""A form that passed every check keeps its answers for the next run of the same job, and a saved draft's old answers
are compared with today's rules instead of being taken as right. Fictional applicant, pages built here."""
import copy
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta

import pytest
from playwright.sync_api import Page, sync_playwright

from jobagent import config
from jobagent.apply import answers, forms, reuse, runner
from jobagent.apply.adapters import Adapter

WHY, FUTURE = "Why do you want to work at Acme Robotics?", "Regarding future positions at Acme, please select one of the following options"
STAY, LEAVE = "Yes, I would like to receive communications about future openings", "No, please do not contact me about future openings"
SHIFT = "Which shift do you prefer?"
ROW = {"id": "job1", "company": "Acme Robotics", "title": "Data Intern", "url": "https://jobs.example/1", "ats": "greenhouse",
       "resume": "SDE", "screen_json": "{}"}

# a Workday-style dropdown: a button showing the pick, and a list that is only there while it is open
FORM = """<form>
 <label for="n">First Name*</label><input id="n" required>
 <label for="w">%(why)s*</label><textarea id="w" required>%(essay)s</textarea>
 <fieldset><legend>%(shift)s*</legend>
  <label><input type="radio" name="s" value="d" required>Day</label><label><input type="radio" name="s" value="e">Evening</label></fieldset>
 <div data-automation-id="formField-x"><label for="f">%(future)s*</label>
  <button type="button" id="f" aria-haspopup="listbox" aria-required="true">%(picked)s</button></div>
 <button type="submit">Submit application</button></form>
<script>
 const b = document.getElementById('f'); const close = () => document.querySelectorAll('ul').forEach((u) => u.remove());
 b.onclick = () => { close(); const ul = document.createElement('ul'); ul.setAttribute('role', 'listbox');
   for (const t of %(options)s) { const li = document.createElement('li'); li.setAttribute('role', 'option'); li.innerText = t;
     li.onclick = () => { b.innerText = t; close(); }; ul.append(li); }
   document.body.append(ul); };
 document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
</script>"""


class Site(Adapter):
    name, root = "greenhouse", "form"
    SUBMIT = re.compile(r"(?i)^submit application$")

    def __init__(self, **shown):
        self.html = FORM % ({"why": WHY, "future": FUTURE, "shift": SHIFT, "essay": "", "picked": "Select One",
                             "options": json.dumps([STAY, LEAVE])} | shown)

    def open(self, page, row, ctx, snapshot):
        page.set_content(self.html)


class LLM:
    """Writes a different essay every time it is asked, like the real one. `asked`: the fields of every planner call."""

    def __init__(self, **values):
        self.asked, self.judged = [], 0
        self.values = {SHIFT: "Day", FUTURE: STAY} | values

    def json_chat(self, system, user, max_tokens):
        if "last check before a job application" in system:
            self.judged += 1
            return {"ok": True, "problems": []}
        fields = json.loads(user.split("Form fields:\n", 1)[1])
        self.asked.append(fields)
        return {"answers": {f["id"]: {"value": f"Essay number {len(self.asked)}." if f["kind"] == "textarea"
                                      else self.values.get(f["label"], ""), "basis": "fact"} for f in fields}}

    @property
    def labels(self):
        return [f["label"] for call in self.asked for f in call]


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture(autouse=True)
def _own_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", {})
    wait = Page.wait_for_timeout
    monkeypatch.setattr(Page, "wait_for_timeout", lambda self, ms: wait(self, min(ms, 50)))   # nothing here is slow to load


@pytest.fixture
def fill(browser, tmp_path, monkeypatch):
    """fill(site, llm, mode=…, says=…) runs the real apply_job on `site` and returns (outcome, {label: value shown to the reviewer})."""
    monkeypatch.setattr(runner, "_submit", lambda page, adapter, sub, ctx, qa, *a: runner.Outcome("submitted", "ok", qa))

    def run(site, llm, mode="dry_run", says=(), row=ROW, profile=None):
        sheets = []
        monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": site)
        ctx = runner.ApplyContext(llm=llm, profile=profile or config.profile(), mode=mode, mailbox=None, credentials=None,
                                  shots_dir=tmp_path, db_path=tmp_path / "jobs.db", reviewer=lambda r, s: sheets.append(s) or list(says))
        out = runner.apply_job(browser, row, ctx)
        return out, {f["label"]: f["value"] for f in sheets[-1]["fields"]} if sheets else {}
    return run


def _basis(out, label):
    return [q["basis"] for q in out.answers if q["label"] == label]


def test_the_real_run_sends_the_words_the_trial_was_checked_with(fill):
    # The real run wrote a new essay, with a claim that wasn't in the one checked in the trial
    trial, checked = fill(Site(), LLM())
    assert trial.status == "dry_run" and checked[WHY] == "Essay number 1."
    again = LLM(**{SHIFT: "Evening"})
    again.asked = [[]] * 5  # it would write "Essay number 6."
    real, sent = fill(Site(), again, mode="submit")
    assert real.status == "submitted" and sent == checked
    assert again.labels == []                                                       # nothing was asked again...
    assert again.judged == 1 and real.answers[-1]["label"] == runner.REVIEW_LABEL   # ...but both checks still ran
    assert [_basis(real, q) for q in (WHY, SHIFT, FUTURE)] == [[reuse.BASIS]] * 3 and _basis(real, "First Name") == ["fact"]


def test_only_a_form_that_passed_is_reused(fill):
    fill(Site(), LLM(), says=["问答写错了"])
    llm = LLM()
    fill(Site(), llm)
    assert set(llm.labels) == {WHY, SHIFT, FUTURE}


def test_an_unreadable_record_only_means_new_answers(fill, tmp_path):
    fill(Site(), LLM())
    with closing(sqlite3.connect(tmp_path / "jobs.db")) as conn, conn:
        conn.execute("UPDATE checked_answers SET data = ?", (json.dumps({"answers": {}}),))   # written by another version
    llm = LLM()
    out, _ = fill(Site(), llm)
    assert out.status == "dry_run" and WHY in llm.labels
    with closing(sqlite3.connect(tmp_path / "jobs.db")) as conn, conn:
        conn.execute("UPDATE checked_answers SET data = '{'")
    assert fill(Site(), LLM(), mode="submit")[0].status == "submitted"


class Named(str):
    fields = None


@pytest.mark.parametrize("named, asked", [([WHY], {WHY}), ([], set()), (None, {WHY, SHIFT, FUTURE})])
def test_an_answer_a_later_check_named_is_written_again(fill, named, asked):
    fill(Site(), LLM())
    problem = Named("岗位兴趣回答里有经历中没有的内容")
    problem.fields = named
    blocked, _ = fill(Site(), LLM(), mode="submit", says=[problem])
    assert blocked.status == "blocked"
    llm = LLM()
    fill(Site(), llm)
    assert set(llm.labels) == asked


def test_a_draft_left_by_an_earlier_run_is_not_taken_as_right(fill):
    # The draft showed "No, please do not contact me …", the LLM was told so without the list's
    # other options, repeated it, and nothing was filled in or written in the review
    llm = LLM()
    out, shown = fill(Site(picked=LEAVE), llm)
    f = next(f for f in llm.asked[0] if f["label"] == FUTURE)
    assert f["options"] == [STAY, LEAVE] and "current_value" not in f and f["draft_value"] == LEAVE
    assert shown[FUTURE] == STAY and out.status == "dry_run"
    out, shown = fill(Site(picked=LEAVE, essay="Essay number 1."), again := LLM())   # and a draft from before the last check
    assert shown[FUTURE] == STAY and again.labels == []
    assert _basis(out, FUTURE) == [reuse.BASIS] and _basis(out, WHY) == [f"{reuse.BASIS}（页面上已填好）"]


@pytest.mark.parametrize("picked, asked", [(STAY, False), (LEAVE, True)])
def test_a_plain_rule_is_compared_with_the_draft_before_asking_the_llm(fill, monkeypatch, picked, asked):
    monkeypatch.setattr(answers, "extra_answers", lambda: (("future positions", "Yes"),))
    llm = LLM()
    out, shown = fill(Site(picked=picked), llm)
    assert shown[FUTURE] == STAY and (FUTURE in llm.labels) == asked
    if asked:
        assert "draft_value" not in next(f for f in llm.asked[0] if f["label"] == FUTURE)  # it contradicts the rule
    else:
        assert _basis(out, FUTURE) == ["answers.yaml（页面上已填好）"]


def test_a_wrong_work_authorization_answer_in_a_draft_stops_or_is_replaced():
    f = {"id": "q", "kind": "radio", "label": "Will you now or in the future require sponsorship?", "required": True, "options": ["Yes", "No"],
         "value": ["Yes"], "nth": 0}
    profile = config.profile()
    llm = LLM(**{f["label"]: "No"})
    got = answers.plan([dict(f)], llm, profile, ROW, config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    assert [it.value for it in got.items] == ["No"] and not got.conflicts and "draft_value" not in llm.asked[0][0]
    text = {**f, "kind": "combobox", "value": "Yes", "options": []}
    got = answers.plan([text], LLM(**{f["label"]: "Yes"}), profile, ROW, config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    assert got.conflicts   # the LLM agreed with the draft: the facts still decide


def test_ticks_a_draft_kept_are_taken_out(browser):
    page = browser.new_page()
    page.set_content("<form><fieldset><legend>Tools</legend>" + "".join(
        f"<label><input type=checkbox name=t {'checked' if t != 'SQL' else ''}>{t}</label>" for t in ("SQL", "Excel", "R")) + "</fieldset></form>")
    f = forms.snapshot(page, "form").fields[0]
    assert f["value"] == ["Excel", "R"] and forms.fill_field(page, f, ["SQL", "R"], None) is None
    assert forms.snapshot(page, "form").fields[0]["value"] == ["SQL", "R"]
    page.close()


# ---------------------------------------------------------------- when a question has to be answered again

def _checked(monkeypatch, fields, day=None, profile=None, entries=()):
    """The answers a form showing `fields` was checked with."""
    profile = profile or config.profile()
    items = {reuse._key(f): {"value": f["value"], "required": bool(f.get("required")), "options": reuse._options(f),
                             "count": len(f.get("options") or []), "rules": reuse._rules(f, profile), "entries": list(entries),
                             "where": "p", "note": forms.norm(f.get("note"))} for f in fields}
    return reuse.Checked(json.loads(json.dumps(items)), str(day or answers.today()), profile)


def _q(label, value, kind="select", options=("Yes", "No", "Maybe"), **more):
    return {"id": label, "kind": kind, "label": label, "value": value, "options": list(options) if kind == "select" else [], "nth": 0,
            "required": True, **more}


def _again(checked, *fields, entries=()):
    empty = [{**f, "value": ""} for f in fields]
    return {i: a["value"] for i, a in checked.pick(empty, empty, list(entries)).items()}


def test_changed_wording_or_options_are_a_new_question(monkeypatch):
    q = _q("Do you have a car?", "Yes")
    c = _checked(monkeypatch, [q])
    assert _again(c, q) == {q["id"]: "Yes"}
    assert _again(c, {**q, "options": ["Maybe", "No", "Yes"]}) == {q["id"]: "Yes"}          # only the order
    assert _again(c, {**q, "options": []}) == {q["id"]: "Yes"}                              # not read: it shows a pick
    assert _again(c, {**q, "options": ["Yes", "No"]}) == {}
    assert _again(c, {**q, "label": "Do you have a car or a bike?"}) == {}
    assert _again(c, {**q, "nth": 1}) == {}
    assert _again(c, {**q, "note": "Company cars don't count."}) == {}                      # what the site says under it


def test_a_changed_rule_or_fact_reopens_only_its_own_questions(monkeypatch):
    car, visa, essay = _q("Do you have a car?", "Yes"), _q("What is your visa status?", "Maybe"), _q("Why us?", "Because.", "textarea")
    rules = [("have a car", "Yes")]
    monkeypatch.setattr(answers, "extra_answers", lambda: tuple(rules))
    p = copy.deepcopy(config.profile())
    c = _checked(monkeypatch, [car, visa, essay], profile=p)
    rules.append(("something else", "No"))
    assert set(_again(c, car, visa, essay)) == {car["id"], visa["id"], essay["id"]}
    rules[0] = ("have a car", "No")
    assert set(_again(c, car, visa, essay)) == {visa["id"], essay["id"]}
    p["work_authorization"]["visa_status"] = "something new"
    assert set(_again(c, car, visa, essay)) == {essay["id"]}


def test_another_resume_reopens_everything(fill):
    fill(Site(), LLM())
    other = LLM()
    out, _ = fill(Site(), other, row={**ROW, "resume": "AIE"})
    assert WHY in other.labels and reuse.BASIS not in str(out.answers)   # the multiple-choice ones may come from the shared cache


def test_todays_date_is_never_yesterdays(monkeypatch):
    day = answers.today() - timedelta(days=1)
    signed = _q("Signature", f"Alex Rivera, {day:%m/%d/%Y}", "text")
    when, start = _q("Today's date", "see above", "text"), _q("When can you start?", "05/03/2027", "text")
    c = _checked(monkeypatch, [signed, when, start], day=day)
    assert _again(c, signed, when, start) == {"Signature": f"Alex Rivera, {answers.today():%m/%d/%Y}", "When can you start?": "05/03/2027"}
    assert reuse._redate("signed 7/4/2026", date(2026, 7, 4), date(2026, 12, 5)) == "signed 12/5/2026"
    assert reuse._redate("room 17/4/2026", date(2026, 7, 4), date(2026, 12, 5)) is None


def test_a_follow_up_goes_with_the_question_before_it(monkeypatch):
    first, then = _q("Do you need a parking space?", "Yes"), _q("If yes, which days?", "Mondays", "text")
    c = _checked(monkeypatch, [first, then])
    assert _again(c, first, then) == {first["id"]: "Yes", then["id"]: "Mondays"}
    assert _again(c, {**first, "options": ["Yes", "No"]}, then) == {}
    assert _again(c, then) == {then["id"]: "Mondays"}
    c.answered(first, "No")                     # answered differently: the follow-up shows up in a later pass
    assert _again(c, then) == {}


def test_dates_of_an_entry_stay_with_its_company(monkeypatch):
    since = _q("Work Experience 1 — From", "07/2026", "text")
    c = _checked(monkeypatch, [since], entries=["Acme Cloud", "Initech"])
    assert _again(c, since, entries=["Acme Cloud", "Initech"]) == {since["id"]: "07/2026"}
    assert _again(c, since, entries=["Initech", "Acme Cloud"]) == {}   # the site listed them the other way round
    assert _again(c, since, entries=["Acme Cloud"]) == {}


def test_dates_are_answered_again_when_another_number_of_boxes_says_the_same(monkeypatch):
    """"End date" of a job is shown once its "current" box is unticked. Before that, the first one is the school's."""
    job, school = _q("End date", "2026-07", "text"), _q("End date", "2027-12", "text", id="b", nth=1)
    c = _checked(monkeypatch, [job, school], entries=["Acme Cloud"])
    for a in c.items.values():
        a["alike"] = 2
    assert _again(c, job, school, entries=["Acme Cloud"]) == {job["id"]: "2026-07", "b": "2027-12"}
    assert _again(c, {**school, "nth": 0}, entries=["Acme Cloud"]) == {}


def test_a_blank_answer_stays_blank_unless_it_became_required(monkeypatch):
    q = _q("Anything else?", "", "textarea", required=False)
    c = _checked(monkeypatch, [q])
    assert _again(c, q) == {q["id"]: ""} and _again(c, {**q, "required": True}) == {}
    assert c.pick([{**q, "value": "typed by the site"}], [{**q, "value": "typed by the site"}], []) == {}


def test_what_the_site_filled_in_by_itself_is_not_kept_as_our_answer(fill, tmp_path):
    # The site's resume parser wrote the employer's name under Department; once we clear that box, a kept copy would put it back
    class Parsed(Site):
        def open(self, page, row, ctx, snapshot):
            page.set_content(self.html.replace('<button type="submit">', '<label for="d">Department</label><input id="d" value="ROBO"><button type="submit">'))
    fill(Parsed(), LLM())
    with closing(sqlite3.connect(tmp_path / "jobs.db")) as conn:
        kept = conn.execute("SELECT data FROM checked_answers").fetchone()[0]
    assert "ROBO" not in kept and "Essay number 1." in kept
