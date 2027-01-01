"""Jefferson Health's list on Workday has neither the applicant's first school nor an "Other", and no entry goes without a school.
The entry goes then, as on SuccessFactors (Fluor); the resume file still says it. A local copy with a fictional applicant."""
import json
from types import SimpleNamespace

import pytest

from jobagent import config, resume
from jobagent.apply import adapters, forms
from jobagent.apply.adapters import Workday
from test_reuse import browser  # noqa: F401

SCHOOLS = [{"school": "State University", "degree": "M.S."}, {"school": "City College", "degree": "B.S."}]
PAGE = """<h2>My Experience</h2><h3>Education</h3><div id=rows></div><button onclick="more()">Add Another</button><h3>Languages</h3><button>Add</button><div id=pop></div>
<script>const LIST = %s, LAG = %d, pop = document.getElementById('pop'), rows = document.getElementById('rows'); let turn = 0, n = 0;
const pick = (box, t) => { box.querySelector('.pills').innerHTML = `<div data-automation-id=selectedItem><button onclick="this.parentElement.remove()" data-automation-id=DELETE_charm aria-label=Delete></button>${t}</div>`; box.querySelector('input').value = ''; pop.innerHTML = ''; };
const look = (q) => { const mine = ++turn, box = q.closest('[data-automation-id=multiSelectContainer]'); pop.innerHTML = ''; setTimeout(() => { if (mine !== turn) return;
  const hits = LIST.filter((s) => s.toLowerCase().split(' ').some((w) => w.startsWith(q.value.toLowerCase().split(' ')[0])));
  if (hits.length === 1) return pick(box, hits[0]);
  for (const t of hits.length ? hits : ['No Items.']) { const d = document.createElement('div'); d.innerText = t; d.setAttribute('data-automation-id', 'promptOption'); d.onclick = () => hits.length && pick(box, t); pop.append(d); } }, LAG); };
function more() { n = rows.children.length + 1; const d = document.createElement('div'); d.innerHTML = `<h4>Education ${n}</h4><button onclick="gone(this)">Delete</button>
  <div data-automation-id=multiSelectContainer><label for=q${n}>School or University*</label><span class=pills></span><input id=q${n} data-uxi-widget-type=selectinput required onkeydown="event.key === 'Enter' && look(this)"><span data-automation-id=promptAriaInstruction></span></div>`; rows.append(d); }
function gone(b) { setTimeout(() => b.parentElement.remove(), 300); }
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') pop.innerHTML = ''; });
more(); more(); pick(rows.children[0], 'State University');</script>"""
OTHERS = ["State University", "City University of Beijing", "City of Glasgow College", "Brothers Osborne School", "Notre Dame College", "Notting Hill College", "International Business College", "International Christian University"]
SAID = "Education %d — School or University：选不中 '%s'（看到的选项：无）"


@pytest.fixture
def form(browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "profile", lambda: {"education": [{"school": "State University"}, {"school": "City College", "aliases": ["CC"]}]})
    monkeypatch.setattr(resume, "structured", lambda kind: {"education": SCHOOLS, "experience": []})
    monkeypatch.setattr(Workday, "_remove_old_resumes", lambda self, page, ctx: False)
    page = browser.new_page()
    yield page, SimpleNamespace(row={"resume": "DS", "company": "Acme"}, unlisted=set(), sections=set()), Workday()
    page.close()


def key(n):
    return ("combobox", f"Education {n} — School or University", 0)


@pytest.mark.parametrize("listed, lag, gone", [
    (OTHERS, 200, 2),
    (["State University", "City of Glasgow College", "Notre Dame College"], 200, 2),  # a lone hit, which the site takes by itself, is taken out again
    ([*OTHERS, "City College"], 200, 0),                # it was there all along
    ([*OTHERS, "Other"], 200, 0), ([*OTHERS, "Other - Not Listed"], 200, 0), ([*OTHERS, "Foreign University"], 200, 0), ([*OTHERS, "Unlisted"], 200, 0),
    ([*OTHERS, "Unlisted High School"], 200, 2), ([*OTHERS, "Other - High School (Not Listed)"], 200, 2),  # Jefferson Health's: no way out for a university
    ([*OTHERS, "Unlisted High School/College"], 200, 0), ([*OTHERS, "Unlisted High School or University"], 200, 0), ([*OTHERS, "Unlisted High School", "Unlisted"], 200, 0),
    (OTHERS, 60000, 0)])                                # no answer: that says nothing about the school
def test_only_the_site_s_own_answer_takes_the_entry_off(form, listed, lag, gone):
    page, ctx, a = form
    page.set_content(PAGE % (json.dumps(listed), lag))
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == gone
    assert a._entries(page)["edu"] == 2 - bool(gone) and ctx.unlisted == ({"City College"} if gone else set())
    if gone:
        assert not a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx), "once only"
        a.prepare(page, ctx)
        assert a._entries(page)["edu"] == 1 and page.locator("h4").all_inner_texts() == ["Education 1"]  # not added again, and it is the first that stays


@pytest.mark.parametrize("errors", [
    {key(1): SAID % (1, "State University")},           # the school the applicant is at
    {key(2): SAID % (2, "State University")},
    {key(2): "Education 2 — School or University：TimeoutError: Locator.click"},  # not looked up yet
    {("combobox", "Education 2 — Degree", 0): "Education 2 — Degree：选不中 'B.S.'（看到的选项：无）"}])
def test_nothing_else_takes_an_entry_off(form, errors):
    page, ctx, a = form
    page.set_content(PAGE % (json.dumps(OTHERS), 50))
    assert a.leave_out_school(page, errors, ctx) == 0 and a._entries(page)["edu"] == 2


def test_an_entry_too_many_or_too_few_is_left_alone(form):
    page, ctx, a = form
    page.set_content(PAGE % (json.dumps(OTHERS), 50))
    page.evaluate("more()")
    assert a.leave_out_school(page, {key(2): SAID % (2, "City College")}, ctx) == 0 and a._entries(page)["edu"] == 3


@pytest.mark.parametrize("listed, picked", [
    ([*OTHERS, "Unknown School Conv", "Unlisted High School"], "Unknown School Conv"),  # Jefferson Health's only way out
    ([*OTHERS, "Unknown School Conv", "Other"], "Other"),
    ([*OTHERS, "University of the Unknown"], "")])
def test_a_list_with_only_an_unknown_school_gets_that(form, listed, picked):
    page, ctx, a = form
    page.set_content(PAGE % (json.dumps(listed), 50))
    f = next(x for x in forms.snapshot(page).fields if x["label"].startswith("Education 2 — School"))
    assert (forms._fill_prompt(page, f, "City College") is None) is bool(picked)
    assert page.locator("#rows .pills").nth(1).inner_text().strip() == picked
