"""QC of batch 53: when Workday's list of schools really lacks a school. Local pages with a fictional applicant; no network but 127.0.0.1.
Each test fails on fr69 and passes with out/patch.py, unless its name says "still"."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from jobagent import config, resume
from jobagent.apply import forms
from jobagent.apply.adapters import Workday
from test_reuse import browser  # noqa: F401

SCHOOLS = [{"school": "State University", "degree": "M.S."}, {"school": "Harbor University", "degree": "B.S."}]
PAGE = r"""<style>.v{height:200px;overflow-y:auto;overflow-anchor:none} .o{height:40px}</style><h2>My Experience</h2><h3>Education</h3><p id=say></p><div id=rows></div><button onclick="more()">Add Another</button>
<div id=extra></div><h3>Languages</h3><button>Add</button><div id=pop></div>
<script>
const LIST = %s, MODE = %s, pop = document.getElementById('pop'), rows = document.getElementById('rows'); let turn = 0;
const pick = (box, t) => { box.querySelector('.pills').innerHTML = `<div data-automation-id=selectedItem><button ${MODE.stuck ? '' : 'onclick="this.parentElement.remove()"'} data-automation-id=DELETE_charm aria-label=Delete></button>${t}</div>`; box.querySelector('input').value = ''; pop.innerHTML = ''; };
const row = (box, t, on) => { const d = document.createElement('div'); d.className = 'o'; d.innerText = t; d.setAttribute('data-automation-id', 'promptOption'); if (on) d.onclick = () => pick(box, t); return d; };
const draw = (box, hits) => { pop.innerHTML = '';
  if (hits.length > 5) {  // only the rows in view are there
    const v = document.createElement('div'), inner = document.createElement('div'); v.className = 'v'; inner.style.cssText = `position:relative;height:${hits.length * 40}px`; v.append(inner); pop.append(v);
    const paint = () => { const a = Math.floor(v.scrollTop / 40); inner.replaceChildren(...hits.slice(a, a + 5).map((t, i) => { const d = row(box, t, 1); d.style.cssText = `position:absolute;top:${(a + i) * 40}px`; return d; })); };
    v.onscroll = paint; return paint(); }
  pop.append(...(hits.length ? hits.map((t) => row(box, t, 1)) : [row(box, 'No Items.')])); };
const find = (q) => { const w = q.toLowerCase(); return LIST.filter((s) => { const t = s.toLowerCase(); return MODE.whole ? t === w : w.split(' ').every((k) => [...t.split(' '), ...t.split(/[^a-z]+/)].some((x) => x.startsWith(k))); }); };
const look = async (q) => { const mine = ++turn, box = q.closest('[data-automation-id=multiSelectContainer]'), word = q.value;
  if (MODE.none_first) draw(box, []);
  if (MODE.port) { let ok = false; try { const r = await fetch(`http://127.0.0.1:${MODE.port}/`); await r.text(); ok = r.ok; } catch (e) {} if (!ok) return MODE.none_first || draw(box, []); }
  if (MODE.dead) return;
  setTimeout(() => { if (mine !== turn) return; const hits = find(word); hits.length === 1 ? pick(box, hits[0]) : draw(box, hits); }, 100); };
function more() { const n = rows.children.length + 1, d = document.createElement('div'); d.innerHTML = `<h4>Education ${n}</h4>${n === 1 && MODE.deep ? '' : '<button onclick="gone(this)">Delete</button>'}
  <div data-automation-id=multiSelectContainer><label for=q${n}>School or University*</label><span class=pills></span><input id=q${n} data-uxi-widget-type=selectinput required onclick="MODE.dead && draw(this.closest('[data-automation-id=multiSelectContainer]'), [])" onkeydown="event.key === 'Enter' && look(this)"><span data-automation-id=promptAriaInstruction></span></div>`; rows.append(d); }
function gone(b) { setTimeout(() => b.parentElement.remove(), MODE.slow || 200); }
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') pop.innerHTML = ''; });
more(); more(); document.getElementById('say').innerText = MODE.say || '';
if (!MODE.unset) rows.querySelector('.pills').innerHTML = '<div data-automation-id=selectedItem>State University</div>';
if (MODE.deep) document.getElementById('extra').innerHTML = '<h4>Certifications</h4><div id=cert><h5>Certification 1</h5><button onclick="gone(this)">Delete</button></div>';
</script>"""
OTHERS = ["State University", "Beijing University", "Glasgow College", "Notre Dame College", "International Business College", "International Christian University"]
KEY = ("combobox", "Education 2 — School or University", 0)
SAID = "Education 2 — School or University：选不中 'Harbor University'（看到的选项：无）"


@pytest.fixture
def leave_out(browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "profile", lambda: {"education": [{"school": "State University"}, {"school": "Harbor University", "location": "Harborville, China"}]})
    monkeypatch.setattr(resume, "structured", lambda kind: {"education": SCHOOLS, "experience": []})
    monkeypatch.setattr(Workday, "_remove_old_resumes", lambda self, page, ctx: False)
    page = browser.new_page()

    def run(listed, **mode):
        page.set_content(PAGE % (json.dumps(listed), json.dumps(mode)))
        ctx = SimpleNamespace(row={"resume": "DS", "company": "Acme"}, unlisted=set(), sections=set())
        n = Workday().leave_out_school(page, {KEY: SAID}, ctx)
        return n, page, ctx
    yield run
    page.close()


@pytest.fixture
def quick(monkeypatch):
    """For what is about words only: "No Items." is believed sooner."""
    real = forms._until_answered
    monkeypatch.setattr(forms, "_until_answered", lambda *a, **k: real(*a, **{**k, "floor": 700}))


@pytest.fixture
def server():
    how = {"wait": 0, "status": 200}

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(how["wait"])
            try:
                self.send_response(how["status"])
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"[]")
            except OSError:
                pass

        def log_message(self, *a):
            pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_port, how
    s.shutdown()


def stays(result):
    n, page, ctx = result
    return n == 0 and not ctx.unlisted and page.locator("#rows h4").all_inner_texts() == ["Education 1", "Education 2"]


# ---- the server has nothing to say: "No Items." is no answer then
def test_a_server_that_fails(leave_out, server):
    port, how = server
    how["status"] = 500
    assert stays(leave_out([*OTHERS, "Harbor University"], port=port))


def test_no_network(leave_out):
    assert stays(leave_out([*OTHERS, "Harbor University"], port=1))


def test_a_server_slower_than_the_wait(leave_out, server):
    port, how = server
    how["wait"] = 9
    assert stays(leave_out([*OTHERS, "Harbor University", "Harbor College"], port=port, none_first=1))


def test_what_stood_in_the_list_before(leave_out):
    assert stays(leave_out([*OTHERS, "Harbor University"], dead=1))


# ---- it is there, only not seen
@pytest.mark.parametrize("listed", [
    [*OTHERS, *(f"Harbor College {i}" for i in range(8)), "Harbor University"],
    [*OTHERS, *(f"Otherwise College {i}" for i in range(8)), "Other"]])
def test_further_down_in_a_list_that_draws_only_what_is_in_view(leave_out, quick, listed):
    assert stays(leave_out(listed))


@pytest.mark.parametrize("name", ["N/A", "None", "Unknown", "Non-US Institution", "Outside the US", "Foreign Univ.", "International School/University", "Foreign or International School", "University of Harbor"])
def test_other_names_for_not_in_this_list(leave_out, quick, name):
    assert stays(leave_out([*OTHERS, name]))


def test_other_with_the_country_only(leave_out, quick):
    """An employer has "Other-[Country Name]" and shows none of them for "Other" alone."""
    assert stays(leave_out([*OTHERS, "Other China"], whole=1))


@pytest.mark.parametrize("say", [
    'If your school is not listed , choose "Other-[Country Name]"',  # An employer
    'If you are unable to find your school or university, please search and select "Other".',  # Martin Marietta
    'Do not use drop down. If you are unable to find your school, please enter "Not Found".'])  # Eversource
def test_the_page_itself_says_what_to_pick(leave_out, quick, say):
    assert stays(leave_out(OTHERS, say=say))


def test_the_first_school_was_not_taken_either(leave_out, quick):
    assert stays(leave_out(OTHERS, unset=1))


def test_a_lone_hit_that_stays_in_the_box(leave_out, quick):
    assert stays(leave_out([*OTHERS, "Harbor College"], stuck=1))


# ---- pressing Delete
def test_only_the_entry_s_own_delete_is_pressed(leave_out, quick):
    n, page, ctx = leave_out(OTHERS, deep=1)
    assert n == 2 and page.locator("#cert").count() == 1 and page.locator("#rows h4").all_inner_texts() == ["Education 1"]


def test_an_entry_that_goes_slowly(leave_out, quick):
    n, page, ctx = leave_out(OTHERS, slow=2500)
    assert n == 2 and ctx.unlisted == {"Harbor University"}


def test_still_gone_when_it_is_really_not_there(leave_out, server):
    port, _ = server
    n, page, ctx = leave_out(OTHERS, port=port)
    a, snap = Workday(), forms.snapshot(page, Workday().root)
    assert n == 2 and page.locator("#rows h4").all_inner_texts() == ["Education 1"] and page.locator(".pills").inner_text().strip() == "State University"
    assert not any("教育" in p or "段" in p for p in a.check(page, snap, ctx))  # and nobody asks for the second one again
    a.prepare(page, ctx)
    assert page.locator("#rows h4").count() == 1
    page.set_content("<h2>Review</h2><h3>Education</h3><h4>Education 1</h4><p>State University</p>")
    assert not a.check_before_submit(page, ctx)


@pytest.mark.parametrize("text, says", [
    ("If you can't find your school, select Other", True), ("If your college isn’t in the list please type Not Listed", True), ("Use \"Other\" for foreign universities", True),
    ("Our university hospital does not discriminate", False), ("Please list your education, starting with the most recent school.", False), ("If you did not attend college, skip this section", False),
    ("School or University*\nNo matches found\nNo Items.", False)])
def test_what_counts_as_saying_so(text, says):
    assert forms.says_what_to_pick(f"Education\n{text}\nEducation 1") == says
