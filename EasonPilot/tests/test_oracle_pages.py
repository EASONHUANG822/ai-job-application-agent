"""Oracle's application on four pages: the second and third hold nothing but ADD EDUCATION / ADD EXPERIENCE, no
box of their own. Driven by the real apply_job on a local page."""
import json

import pytest

from jobagent import config
from jobagent.apply import ats_oracle, runner
from jobagent.apply.ats_oracle import Oracle
from test_reuse import ROW, LLM, _own_cache, browser, fill  # noqa: F401

HTML = """<body><h1>Intern</h1>PAGES<script>
const MONTHS = ['January','February','March','April','May','June','July','August','September','October','November','December'];
const mm = (m) => String(MONTHS.indexOf(m) + 1).padStart(2, '0');
function section(box, what, who, title, old) {
  box.className = 'profile-item-container';
  box.innerHTML = `<h3>${what}</h3><div class=tiles></div><div class="profile-item-content--form" style="display:none">
    <label>${who} *<input class=who></label><label>${title}<input class=what></label>
    <label>Start Date Month<input class=sm></label><label>Start Date Year<input class=sy></label>
    <label>End Date Month<input class=em></label><label>End Date Year<input class=ey></label></div>
    <div class=act style="display:none"><button type=button class=no>Cancel</button><button type=button class=yes>Add ${what}</button></div>
    <button type=button class="apply-flow-profile-item-tile__new-tile">Add ${what}</button>`;
  const q = (s) => box.querySelector(s), tiles = q('.tiles'), small = q('.profile-item-content--form'), act = q('.act'), add = q('.apply-flow-profile-item-tile__new-tile');
  const show = (on) => { small.style.display = act.style.display = on ? '' : 'none'; add.style.display = tiles.style.display = on ? 'none' : ''; };
  const shut = () => { small.querySelectorAll('input').forEach((i) => i.value = ''); show(false); };
  const tile = (a, b) => { const t = document.createElement('article'); t.className = 'apply-flow-profile-item-tile';
    t.innerHTML = `<div>${a}</div><div>${b}</div><button type=button aria-label="Delete" class="apply-flow-profile-item-tile__delete-icon">x</button>`;
    t.querySelector('button').onclick = () => setTimeout(() => t.remove(), 30); tiles.append(t); };
  add.onclick = () => show(true); q('.no').onclick = shut;
  q('.yes').onclick = () => { const v = (c) => q('.' + c).value; const t = [v('what'), `${v('who')} ${mm(v('sm'))}/${v('sy')} - ${mm(v('em'))}/${v('ey')}`]; setTimeout(() => tile(...t), 20); shut(); };
  old.forEach((t) => tile(...t)); }
OLD_AND_NEW
function go(n) { document.querySelectorAll('.pg').forEach((p, i) => p.style.display = i + 1 === n ? '' : 'none'); }
go(1);
</script></body>"""
FOUR = """<div class=pg><label>First Name *<input required></label><button type=button onclick="go(2)">Next</button></div>
<div class=pg style="display:none"><p>Fields marked with an asterisk are required.</p><div id=edu></div><button type=button onclick="go(1)">Back</button><button type=button onclick="go(3)">Next</button></div>
<div class=pg style="display:none"><p>Fields marked with an asterisk are required.</p><div id=job></div><button type=button onclick="go(2)">Back</button><button type=button onclick="go(4)">Next</button></div>
<div class=pg style="display:none"><label>City *<input required></label><button type=button onclick="go(3)">Back</button><button type=button>Submit</button></div>"""
DRAW = "section(edu, 'Education', 'School', 'Major', %s); section(job, 'Experience', 'Employer Name', 'Job Title', %s);"
DATA = {"experience": [{"company": "Globex", "title": "Data Intern", "start": "2026-04", "end": "2026-07"}, {"company": "Initech", "title": "Intern", "start": "2024-06", "end": "2024-09"}],
        "education": [{"school": "Example State", "degree": "B.S.", "level": "bachelor", "field": "Statistics", "start": "2021-09", "end": "2025-06"}]}
OLD = DRAW % (json.dumps([["Biology", "Old College 09/2015 - 06/2019"]]), json.dumps([["Cook", "Diner 06/2020 - 09/2020"]]))
OURS = ["Statistics Example State 09/2022 - 06/2026", "Data Intern Globex 04/2026 - 07/2026", "Intern Initech 06/2024 - 09/2024"]


class Form(Oracle):
    def __init__(self, pages, draw):
        super().__init__()
        self.html = HTML.replace("PAGES", pages).replace("OLD_AND_NEW", draw)

    def open(self, page, row, ctx, read):
        page.set_content(self.html)


@pytest.fixture
def send(fill, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(ats_oracle, "structured", lambda kind: DATA)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)

    def run(pages, draw):
        sent = []

        def press(page, adapter, sub, ctx, qa, *a):
            sent.extend(page.locator(".apply-flow-profile-item-tile").evaluate_all("ts => ts.map((t) => [...t.querySelectorAll('div')].map((d) => d.textContent).join(' '))"))
            return runner.Outcome("submitted", "ok", qa)
        monkeypatch.setattr(runner, "_submit", press)
        out, _ = fill(Form(pages, draw), LLM(**{"First Name": "Alex", "City": "Springfield"}), mode="submit", row={**ROW, "ats": "oracle"})
        return out, sent
    return run


@pytest.mark.parametrize("draw", [DRAW % ("[]", "[]"), OLD], ids=["nothing-there", "left-by-an-earlier-visit"])
def test_pages_with_nothing_but_an_add_button_are_filled(send, draw):
    out, sent = send(FOUR, draw)
    assert out.status == "submitted" and sent == OURS
    assert [q["label"] for q in out.answers if q["basis"] == "resume-data"] == ["Education 1", "Work Experience 1", "Work Experience 2"]


def test_entries_nobody_looked_at_are_never_sent(send):
    """The form opens on its last page: what an earlier visit left on the others would go in unseen."""
    jumps = FOUR.replace('onclick="go(2)">Next', 'onclick="go(4)">Next', 1)
    out, sent = send(jumps, OLD)
    assert out.status == "failed" and "没有核对过" in out.reason and not sent
    assert send(jumps, DRAW % ("[]", "[]"))[0].status == "submitted", "empty lists are no reason to stop: the resume has it all"
