"""A list of majors without the applicant's own. "Chemistry and Applied Mathematics" was picked for "Mathematics and Applied Mathematics", noted as
the latter, and let through by the check before Submit. ACCIONA's list has no mathematics at all, and the job stopped.
Fictional applicant, pages built here."""
import json

from types import SimpleNamespace

import pytest
from test_apply_logic import PROMPT_PAGE, analytics_profile  # noqa: F401
from test_reuse import browser  # noqa: F401

from jobagent import config
from jobagent.apply import answers, audit, forms, resume_fill

MATH = "Mathematics and Applied Mathematics"
ROW = {"company": "Acme", "title": "Data Intern", "resume": "SDE"}
box = lambda value, label="Field of Study", nth=1, kind="combobox": {"id": "q", "label": label, "kind": kind, "nth": nth, "value": value, "options": []}  # noqa: E731
FIRST = ["Accounting", "Administrative", "Advertising", "Finance/Business/Economics"]
DROPDOWN = """<label for="q">Field of Study*</label><input id="q" data-ja-id="q" role="combobox" aria-expanded="false" aria-controls="l"><ul id="l" role="listbox" hidden></ul>
<script>const ALL = %s, q = document.getElementById('q'), l = document.getElementById('l');
const show = () => { l.innerHTML = ''; for (const t of ALL.filter((t) => t.toLowerCase().includes(q.value.toLowerCase()))) { const o = document.createElement('li');
  o.setAttribute('role', 'option'); o.innerText = t; o.onmousedown = o.onclick = () => { q.value = t; l.hidden = true; q.setAttribute('aria-expanded', 'false'); }; l.append(o); }
  l.hidden = false; q.setAttribute('aria-expanded', 'true'); };
q.onclick = q.onfocus = q.oninput = show; q.onkeydown = (e) => { if (e.key === 'Escape') l.hidden = true; };</script>"""


@pytest.fixture(autouse=True)
def _mathematics(analytics_profile, monkeypatch):  # noqa: F811
    analytics_profile["education"][1]["degree"] = f"B.S. in {MATH}"
    wait = forms._until_answered   # nothing here is slow to answer
    monkeypatch.setattr(forms, "_until_answered", lambda page, most, *a, **k: wait(page, min(most, 500), *a, **{**k, "floor": 250, "early": 150}))
    return analytics_profile


def _choose(browser, offered, value=MATH, required=True, prompt=True, label="Education 2 — Field of Study", search=True):  # noqa: F811
    page = browser.new_page()
    page.set_content((PROMPT_PAGE % (json.dumps(offered), json.dumps(search))).replace("show(TOP, false)", "show(LEAVES, true)") if prompt else DROPDOWN % json.dumps(offered))
    f = {"id": "q", "kind": "combobox", "prompt": prompt, "editable": True, "label": label, "required": required}
    err = forms.fill_field(page, f, value, lambda v: None)
    shown = forms._pill_texts(page, f) if prompt else [x for x in [page.locator("#q").input_value()] if x in offered]
    page.close()
    assert err or (f.get("picked") or value) == shown[-1], "what is noted is what the page shows"
    return None if err else (shown or [None])[-1]


CASES = [
    (["Chemistry and Applied Mathematics", MATH], MATH), (["Chemistry and Applied Mathematics", "Applied Mathematics", "Mathematics"], "Mathematics"),
    (["Chemistry and Applied Mathematics", "Applied Mathematics and Physics", "Applied Mathematics"], "Applied Mathematics"),
    (["Chemistry and Applied Mathematics"], None), (["Mathematics and Statistics", "Mathematics/Computer Science", "Other"], "Other"),
    (["Math/Science", "Other"], "Math/Science"), (["Mathematical Sciences", "Math Education"], "Mathematical Sciences"),
    (["Math Education", "Not Listed"], "Not Listed"), (["Other Engineering", "Other Languages"], None),
    # Jefferson Health puts its own code in front
    (["MATHEDUC - Mathematics Education", "APPLMATH - Applied Management", "APPLDMATH - Applied Mathematics"], "APPLDMATH - Applied Mathematics"),
    (["APPLDMATH - Applied Mathematics", "MATHEMATIC - Mathematics"], "MATHEMATIC - Mathematics"),
    (["MATHEDUC - Mathematics Education", "CHEMMATH - Chemistry and Applied Mathematics"], None),
]


@pytest.mark.parametrize("more, want", CASES)
def test_a_major_never_comes_with_a_subject_he_did_not_study(browser, more, want):  # noqa: F811
    assert _choose(browser, FIRST + more) == want


@pytest.mark.parametrize("more, want", [CASES[1], CASES[3], CASES[4], CASES[5]])
def test_the_same_in_a_plain_dropdown(browser, more, want):  # noqa: F811
    assert _choose(browser, FIRST + more, prompt=False) == want


@pytest.mark.parametrize("prompt", [True, False])
def test_the_record_has_the_words_of_the_page_for_any_other_question_too(browser, prompt):  # noqa: F811
    assert _choose(browser, ["Yes, every day", "No"], value="Yes", label="Can you come to the office?", prompt=prompt) == "Yes, every day"


@pytest.mark.parametrize("more, want", CASES)
def test_the_same_in_a_list_that_is_read_beforehand(more, want):
    f = {"id": "d", "kind": "select", "label": "Education 2 — Discipline", "nth": 1, "value": "", "options": FIRST + more, "required": True}
    known, got = forms.major_pick(f, MATH, f["options"])
    assert got == want and (known or want is None)
    if want not in ("Other", "Not Listed"):  # those come only after the resume's own reading has found nothing
        assert resume_fill._edu_value(f, "discipline", {"field": MATH, "level": "bachelor"}) == want


def test_a_wrong_one_kept_in_a_draft_is_replaced(browser):  # noqa: F811
    page = browser.new_page()
    page.set_content((PROMPT_PAGE % (json.dumps([*FIRST, "Chemistry and Applied Mathematics", "Mathematics"]), "true")).replace("show(TOP, false)", "show(LEAVES, true)").replace(
        '<span id="pills"></span>', '<span id="pills"><div data-automation-id="selectedItem">Chemistry and Applied Mathematics<b data-automation-id="DELETE_charm" onclick="this.parentElement.remove()">x</b></div></span>'))
    f = {"id": "q", "kind": "combobox", "prompt": True, "label": "Field of Study", "required": True}
    assert forms.fill_field(page, f, MATH, lambda v: None) is None and forms._pill_texts(page, f) == ["Mathematics"] == [f["picked"]]
    page.close()


@pytest.mark.parametrize("there, kept", [("Mathematics and Statistics", False), ("Chemistry and Applied Mathematics", False), ("Applied Mathematics", True), ("Mathematics", True)])
def test_what_a_draft_holds_is_kept_only_without_a_second_subject(_mathematics, monkeypatch, there, kept):
    data = {"experience": [], "education": [{"school": "University of Toronto", "field": "Mathematics", "degree": "B.S. in Mathematics", "level": "bachelor"}]}
    monkeypatch.setattr(answers, "structured_resume", lambda kind: data)
    monkeypatch.setattr(config, "settings", lambda real=config.settings(): {**real, "applying": {**(real.get("applying") or {}), "structured_resume": True}})
    fields = [{"id": "s", "kind": "text", "label": "Education 1 — School or University", "nth": 0, "value": "University of Toronto"},
              {**box(there, "Education 1 — Field of Study", 0), "prompt": True, "required": True}]
    plan = answers.plan(fields, SimpleNamespace(json_chat=lambda *a, **k: {"answers": {}}), _mathematics, ROW, None, {}, None, None)
    assert [("q" in {it.field["id"] for it in x}) for x in (plan.kept, plan.items)] == [kept, not kept]


@pytest.mark.parametrize("want, option, other", [
    (MATH, "Pure and Applied Mathematics", False), (MATH, "27.01 Mathematics, General", False), (MATH, "Bachelor's in Mathematics (BS)", False), (MATH, "Science, Mathematics", False),
    (MATH, "Applied Mathematics and Physics", True), (MATH, "Applied Mathematics and Statistics", True), (MATH, "Mathematics Education", True),
    ("Computer Science", "Computer and Information Science", False), ("Computer Science", "Computer Science and Mathematics", True),
    ("Artificial Intelligence", "Artificial Intelligence and Robotics", False),
])
def test_what_counts_as_a_subject_of_its_own(want, option, other):
    assert forms.other_subject(want, option) is other


def test_a_list_that_ignores_typing(browser):  # noqa: F811
    assert _choose(browser, [*FIRST, "Other"], search=False) == "Other"


def test_other_is_only_for_a_required_box_and_only_for_majors(browser):  # noqa: F811
    assert _choose(browser, [*FIRST, "Other"], required=False) is None
    assert _choose(browser, [*FIRST, "Other"], label="Which office do you prefer?") is None


def test_replacements_of_the_profile_come_first_and_nothing_else_does(browser):  # noqa: F811
    """The master's degree has its own list in the profile: Business, then Finance. "Other" is not among them."""
    assert _choose(browser, [*FIRST, "Other"], value="Business Analytics") == "Finance/Business/Economics"
    assert _choose(browser, ["Accounting", "Other"], value="Business Analytics") is None




@pytest.mark.parametrize("value, wrong", [
    ("Chemistry and Applied Mathematics", True), ("Applied Mathematics and Physics", True), ("Mathematics and Statistics × Clear", True), ("Science, Math & Engineering", True),
    ("Mathematics", False), ("Applied Mathematics", False), (MATH, False), ("Science, Mathematics", False), ("Other", False), ("", False),
    ("Business", False), ("Business Administration", False), ("Finance/Business/Economics", False), ("Business Analytics", False),
    ("Computer Science", False),   # no word of his in it: whether it is the closest the list has is the judge's to say
])
def test_the_check_before_submit_sees_a_second_subject(_mathematics, value, wrong):
    here = audit.major_problems([box(value)], _mathematics)
    before = audit.major_problems([], _mathematics, [box("Mathematics"), box(value)], "Education ...")  # the last look at the box counts
    assert [bool(here), bool(before)] == [wrong, wrong]
    if wrong:
        assert (here[0].fix, here[0].item, before[0].item, before[0].nth, here[0].source) == (MATH, 0, None, 1, "major")
        assert not audit.major_problems([box(value, "Which subject would you like to teach?"), box(value, "Closest Major City"), box(value, kind="text")], _mathematics)


def test_on_a_review_page_what_was_put_right_is_no_problem_any_more(_mathematics):
    seen, done = [box("Chemistry and Applied Mathematics")], {("field of study", 1): MATH}
    look = lambda text, corrected: bool(audit.major_problems([], _mathematics, seen, text, corrected))  # noqa: E731
    assert look("Field of Study Chemistry and Applied Mathematics", {}) and look("no majors are shown here", {})
    assert look("Field of Study Chemistry and Applied Mathematics", done) and not look("Field of Study Mathematics", done)


def test_the_judge_is_heard_when_it_sees_the_second_subject():
    def judge(shown):
        llm = SimpleNamespace(json_chat=lambda *a, **k: {"ok": False, "problems": [{"item": None, "field": "Field of Study", "shown": shown, "expected": MATH, "fix": MATH}]})
        return [p.fix for p in audit.judge(llm, forms.config.profile(), ROW, [], "Review", [], [box(shown)])]
    assert judge("Chemistry and Applied Mathematics") == [MATH] and judge("Pure Mathematics and Applied Mathematics") == []


@pytest.mark.parametrize("option, bare", [
    ("APPLDMATH - Applied Mathematics", "Applied Mathematics"), ("ACCT - Accounting", "Accounting"), ("STAT - Mathematics and Statistics", "Mathematics and Statistics"),
    ("MBA - Finance", None), ("STEM - Mathematics", None), ("MATHED - Mathematics", None), ("APPLMATH - Applied Management", None), ("MS - Mathematics", None),
    ("ECON - ECONOMICS", None), ("Math - Applied", None), ("", None)])
def test_only_a_code_that_shortens_the_name_is_left_out(option, bare):
    assert forms._without_code(option) == (option if bare is None else bare)
