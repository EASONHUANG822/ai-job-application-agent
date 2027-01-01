"""QC of batch 57: "Unknown School Conv" as a list's way out. Local pages, a fictional applicant."""
import json
from types import SimpleNamespace

import pytest

from jobagent import config, resume
from jobagent.apply import answers, forms
from jobagent.apply.adapters import entry_problems
from test_reuse import browser  # noqa: F401
from test_sp62_qc import OTHERS, leave_out, quick, stays  # noqa: F401

UNKNOWN = "Unknown School Conv"


@pytest.fixture
def prompt(leave_out, quick):  # noqa: F811
    """Fill a Workday school list; what stands there afterwards."""
    def run(listed, school="Harbor University", n=2, js=""):
        _, page, _ = leave_out(["State University"], dead=1)  # only for the page
        page.evaluate("(l) => { MODE.dead = 0; LIST.splice(0, 9, ...l); rows.querySelectorAll('.pills').forEach((p) => p.innerHTML = ''); }", listed)
        if js:
            page.evaluate(js)
        f = next(x for x in forms.snapshot(page).fields if x["label"].startswith(f"Education {n} — School"))
        err = forms._fill_prompt(page, {**f, "school_country": "China" if n == 2 else "United States"}, school)
        return err, page.locator("#rows .pills").nth(n - 1).inner_text().strip()
    return run


@pytest.mark.parametrize("school, n, there", [("Harbor University", 2, UNKNOWN), ("State University", 1, "State University")])
def test_only_the_school_that_is_missing_becomes_unknown(prompt, school, n, there):
    assert prompt([*OTHERS, UNKNOWN, "Unlisted High School"], school, n) == (None, there)


@pytest.mark.parametrize("listed", [["Unknown High School"], ["Unknown School of Design"], ["University of the Unknown"], ["Unknown Soldier School", "Unknown High School Conv"]])
def test_no_real_school_is_taken_for_it(prompt, listed):
    """Alone it is even chosen by the site itself, and has to be taken out again."""
    err, there = prompt([*OTHERS, *listed])
    assert err and there == ""


@pytest.mark.parametrize("better", ["Other", "Not Listed", "School Not Found", "Other China"])
def test_what_says_more_goes_first(prompt, better):
    assert prompt([UNKNOWN, *OTHERS, better]) == (None, better)


def test_one_answer_that_went_wrong_does_not_make_the_school_one_is_at_unknown(prompt):
    """The first search for it finds nothing, the next one does."""
    lost = "() => { let n = 0; const all = LIST.slice(); const gone = LIST.indexOf('State University'); LIST.splice(gone, 1);" \
           " document.addEventListener('keydown', (e) => { if (e.key === 'Enter' && ++n === 2) LIST.push('State University'); }, true); }"
    assert prompt([*OTHERS, UNKNOWN], "State University", 1, lost)[1] in ("", "State University")


BOX = """<label for=s>School</label><input id=s role=combobox aria-controls=l aria-expanded=false aria-autocomplete=list autocomplete=off><ul id=l role=listbox></ul>
<script>const LIST = %s; let lost = %d; const s = document.getElementById('s'), l = document.getElementById('l');
const draw = () => { const q = s.value.toLowerCase(); let hits = LIST.filter((t) => t.toLowerCase().includes(q)); if (q === 'state university' && lost-- > 0) hits = [];
  s.setAttribute('aria-expanded', 'true'); l.innerHTML = ''; for (const t of hits.length ? hits : ['No options']) { const o = document.createElement('li'); o.setAttribute('role', 'option'); o.innerText = t;
    o.onclick = () => { if (hits.length) { s.value = t; l.innerHTML = ''; s.setAttribute('aria-expanded', 'false'); } }; l.append(o); } };
s.oninput = s.onclick = draw; document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { l.innerHTML = ''; s.setAttribute('aria-expanded', 'false'); } });</script>"""


@pytest.mark.parametrize("listed, school, lost, there", [
    ([*OTHERS, UNKNOWN], "Harbor University", 0, UNKNOWN), ([*OTHERS, UNKNOWN], "State University", 0, "State University"), ([*OTHERS, UNKNOWN], "State University", 1, "State University"),
    ([*OTHERS, "Unknown High School", "Unknown School of Design"], "Harbor University", 0, None), ([UNKNOWN, *OTHERS, "Other"], "Harbor University", 0, "Other")])
def test_a_dropdown_that_searches(browser, listed, school, lost, there):  # noqa: F811
    page = browser.new_page()
    page.set_content(BOX % (json.dumps(listed), lost))
    f = next(x for x in forms.snapshot(page).fields if x["label"].startswith("School"))
    err = forms._fill_combobox(page, {**f, "editable": True, "school_country": "China"}, school)
    got = page.locator("#s").input_value()
    page.close()
    assert err if there is None else (err, got) == (None, there)
    assert got not in ("Unknown High School", "Unknown School of Design")


@pytest.mark.parametrize("options, want", [
    (["Alpha College", UNKNOWN], UNKNOWN), (["Unknown School", "Alpha College", "Other"], "Other"), (["School Unknown", "Alpha College", "University Not Listed"], "University Not Listed"),
    (["Alpha College", "Unknown High School"], None)])
def test_a_plain_list(options, want):
    f = {"label": "School", "options": options, "school_country": "China"}
    assert forms._school_option(f, "Harbor University") == want and answers.unlisted_school_option(options) == want


def box(n, value):
    return {"label": f"Education {n} — School or University", "kind": "combobox", "value": value, "required": True, "id": f"q{n}"}


@pytest.mark.parametrize("values, fine", [(["State University", UNKNOWN], True), (["State University", "Unknown High School"], False), (["State University", "Unknown School of Design"], False)])
def test_the_check_of_the_entries(monkeypatch, values, fine):
    data = {"education": [{"school": "State University"}, {"school": "Harbor University"}], "experience": []}
    monkeypatch.setattr(config, "profile", lambda: data)
    monkeypatch.setattr(resume, "structured", lambda kind: data)
    ctx = SimpleNamespace(row={"resume": "DS", "company": "Acme"}, unlisted=set(), sections=set())
    assert (not entry_problems(SimpleNamespace(fields=[box(i + 1, v) for i, v in enumerate(values)]), ctx)) is fine
