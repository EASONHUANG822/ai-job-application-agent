"""Merz' list of schools has neither the applicant's first school nor an "Other", and no entry goes without a school. The entry goes then, as on
SuccessFactors (Fluor) and Workday (Jefferson Health); the resume file still says it. A local copy with a fictional applicant."""
import json
from types import SimpleNamespace

import pytest
from test_site_forms import browser  # noqa: F401

from jobagent import config, resume
from jobagent.apply import adapters, forms
from jobagent.apply.ats_phenom import Phenom

SCHOOLS = [{"school": "State University", "degree": "M.S."}, {"school": "City College", "degree": "B.S."}]
# the box asks its server while one types, from three letters on, and keeps every answer; "Enter" with no list open stands for "Next"
PAGE = """<div class="phenom-form-container"><form class="rjsf" onsubmit="window.turned = (window.turned || 0) + 1; return false"><fieldset><legend>Education</legend><div id="rows"></div>
<button type="button" class="btn btn-add">+ Add Education</button></fieldset><p>SAYS</p><button type="submit">Next</button></form></div>
<script>const LIST = %s, LAG = %d, BACK = %d, rows = document.getElementById('rows'), held = {}; window.asked = [];
const close = () => document.querySelectorAll('.rbt-menu').forEach((m) => m.remove());
const show = (q, words) => { close(); const m = document.createElement('div'); m.className = 'rbt-menu'; m.setAttribute('role', 'listbox'); q.parentElement.append(m);
  for (const t of words) { const o = document.createElement('a'); o.setAttribute('role', 'option'); o.style.display = 'block'; o.innerText = t; o.onclick = () => { q.value = t; close(); }; m.append(o); } };
let turn = 0;
const look = async (q) => { const word = q.value.toLowerCase(), mine = ++turn; if (word.length < 3) return close(); show(q, ['Searching...']);
  if (!(word in held)) { window.asked.push(word); let down = false; await new Promise((ok) => setTimeout(ok, LAG));
    try { down = !(await fetch('/widgets?q=' + encodeURIComponent(word), { method: 'POST' })).ok; } catch (e) { down = true; }
    held[word] = down ? [] : LIST.filter((s) => s.toLowerCase().includes(word)); }
  if (mine === turn) show(q, held[word].length ? held[word] : ['No matches found.']); };
const row = (i, school) => `<div class="array-item"><div class="col-9"><div class="field field-string"><label class="control-label" for="educationData[${i}].schoolName">School<span class="required">*</span></label>
  <div class="rbt"><input type="text" id="educationData[${i}].schoolName" class="rbt-input-main form-control" role="combobox" aria-autocomplete="both" required value="${school}" oninput="look(this)"></div></div>
  <div class="field field-string"><label class="control-label" for="educationData[${i}].degree">Degree</label><input type="text" id="educationData[${i}].degree" value="B.S."></div></div>
  <div class="col-3 array-item-toolbox">BUTTON</div></div>`;
let have = START;
const draw = () => { rows.innerHTML = have.map((s, i) => row(i, s)).join(''); };
const gone = (b) => { const i = [...rows.children].indexOf(b.closest('.array-item')), was = have[i]; have.splice(i, 1); setTimeout(draw, 200); if (BACK) setTimeout(() => { have.push(was); draw(); }, BACK); };
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
draw();</script>"""
MINUS = '<button type="button" class="btn btn-danger" onclick="gone(this)">-</button>'
OTHERS = ["State University", "Christian Brothers University", "Isothermal Community College (NC)", "City University of Beijing", "Notre Dame College", "International Christian University"]
# what Merz' list had for "International" all 23 of them
WORLD = ["Alliant International University", "American International College", "Arizona International College", "Bmc International College", "Columbia International University",
         "DDI-Asia/Pacific International Ltd", "Florida International University", "International College", "International Fine Arts College", "International Institue of the Americas",
         "International Reform University", "Jones International University", "Mahidol University International College", "Monterey Institute of International Studies",
         "Salem International University", "Schiller International University", "School for International Training", "Stamford International College",
         "Texas A&M International University", "Trinity International University", "Virginia International University", "Western International University", "William Carey International University"]
NAMED = [s for s in WORLD if s != "International College"]
SAID = "Education %d — School or University：下拉框里找不到 '%s'（看到的选项：无）"


def key(n):
    return ("combobox", f"Education {n} — School or University", 0)


@pytest.fixture
def form(browser, monkeypatch):  # noqa: F811
    """page, ctx and adapter for the schools on the site's list."""
    monkeypatch.setattr(config, "profile", lambda: {"education": [{"school": "State University"}, {"school": "City College", "aliases": ["Town College"]}]})
    monkeypatch.setattr(resume, "structured", lambda kind: {"education": SCHOOLS, "experience": []})
    context = browser.new_context()

    def serve(listed=OTHERS, lag=100, back=0, button=MINUS, start=("State University", ""), says="", down_from=99, broken_from=99):
        html, asked = (PAGE % (json.dumps(listed), lag, back)).replace("BUTTON", button).replace("START", json.dumps(list(start))).replace("SAYS", says), []

        def answer(r):
            if "/widgets" in r.request.url:
                asked.append(1)
                # the site's own words: also "no such school" is a failure, and one of its back end comes with a 200 as well
                said = {"status": "failure", "statusCode": "SERVICE_ERROR" if len(asked) >= broken_from else "NO_RECORD_FOUND_ERROR", "data": []}
                return r.fulfill(status=500 if len(asked) >= down_from else 200, content_type="application/json", body=json.dumps({"applyGetReferences": said}))
            return r.fulfill(content_type="text/html; charset=utf-8", body=html)
        context.route("**/*", answer)
        page, a = context.new_page(), Phenom()
        page.goto("https://careers.example.test/1")
        a.tidy(page)
        ctx = SimpleNamespace(row={"resume": "DS", "company": "Acme"}, unlisted=set(), qa=[], seen=[], profile=config.profile(), insists=set())
        return page, ctx, a
    yield serve
    context.close()


def left(page):
    return [page.locator(x).input_value() for x in [f'[id="educationData[{i}].schoolName"]' for i in range(page.locator(".array-item").count())]]


def test_the_entry_goes_when_the_site_itself_has_neither_the_school_nor_an_other(form):
    page, ctx, a = form()
    errors = {key(2): SAID % (2, "City College")}
    assert a.leave_out_school(page, errors, ctx) == 2 and ctx.unlisted == {"City College"}
    assert left(page) == ["State University"] and not page.evaluate("window.turned")  # the first one stays, and no "Enter" turned the page
    assert [(q["kind"], "还有 1 段" in q["value"]) for q in ctx.qa] == [("note", True)] and adapters.resume_targets(ctx)["edu"] == 1
    asked = page.evaluate("window.asked")
    assert {"city", "town", "other", "not", "unlisted", "unknown"} <= set(asked) and asked[0] == "state university" and asked[-1] == "state universi"  # not out of its memory
    assert not a.leave_out_school(page, errors, ctx) and left(page) == ["State University"], "once only"
    page.keyboard.press("Tab")
    page.locator('[id="educationData[0].degree"]').press("Enter")
    assert page.evaluate("window.turned") == 1  # the key works again


@pytest.mark.parametrize("more", ["City College", "Town College", "Other", "School Not Listed", "Other - International", "Unknown School", "Unlisted"])
def test_a_list_with_the_school_or_a_way_out_keeps_the_entry(form, more):
    page, ctx, a = form([*OTHERS, more])
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == 0
    assert len(left(page)) == 2 and not ctx.unlisted and not ctx.qa


@pytest.mark.parametrize("how", [
    {"listed": OTHERS[1:]},                                        # its search doesn't even find the school that stands in the first entry
    {"lag": 60000},                                                # no answer at all
    {"down_from": 1}, {"down_from": 5}, {"down_from": 15},         # the server fails: from the start, later, or at the very last look, when the box still remembers the first answer
    {"broken_from": 15},
    {"says": "If your school is not listed, please select Other"},
    {"start": ("", "")}, {"start": ("George State University", "")}, {"start": ("State University", "", "")}, {"start": ("State University",)}])
def test_whatever_isnt_certain_keeps_the_entry(form, how):
    page, ctx, a = form(**how)
    was = len(left(page))
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == 0
    assert len(left(page)) == was and not ctx.unlisted and not ctx.qa and not page.evaluate("window.turned")


@pytest.mark.parametrize("errors", [
    {key(1): SAID % (1, "State University")}, {key(2): SAID % (2, "State University")}, {key(2): "Education 2 — School or University：TimeoutError: Locator.click"},
    {("combobox", "Education 2 — Degree", 0): "Education 2 — Degree：下拉框里找不到 'B.S.'（看到的选项：无）"}])
def test_nothing_else_takes_an_entry_off(form, errors):
    page, ctx, a = form()
    assert a.leave_out_school(page, errors, ctx) == 0 and len(left(page)) == 2


@pytest.mark.parametrize("button, goes", [
    (MINUS, True), (MINUS.replace(">-<", "><span>[-] Remove Education</span><"), True), (MINUS.replace(">-<", ' aria-label="Remove"><'), True),
    ("", False), (MINUS + MINUS, False), (MINUS.replace(">-<", ">+<"), False), (MINUS.replace(">-<", ">Move up<"), False), (MINUS.replace(">-<", "><"), False),
    ('<button type="button" class="btn btn-danger">-</button>', False)])  # pressed, and the entry is still there
def test_only_the_entrys_own_remove_button_is_pressed(form, button, goes, monkeypatch):
    page, ctx, a = form(button=button)
    monkeypatch.setattr(Phenom, "_list_lacks", lambda *a: True)
    page.add_style_tag(content="button { min-width: 20px; min-height: 20px }")
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == (2 if goes else 0)
    assert left(page) == (["State University"] if goes else ["State University", ""]) and bool(ctx.unlisted) is goes


def test_an_entry_that_comes_back_stops_the_job(form, monkeypatch):
    page, ctx, a = form(back=1500)
    monkeypatch.setattr(Phenom, "_list_lacks", lambda *a: True)
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == 0 and not ctx.unlisted and not ctx.qa
    monkeypatch.setattr(adapters.Adapter, "check", lambda self, *a: [])
    ctx.unlisted = {"City College"}  # back only after it had been looked at: seen before "Next"
    assert any("又回来了" in x for x in a.check(page, forms.snapshot(page, a.root), ctx))


def test_international_college_is_a_school_among_the_others_of_that_word(form):
    page, ctx, a = form([*OTHERS, *WORLD])
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == 2 and left(page) == ["State University"]


@pytest.mark.parametrize("listed", [
    ["State University", "International College"], ["State University", "International College", *NAMED[:4]],  # too few others: it may well be the way out
    [*OTHERS, *WORLD, "International University"], [*OTHERS, *WORLD, "International School"], [*OTHERS, *WORLD, "International Institution"], [*OTHERS, *WORLD, "Foreign College"],
    [*OTHERS, *WORLD, "Outside US"], [*OTHERS, *WORLD, "Other"], [*OTHERS, *WORLD, "International College (Other)"]])
def test_every_other_way_out_still_keeps_the_entry(form, listed):
    page, ctx, a = form(listed)
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == 0 and len(left(page)) == 2 and not ctx.unlisted


@pytest.mark.parametrize("listed, asks, want", [
    ([*OTHERS, *WORLD], {}, False), ([*OTHERS, *WORLD], {"a_school": ""}, False), ([*OTHERS, *NAMED], {}, True), ([*OTHERS, *WORLD], {"a_school": "International College"}, True)])
def test_without_the_name_the_rule_is_what_it_was(form, listed, asks, want):
    """Workday gives no name: "International College" stops it there, whatever stands beside it."""
    page, ctx, a = form(listed)
    box = next(f for f in forms.snapshot(page, a.root).fields if f["label"].startswith("Education 2 — School"))
    page.evaluate("document.querySelector('form').addEventListener('keydown', (e) => { if (e.key === 'Enter') e.preventDefault(); })")
    assert forms.prompt_lacks(page, box, ["City College"], "State University", "", **asks) is want


def test_only_phenom_gives_the_name():
    import pathlib
    import re
    calls = {p.name: re.findall(r"prompt_lacks\(page.*", p.read_text()) for p in pathlib.Path(forms.__file__).parent.glob("*.py")}
    assert {n: ["a_school=" in c for c in said] for n, said in calls.items() if said and n != "forms.py"} == {"adapters.py": [False], "ats_phenom.py": [True]}


@pytest.mark.parametrize("shown, start, wrong", [
    ("State University in Saint Cloud", "08/2026", 0), ("State University in St. Cloud", "08/2026", 0), ("State University in Saint Cloud", "01/2026", 1),
    ("State University in Saint Paul", "08/2026", 2), ("Saint Cloud University", "08/2026", 2)])
def test_the_lists_saint_is_the_resumes_st(form, monkeypatch, shown, start, wrong):
    """Merz: one school counted as two before "Next", and its dates weren't compared with anything."""
    page, ctx, a = form(start=(shown,))
    monkeypatch.setattr(resume, "structured", lambda kind: {"education": [{"school": "State University in St. Cloud", "degree": "M.S.", "start": "2026-09", "end": "2028-05"}, SCHOOLS[1]], "experience": []})
    monkeypatch.setattr(config, "profile", lambda: {"education": [{"school": "State University in St. Cloud"}, {"school": "City College"}]})
    ctx.unlisted = {"City College"}
    page.evaluate("""start => document.querySelector('[id="educationData[0].degree"]').closest('.field').insertAdjacentHTML('afterend', `<div class="field field-string">
      <label class="control-label" for="educationData[0].startDate">From</label><input type="text" id="educationData[0].startDate" value="${start}"></div>`)""", start)
    a.tidy(page)
    said = a.check(page, forms.snapshot(page, a.root), ctx)
    assert len(said) == wrong, said
    assert wrong != 1 or "开始日期" in said[0]
    assert page.input_value('[id="educationData[0].schoolName"]') == shown  # for comparing only
