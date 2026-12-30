"""QC of batch 44: ApplicantStack's rows in other shapes, and the line under "Other". Local pages and a fictional applicant only."""
import pytest

from jobagent.apply import answers, forms
from jobagent.apply.ats_applicantstack import ApplicantStack
from test_reuse import LLM, ROW, browser  # noqa: F401

S = '<font color="red">*</font> '
W = "I waive my right to a jury trial and to take part in any class action against the company."


def _rows(kind, n, *says):
    return '<table class="radiotable"><tbody>' + "".join(
        f'<tr><td width="25"><input type="{kind}" class="input{kind[:5]}" name="{kind}{n}{"" if kind == "radio" else f"_{i}"}" id="{kind}{n}_{i}" value="{i + 1}"></td><td>{x}</td></tr>' for i, x in enumerate(says)) + "</tbody></table>"


def radio(n, *says): return _rows("radio", n, *says)  # noqa: E302, E704
def check(n, *says): return _rows("checkbox", n, *says)  # noqa: E302, E704
def text(n, kind='type="text"'): return f'<input {kind} name="t{n}" id="t{n}" class="as-input">'  # noqa: E302, E704
def q(said, a): return f'<div class="question">{said}<div class="answer">{a}</div></div>'  # noqa: E302, E704
def row(said, a): return f'<table class="qtable"><tbody><tr><td class="qtable_q">{said}</td><td class="qtable_a">{a}</td></tr></tbody></table>'  # noqa: E302, E704


def table(over, heads, n, rows=1):
    return f"<fieldset><legend>{over}</legend>" + '<table class="displaytable"><tbody><tr>' + "".join(f"<th>{h}</th>" for h in heads) + "</tr>" + "".join(
        "<tr>" + "".join(f"<td>{text(f'{n}_{r}_{i}')}</td>" for i in range(len(heads))) + "</tr>" for r in range(rows)) + "</tbody></table></fieldset>"


@pytest.fixture
def read(browser):  # noqa: F811
    page = browser.new_page()
    page.route("**/*", lambda r: r.abort())

    def _(body):
        page.set_content(f"<form>{body}</form>")
        a = ApplicantStack()
        while a.tidy(page):
            pass
        assert not page.evaluate("window.__jaTidyError || ''")
        snap = forms.snapshot(page, a.root)
        return [f for f in snap.fields if a.relevant(f)]
    _.page = page
    yield _
    page.close()


@pytest.mark.parametrize("body, want", [
    (q(S + "Do you <b>NOT</b> need a visa?", radio(1, "Yes", "No")), "Do you NOT need a visa?"),
    (q(S + "<strong>Are you willing to relocate?</strong>", radio(1, "Yes", "No")), "Are you willing to relocate?"),
    (q(S + "Can you work 40 hours<br>from May 18 to August 14?", radio(1, "Yes", "No")), "Can you work 40 hours from May 18 to August 14?"),
    (q(S + "<p>Why this job?</p>", text(1)), "Why this job?"),
    (q('Are you over 18? <font color="red">*</font>', radio(1, "Yes", "No")), "Are you over 18?"),
    (q("Desired pay: <font color=red>*</font>", text(1)), "Desired pay"),
    (q(S + "Please send your transcript", '<input type="file" name="f" id="f">'), "Please send your transcript"),
    (q(S + "Please confirm that you have read the notice", check(1, "I confirm")), "Please confirm that you have read the notice — I confirm"),
    (q(S + "State", '<select name="s"><option value="">Select</option><option>Missouri</option></select>'), "State"),
    (row(S + "Which shifts can you work?:", check(1, "Day", "Night")), "Which shifts can you work?"),
    (f'<div class="question">{S}Days you can work{check(1, "Mon", "Tue")}</div>', "Days you can work")])
def test_the_whole_question_and_its_star(read, body, want):
    """Only the first bare words counted: "Do you" with Yes and No under it. One box alone lost its star and would have gone out empty."""
    fields = read(body)
    assert [(f["label"], bool(f["required"])) for f in fields] == [(want, True)]


def test_two_boxes_under_one_question(read):
    fields = read(q(S + "Dates you are available", text(1) + " to " + text(2)) + q(S + "Shirt size", radio(1, "M", "Other") + text(3)))
    assert [(f["label"], bool(f["required"])) for f in fields] == [
        ("Dates you are available (1)", True), ("Dates you are available (2)", True), ("Shirt size", True), ("Shirt size — details", False)]


@pytest.mark.parametrize("cells", ['<td>Yes</td><td>{0}</td><td>No</td><td>{1}</td>', '<td>{0}</td><td>Yes</td><td>{1}</td><td>No</td>', '</tr><tr><td>{0}</td><td> <b>Yes</b></td></tr><tr><td>{1}</td><td> <span>No</span></td>'])
def test_an_answer_belongs_to_its_own_button(read, cells):
    """"Yes ( ) No ( )": the first button was called "No"."""
    f, = read(q(S + "Can you travel?", '<table class="radiotable"><tr>' + cells.format(*(f'<input type="radio" class="inputradio" name="w" id="w{i}" value="{v}">' for i, v in enumerate(("y", "n")))) + "</tr></table>"))
    assert (f["label"], f["options"]) == ("Can you travel?", ["Yes", "No"])
    assert [read.page.locator(f'[data-ja-id="{i}"]').get_attribute("value") for i in f["option_ids"]] == ["y", "n"]


def test_an_answer_is_read_whole_without_what_explains_it(read):
    f, = read(q("Disability", radio(1, "No, I <b>do not</b> have one", "Yes<div>Conditions such as these</div>")))
    assert f["options"] == ["No, I do not have one", "Yes"]


@pytest.mark.parametrize("over, heads", [("REFERENCES", ["Name", "Company", "Phone Number"]), ("PROFESSIONAL REFERENCES", ["Name", "Employer", "Job Title", "Phone"]), ("OTHER", ["Name", "Phone", "Years Known"])])
def test_referees_are_not_the_applicant(read, over, heads):
    """Without a "Relationship" column they were "Work Experience 1 — Name", and got the applicant's own."""
    assert read(table(over, heads, "r", 2)) == []


def test_referees_that_must_be_given_stop_the_job(read, monkeypatch):
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    fields = read(table("REFERENCES", [S + "Name", S + "Relationship", "Email"], "r", 2))
    assert [(f["label"], bool(f["required"])) for f in fields] == [("Reference 1 — Name", True), ("Reference 1 — Relationship", True)]
    out = answers.plan(fields, LLM(), {"contact": {"address": {}}}, ROW, None)
    assert not out.items and len(out.unknown) == 2


def test_schools_and_jobs_are_counted_through(read):
    fields = read(table("EDUCATION", ["High School Name", "Location"], "a") + table("EDUCATION", ["Institution", "Degree"], "b", 2) + table("EMPLOYMENT", ["Employer", "Job Title"], "c", 2)
                  + table("WORK HISTORY AND REFERENCES", ["Employer", "May we contact for a reference?"], "d"))
    assert [f["label"].split(" — ")[0] for f in fields][::2] == ["Education 1", "Education 2", "Education 3", "Work Experience 1", "Work Experience 2", "Work Experience 3"]


def test_lists_and_dates_in_a_table_have_names(read):
    fields = read(f'<table class="displaytable"><tr><th>{S}School Name</th><th>From</th><th>Level</th></tr><tr><td>{text(1)}</td><td>{text(2, chr(116) + "ype=date")}</td>'
                  '<td><select name="l"><option value="">Select</option><option>Master</option></select></td></tr></table>')
    assert [(f["label"], bool(f["required"])) for f in fields] == [("Education 1 — School Name", True), ("Education 1 — From", False), ("Education 1 — Level", False)]


@pytest.mark.parametrize("body", [
    q(S + f'I have read the <a href="#">agreement</a>. {W}', check(1, "I agree")), q(S + f"Please confirm: <b>{W}</b>", check(1, "I agree")),
    q(S + f"Please read this.<br>{W}", radio(1, "I agree", "I do not agree")), q(S + "Terms", check(1, f"<b>I agree.</b> {W}")), q(S + f"<p>{W}</p>Type your name", text(1)), row(S + W, check(1, "I agree"))])
def test_terms_stay_in_the_question(read, body):
    f, = read(body)
    assert f["required"] and answers.binds(f, True if f["kind"] == "checkbox_single" else (f.get("options") or ["Yes"])[0], "Acme")


E, H = "If Other, please explain:", "How did you hear about this position?"


def _box(i, label, kind="text"):
    return {"id": i, "label": label, "kind": kind, "required": True, "options": [], "value": ""}


def _source(page, given, unknown=()):
    out = answers.Plan()
    out.items, out.unknown = [answers.Item(f, given[f["id"]], "llm") for f in page if f["id"] in given], list(unknown)
    answers._one_source(out, page, {"defaults": {"how_did_you_hear_other": "Online job board"}})
    return [(it.field["id"], it.value) for it in out.items if it.field["kind"] == "text"], out.unknown


@pytest.mark.parametrize("asked, picked, want", [
    (H, ["Job Sites", "Other"], "Online job board"), (H, "Other", "Online job board"), (H, ["Job Sites"], "N/A"), ("How did you learn about us?", "Other", "Online job board"),
    ("How did you learn Python?", "Other", "N/A"), ("Where did you learn to code?", "Other", "N/A"), ("Which job site?", "Other", "N/A")])
def test_only_under_the_source(asked, picked, want):
    assert _source([_box("h", asked, "checkbox"), _box("e", E)], {"h": picked, "e": "N/A"}) == ([("e", want)], [])


def test_the_same_line_under_the_next_question_stays_open():
    """Retensa has it twice. The second one, which nobody could answer, was crossed off for the first."""
    page = [_box("h", H, "select"), _box("e", E), _box("s", "Which job site?", "radio"), _box("e2", E)]
    assert _source(page, {"h": "Other", "e": "N/A", "s": "Other"}, [E]) == ([("e", "Online job board")], [E])
