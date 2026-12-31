"""质检第 48 批 22:42 加的三条：专业、点“下一页”后卡死、Cornerstone 的学校列名。虚构的申请人，网页都是自己写的，不联网。放在引擎的 tests/ 里跑。"""
import json
import pytest
from playwright.sync_api import Error as PlaywrightError
from test_apply_logic import PROMPT_PAGE, analytics_profile  # noqa: F401
from test_cornerstone import CTX, DATA, PAGE, count, read
from test_frozen_after_next import LikeWorkday, Steps
from test_major_not_listed import DROPDOWN, FIRST, MATH
from test_reuse import LLM, _own_cache, browser, fill  # noqa: F401

from jobagent import resume
from jobagent.apply import adapters, audit, forms, resume_fill, runner
from jobagent.apply.ats_cornerstone import Cornerstone

LINE = ["Mathematics", "Applied Mathematics", "Mathematics and Statistics"]


@pytest.fixture(params=[False, True], ids=["没加那一行", "加了那一行"])
def line(request, analytics_profile, monkeypatch):  # noqa: F811
    master, bachelor = analytics_profile["education"]
    master["field_alternatives"], bachelor["degree"] = ["Business", "Finance"], f"B.S. in {MATH}"
    if request.param:
        bachelor["field_alternatives"] = LINE
    wait = forms._until_answered
    monkeypatch.setattr(forms, "_until_answered", lambda page, most, *a, **k: wait(page, min(most, 500), *a, **{**k, "floor": 250, "early": 150}))
    return request.param


box = lambda options, required=True, **k: {"id": "d", "kind": "select", "label": "Education 2 — Discipline", "nth": 1, "value": "", "options": ["Accounting", "Nursing", *options], "required": required, **k}  # noqa: E731


# ---- 本科：加不加那一行，原来认得的写法和“Other”都一样

@pytest.mark.parametrize("options, want", [
    (["Mathematics", "Mathematics and Statistics"], "Mathematics"), (["Math/Science", "Other"], "Math/Science"), (["Mathematical Sciences", "Other"], "Mathematical Sciences"),
    (["Pure and Applied Mathematics"], "Pure and Applied Mathematics"), (["27.0101 Mathematics, General."], "27.0101 Mathematics, General."), (["Mathematics (BA)"], "Mathematics (BA)"),
    (["Other"], "Other"), (["Chemistry and Applied Mathematics", "Other"], "Other"), (["Chemistry and Applied Mathematics"], None), (["Applied Mathematics and Statistics", "Other"], "Other"),
    (["Math Ed.", "Other"], "Other"), (["Mathematics - Economics", "Other"], "Other"), (["Mathematics - Statistics", "Other"], "Other"), (["Mathematics & Computer Science"], None)])
def test_the_same_with_and_without_the_line(line, options, want):
    f = box(options)
    assert forms.major_pick(f, MATH, f["options"])[1] == want
    got = resume_fill._edu_value(f, "discipline", {"field": MATH, "level": "bachelor"})
    assert got == want or got in (None, MATH) and want in (None, "Other")  # the rest is picked while filling


@pytest.mark.parametrize("options", [["Mathematics and Statistics"], ["Mathematics / Statistics", "Other"], ["Statistics and Mathematics", "Other"]])
def test_the_line_adds_mathematics_and_statistics_and_nothing_else(line, options):
    f = box(options)
    assert forms.major_pick(f, MATH, f["options"])[1] == (options[0] if line else options[1] if len(options) > 1 else None)


def test_half_of_the_name_finds_the_other_half(line):
    f = box(["Mathematics", "Mathematics and Statistics"])
    assert forms.major_pick(f, "Applied Mathematics", f["options"])[1] == "Mathematics"


def test_other_only_where_the_box_must_be_filled(line):
    f = box(["Other"], required=False)
    assert forms.major_pick(f, MATH, f["options"])[1] is None


# ---- 硕士：不受影响

@pytest.mark.parametrize("options, want", [(["Business", "Mathematics"], "Business"), (["Finance", "Mathematics and Statistics"], "Finance"), (["Mathematics", "Mathematics and Statistics", "Other"], None),
                                           (["Business Administration", "Mathematics", "Other"], None)])
def test_the_masters_box_never_gets_mathematics(line, options, want):
    f = {**box(options), "label": "Education 1 — Discipline", "nth": 0}
    assert forms.major_pick(f, "Business Analytics", f["options"]) == (True, want)
    assert resume_fill._edu_value(f, "discipline", {"field": "Business Analytics", "level": "master"}) == (want or "Business Analytics")


# ---- 在网页上真的选一次

@pytest.mark.parametrize("prompt", [True, False])
@pytest.mark.parametrize("more, want", [(["Chemistry and Applied Mathematics", "Other"], "Other"), (["Math/Science", "Other"], "Math/Science"), (["Mathematics and Statistics", "Other"], ("Other", "Mathematics and Statistics"))])
def test_on_the_page(browser, line, prompt, more, want):  # noqa: F811
    page = browser.new_page()
    page.set_content((PROMPT_PAGE % (json.dumps([*FIRST, *more]), "true")).replace("show(TOP, false)", "show(LEAVES, true)") if prompt else DROPDOWN % json.dumps([*FIRST, *more]))
    f = {"id": "q", "kind": "combobox", "prompt": prompt, "editable": True, "label": "Education 2 — Field of Study", "required": True}
    want = want if isinstance(want, str) else want[line]
    assert forms.fill_field(page, f, MATH, lambda v: None) is None
    assert (forms._pill_texts(page, f) if prompt else [page.locator("#q").input_value()]) == [want] == [f["picked"]]
    page.close()


# ---- 程序那道核对：加了那一行也还在查

@pytest.mark.parametrize("value, wrong", [("Chemistry and Applied Mathematics", True), ("Applied Mathematics and Physics", True), ("Math Ed.", True), ("Mathematics", False), ("Business", False), ("Business Administration", False)])
def test_the_check_goes_on_looking(line, analytics_profile, value, wrong):  # noqa: F811
    f = {"id": "q", "label": "Field of Study", "kind": "combobox", "nth": 1, "value": value, "options": []}
    assert bool(audit.major_problems([f], analytics_profile)) is wrong


def test_the_check_lets_the_lines_own_name_pass(line, analytics_profile):  # noqa: F811
    f = {"id": "q", "label": "Field of Study", "kind": "combobox", "nth": 1, "value": "Mathematics and Statistics", "options": []}
    assert bool(audit.major_problems([f], analytics_profile)) is not line


# ---- 点“下一页”以后浏览器整个没了

@pytest.mark.parametrize("site, want", [(Steps, "unconfirmed"), (LikeWorkday, "failed")])
def test_a_browser_that_is_gone_after_next(fill, monkeypatch, site, want):  # noqa: F811
    def gone(page, button):
        raise PlaywrightError("Page.evaluate: Target page, context or browser has been closed")
    monkeypatch.setattr(runner, "press_through", gone)
    out, _ = fill(site(), LLM(), mode="submit")
    assert out.status == want, (out.status, out.reason)


# ---- 只问高中的格子

@pytest.fixture
def part(browser, monkeypatch):  # noqa: F811
    """The second part of the page under another heading, with another name for the school; its one row can't be deleted."""
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    page = browser.new_page()
    page.set_content(PAGE % ("Tell us about yourself. " * 30, "mm/dd/yyyy", "[]"))
    yield lambda *names: page.evaluate("([title, name]) => { Object.assign(PARTS[1], {title, cols: [name + '*', 'City*'], rows: [[]], stay: 1}); draw(); }", names) or (page, Cornerstone())
    page.close()


@pytest.mark.parametrize("title, name", [("High School", "Name of School"), ("High School Education", "School"), ("Education", "Name of School (High School)"), ("Education", "Name of School (High School/GED)")])
def test_a_university_is_never_written_into_a_box_for_the_high_school(part, title, name):
    page, a = part(title, name)
    try:
        a.prepare(page, CTX)
    except adapters.Failed:
        return  # it stops, as before
    f = read(page, a)
    by_rule = resume_fill.resolve(list(f.values()), DATA)
    assert not [x["label"] for x in f.values() if x["id"] in by_rule and "chool" in x["label"]] and "Education 1 — School or University" not in f, list(f)


@pytest.mark.parametrize("title, name", [("Education", "Name of School (High School, College, Other)"), ("Education", "Name of School"), ("High School, College, Other", "School Name"), ("High School and College", "School")])
def test_schools_of_every_kind_are_the_resumes_own(part, title, name):
    page, a = part(title, name)
    a.prepare(page, CTX)
    f = read(page, a)
    got = resume_fill.resolve(list(f.values()), DATA)
    assert [k for k, *_ in count(page)][1] == "edu" and [got.get(f[f"Education {n} — School or University"]["id"]) for n in (1, 2)] == ["State University", "City College"]


# ---- Teamtailor：投完以后的问卷

@pytest.mark.parametrize("path, sent", [("surveys/Ab3d-xYz9-QR7STUvwxyzABcdEFghIJklMNopQR_stU", True), ("surveys/Ab3d-xYz9-QR7STUvwxyzABcdEFghIJklMNopQR_stU/?track=true", True),
                                        ("surveys/how-was-it-to-apply-for-a-job-at-our-company-in-2026", False), ("surveys/b01ae735-833d-4868-905e-2bdb9f444eb1", False),
                                        ("applications/new?next=/jobs/1-x/surveys/Ab3d-xYz9", False), ("applications/email_verification_needed", False)])
def test_only_a_key_says_that_the_application_is_in(path, sent):
    from jobagent.apply.ats_teamtailor import SENT
    assert bool(SENT.search("https://careers.acme.com/jobs/763897-it-intern/" + path)) is sent
