"""Filling waits for what the site shows instead of a fixed time: quick on a quick site, and right on a slow one."""
import copy
import json
import http.server
import threading
import time
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import answers, forms, runner
from jobagent.apply.adapters import Workday

PROMPT = """<div data-automation-id="multiSelectContainer"><label for=q>%s</label><span class=pills></span>
<input id=q data-uxi-widget-type="selectinput"><span data-automation-id="promptAriaInstruction"></span></div><div id=pop></div>
<script>const q = document.getElementById('q'), pop = document.getElementById('pop'), pills = document.querySelector('.pills');
const pick = (t) => { const p = document.createElement('div'); p.setAttribute('data-automation-id', 'selectedItem'); p.innerText = t; pills.append(p); pop.innerHTML = ''; };
const show = (items) => { pop.innerHTML = ''; for (const t of items) { const d = document.createElement('div'); d.innerText = t;
  d.setAttribute('data-automation-id', 'promptOption'); d.onclick = () => t === 'No Items.' || pick(t); pop.append(d); } };
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') pop.innerHTML = ''; });
%s</script>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture(scope="module")
def server():
    """/300 answers after 0.3 s."""
    class Slow(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(int(self.path.strip("/") or 0) / 1000)
            self.send_response(200), self.send_header("Content-Type", "text/html"), self.end_headers()
            self.wfile.write(b"<body></body>")

        def log_message(self, *a):
            pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/"
    s.shutdown()


@pytest.fixture
def page(browser, server):
    p = browser.new_page()
    p.goto(server)
    forms.traffic(p)
    yield p
    p.close()


def pills(page):
    return page.locator('[data-automation-id="selectedItem"]').all_inner_texts()


def fill(page, label, script, value):
    page.set_content(PROMPT % (label, script))
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "combobox")
    t = time.monotonic()
    return forms.fill_field(page, f, value, lambda v: None), time.monotonic() - t


@pytest.mark.parametrize("search, most", [
    # what was there before the search stays until the hits come: it is not the answer
    ("setTimeout(() => show(['Python (Programming Language)', 'Python IDLE']), 600)", 3),
    # slower than the 1.8 s that used to be waited: nothing was picked then
    ("fetch('/2600').then(() => show(['Python (Programming Language)', 'Python IDLE']))", 6),
    # "No Items." while the site is still looking
    ("show(['No Items.']); setTimeout(() => show(['Python (Programming Language)']), 800)", 4),
    # the hits are drawn one after the other
    ("show(['Python IDLE']); setTimeout(() => show(['Python IDLE', 'Python (Programming Language)']), 200)", 3),
])
def test_a_skill_is_picked_when_its_search_has_answered(page, search, most):
    script = "q.onclick = () => show(['Java', 'Pythonista']); q.onkeydown = (e) => { if (e.key === 'Enter') { %s } };" % search
    err, took = fill(page, "Type to Add Skills", script, "Python, Rust")
    assert err is None and pills(page)[0] == "Python (Programming Language)"
    assert took < most + 8  # Rust finds nothing: that search may take its time


def test_a_search_without_a_hit_is_over_when_the_server_has_answered(page):
    script = "q.onclick = () => show(['No Items.']); q.onkeydown = (e) => { if (e.key === 'Enter') fetch('/200') };"
    err, took = fill(page, "Type to Add Skills", script, "Rust, Zig")
    assert err and not pills(page) and 3.6 <= took < 5  # 1.8 s each: hits can be drawn half a second after the answer


def test_a_quick_site_costs_no_fixed_wait(page):
    script = "q.onkeydown = (e) => { if (e.key === 'Enter') setTimeout(() => show([q.value, q.value + ' Tools']), 100) };"
    err, took = fill(page, "Type to Add Skills", script, "SQL, Tableau, Git, Pandas")
    assert err is None and pills(page) == ["SQL", "Tableau", "Git", "Pandas"] and took < 6  # it was 17 s


def test_a_school_the_site_picks_wrongly_is_taken_out_again(page):
    script = "q.onkeydown = (e) => { if (e.key === 'Enter') setTimeout(() => q.value === 'Other' ? show(['Other']) : pick('Gamma Beauty University'), 100) };" \
             "pills.onclick = () => { pills.innerHTML = '' };"
    page.set_content(PROMPT % ("School or University", script))
    page.evaluate("""() => new MutationObserver(() => { for (const p of pills.children) if (!p.querySelector('[data-automation-id="DELETE_charm"]')) {
      const c = document.createElement('span'); c.setAttribute('data-automation-id', 'DELETE_charm'); c.innerText = ' x'; p.append(c); } }).observe(pills, {childList: true})""")
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "combobox")
    assert forms.fill_field(page, f, "Delta Institute of Technology", lambda v: None) is None
    assert [p.split()[0] for p in pills(page)] == ["Other"]


def test_a_list_that_comes_late_is_read(page):
    """Read as empty after 0.7 s, its question went to the planner without its options."""
    page.set_content("""<label for=b>State*</label><button id=b aria-haspopup=listbox>Select One</button><div id=pop></div><script>
      b.onclick = () => setTimeout(() => { pop.innerHTML = '<div role=option>Missouri</div><div role=option>Illinois</div>' }, 1300)</script>""")
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "combobox")
    forms.load_dropdown_options(page, [f])
    assert f["options"] == ["Missouri", "Illinois"]


def test_a_known_option_is_clicked_without_typing(page):
    page.set_content("""<label for=b>Are you 18?*</label><button id=b aria-haspopup=listbox>Select One</button><div id=pop></div><script>
      b.onclick = () => { pop.innerHTML = '<div role=option>Yes, but not now</div><div role=option>Yes</div>';
        for (const o of pop.children) o.onclick = () => { b.innerText = o.innerText; pop.innerHTML = '' } }</script>""")
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "combobox")
    forms.load_dropdown_options(page, [f])
    assert forms.fill_field(page, f, "Yes", lambda v: None) is None and page.locator("#b").inner_text() == "Yes"


def test_the_same_list_is_read_once(page):
    """Three languages with the same six questions each: 21 lists were read to the end."""
    page.set_content("".join(f"<label for=b{i}>{q}*</label><button id=b{i} aria-haspopup=listbox>Select One</button>" for i, q in enumerate(["Reading", "Reading", "Writing"])) +
                     """<div id=pop style="height:60px;overflow:auto"></div><script>let ends = 0; pop.onscroll = () => ends++;
      const lists = [Array.from({length: 30}, (_, n) => 'Level ' + n), null, ['Low', 'High']]; lists[1] = lists[0];
      document.querySelectorAll('button').forEach((b, i) => b.onclick = () => { pop.innerHTML = lists[i].map((t) => `<div role=option>${t}</div>`).join('') });
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape') pop.innerHTML = '' })</script>""")
    fs = [f for f in forms.snapshot(page).fields if f["kind"] == "combobox"]
    forms.load_dropdown_options(page, fs[:1])
    once = page.evaluate("ends")
    fs[0]["options"] = []
    forms.load_dropdown_options(page, fs)
    assert [len(f["options"]) for f in fs] == [30, 30, 2] and once <= page.evaluate("ends") <= 2 * once + 1


STEP = """<div data-automation-id=applyFlowPage><h2 id=h>My Experience</h2><label>City*<input id=c required></label>
<button id=n>Save and Continue</button></div><div id=e></div><script>n.onclick = () => fetch('/%s').then(() => { %s })</script>"""


def test_next_waits_until_the_site_has_saved(page):
    """An employer took longer than the 3 s that were waited: the same step was read again, and its fields then went one by one."""
    page.set_content(STEP % (4500, "h.innerText = 'Application Questions'; c.parentElement.remove()"))
    sig = forms.page_signature(page)
    page.click("#n")
    t = time.monotonic()
    assert forms.wait_until_moved(page, sig, []) and 4 < time.monotonic() - t < 6


@pytest.mark.parametrize("after, most", [("e.innerHTML = '<div role=alert>City is required</div>'", 3), ("", 5)])
def test_next_that_stays_is_noticed(page, after, most):
    page.set_content(STEP % (300, after))
    sig = forms.page_signature(page)
    page.click("#n")
    t = time.monotonic()
    assert not forms.wait_until_moved(page, sig, []) and time.monotonic() - t < most


def test_a_step_that_is_gone_is_not_filled(page, monkeypatch):
    """The page moves on while the model is thinking: every box that had gone was waited for, 5 to 20 s each."""
    page.set_content("".join(f"<label>Question {i}*<input required></label>" for i in range(5)))
    snap = forms.snapshot(page)

    def plan(todo, *a, **k):
        page.set_content("<h2>Next step</h2><label>Other*<input required></label>")
        return answers.Plan(items=[answers.Item(f, "x", "fact") for f in todo])
    monkeypatch.setattr(answers, "plan", plan)
    ctx = SimpleNamespace(field_options={}, llm=None, profile={}, answer_cache={}, corrections={}, audit_rounds=0)
    t, qa = time.monotonic(), []
    runner._fill_step(page, Workday(), snap, {"id": "1", "company": "Acme", "resume": "SDE"}, ctx, None, qa)
    assert qa == [] and time.monotonic() - t < 3


def test_choices_drawn_anew_are_found_again(page, monkeypatch):
    """An employer draws its Yes / No again once the country is picked; the old ones were waited for 15 s."""
    radios = "<label><input type=radio name=r value=y>Yes</label><label><input type=radio name=r value=n>No</label>"
    page.set_content(f"<label>City*<input oninput=\"g.innerHTML = g.dataset.again\"></label><fieldset><legend>Worked here before?*</legend><div id=g></div></fieldset>")
    page.evaluate("(h) => { g.dataset.again = h; g.innerHTML = h }", radios)
    snap = forms.snapshot(page)
    monkeypatch.setattr(answers, "plan", lambda todo, *a, **k: answers.Plan(items=[answers.Item(f, "No" if f["kind"] == "radio" else "x", "fact") for f in todo]))
    ctx = SimpleNamespace(field_options={}, llm=None, profile={"resumes": {}}, answer_cache={}, corrections={}, audit_rounds=0)
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(Workday, "prepare", lambda self, *a, **k: False)
    t, qa = time.monotonic(), []
    runner._fill_step(page, Workday(), snap, {"id": "1", "company": "Acme", "resume": "SDE"}, ctx, None, qa)
    assert [(q["value"], q["error"]) for q in qa] == [("x", None), ("No", None)] and page.locator("[value=n]").is_checked()
    assert time.monotonic() - t < 5


@pytest.mark.parametrize("tells, race", [("No", "（网页上已经没有这一格，没填）"), ("Yes", "I choose not to disclose")])
def test_a_question_another_answer_puts_away_is_left(page, monkeypatch, tells, race):
    """An employer: "Do you choose to disclose? No" hides the race list; it was tried twice for 8 s, and stopped the form."""
    page.set_content("""<form><fieldset><legend>Do you choose to disclose?*</legend><label><input type=radio name=d value=Yes onclick="r.hidden=false">Yes</label>
      <label><input type=radio name=d value=No onclick="r.hidden=true">No</label></fieldset>
      <div id=r><label>Please self-classify your race:*<select id=s required><option value="">Select an option<option>Asian<option>I choose not to disclose</select></label></div></form>""")
    want = {"radio": tells, "select": "I choose not to disclose"}
    monkeypatch.setattr(answers, "plan", lambda todo, *a, **k: answers.Plan(items=[answers.Item(f, want[f["kind"]], "fact") for f in todo]))
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    ctx = SimpleNamespace(field_options={}, llm=None, profile={"resumes": {}}, answer_cache={}, corrections={}, audit_rounds=0)
    from jobagent.apply.adapters import Adapter
    t, qa = time.monotonic(), []
    runner._fill_step(page, Adapter(), forms.snapshot(page), {"id": "1", "company": "Acme", "resume": "SDE"}, ctx, None, qa)
    assert [(q["value"], q["error"]) for q in qa] == [(tells, None), (race, None)] and time.monotonic() - t < 8


@pytest.mark.parametrize("panel, toggle", [
    ("<div id=s hidden>", "<button type=button aria-controls=s aria-expanded=false>About you</button>"),
    ("<div id=s role=tabpanel hidden>", "<div role=tablist><button role=tab type=button>About you</button></div>"),
    ("<div id=s hidden=until-found>", "<h3>About you</h3>")])
def test_a_section_that_is_only_folded_up_still_wants_its_answers(page, monkeypatch, panel, toggle):
    """Its boxes are put away like a question that is not asked, but they go with the form, empty."""
    page.set_content(f"""<form>{toggle}{panel.replace(" hidden>", ">").replace(" hidden=until-found>", ">")}<label>First name*<input id=a required onchange="fold()"></label><label>Visa needed?*<input id=b required></label></div></form>
      <script>function fold() {{ s.setAttribute('hidden', '{"until-found" if "until" in panel else ""}') }}</script>""")
    monkeypatch.setattr(answers, "plan", lambda todo, *a, **k: answers.Plan(items=[answers.Item(f, "No", "fact") for f in todo]))
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(forms, "fill_field", lambda page, f, value, resolve: page.locator(f'[data-ja-id="{f["id"]}"]').fill(value, timeout=300) if page.locator(f'[data-ja-id="{f["id"]}"]').is_visible() else "看不见")
    ctx = SimpleNamespace(field_options={}, llm=None, profile={"resumes": {}}, answer_cache={}, corrections={}, audit_rounds=0)
    from jobagent.apply.adapters import Adapter
    snap = forms.snapshot(page)
    assert len(snap.fields) == 2
    page.evaluate("a.onchange = null; a.addEventListener('input', fold)")
    with pytest.raises(runner.Failed, match="Visa needed"):
        runner._fill_step(page, Adapter(), snap, {"id": "1", "company": "Acme", "resume": "SDE"}, ctx, None, [])


@pytest.mark.parametrize("own, slow", [("07/2026", False), ("", False), ("", True)])
def test_a_box_that_shows_above_does_not_get_the_answer_of_the_one_below(page, monkeypatch, own, slow):
    """"The first End date" was the school's when it was typed, and is a job's once that shows. At the end what was typed is looked for
    again by that count: the job's own date was taken for a changed one, and the school's was put over it. So is a box that did not
    take its answer at first (`slow`)."""
    put, tries = runner._put, []
    monkeypatch.setattr(runner, "_put", lambda page, f, it, *a: "点不开" if slow and it.value == "12/2027" and not tries and not tries.append(1) else put(page, f, it, *a))
    page.set_content(f"""<form><fieldset><legend>Is current position?*</legend><label><input type=radio name=c value=Yes>Yes</label>
      <label><input type=radio name=c value=No onclick="j.hidden = false">No</label></fieldset>
      <div id=j hidden><label>End date<input id=job value="{own}"></label></div><label>End date*<input id=school required></label></form>""")
    say = lambda f: "No" if f["kind"] == "radio" else "12/2027" if page.locator(f'[data-ja-id="{f["id"]}"]').get_attribute("id") == "school" else ""  # noqa: E731
    monkeypatch.setattr(answers, "plan", lambda todo, *a, **k: answers.Plan(items=[answers.Item(f, say(f), "fact") for f in todo if say(f)]))
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    ctx = SimpleNamespace(field_options={}, llm=None, profile={"resumes": {}}, answer_cache={}, corrections={}, audit_rounds=0)
    from jobagent.apply.adapters import Adapter
    runner._fill_step(page, Adapter(), forms.snapshot(page), {"id": "1", "company": "Acme", "resume": "SDE"}, ctx, None, [])
    assert page.evaluate("[job.value, school.value]") == [own, "12/2027"]


def test_every_kind_of_field_is_found_on_the_page(page):
    page.set_content("""<fieldset><legend>Are you 18?*</legend><label><input type=radio name=r>Yes</label><label><input type=radio name=r>No</label></fieldset>
      <fieldset><legend>Races</legend><label><input type=checkbox name=k>A</label><label><input type=checkbox name=k>B</label></fieldset>
      <div><input type=checkbox id=ag name=agree><label for=ag>I agree to the terms</label></div><label>City<input></label><label>Essay<textarea></textarea></label><label>State<select><option>MO</option></select></label>
      <label>Resume<input type=file></label><div data-automation-id="formField-from"><label>From</label><div data-automation-id="dateInputWrapper">
      <input data-automation-id="dateSectionMonth-input" size=2>/<input data-automation-id="dateSectionYear-input" size=4></div></div>""")
    fs = forms.snapshot(page).fields
    assert {f["kind"] for f in fs} >= {"radio", "checkbox", "checkbox_single", "text", "textarea", "select", "file", "date_parts"}
    assert [f["label"] for f in fs if not forms.all_there(page, f)] == []


def test_the_next_page_is_read_once_all_of_it_is_there(page):
    page.set_content("""<div data-automation-id=applyFlowPage><button>Save and Continue</button></div><script>
      const add = (n) => { const l = document.createElement('label'); l.innerHTML = 'Q' + n + '<input>'; document.querySelector('div').append(l) };
      setTimeout(() => add(1), 700); setTimeout(() => add(2), 1000)</script>""")
    t = time.monotonic()
    runner._until_form(page, Workday(), 5000)
    assert time.monotonic() - t < 3 and len(forms.snapshot(page).fields) == 2


# ---------------------------------------------------------------- answers kept between jobs

def version(monkeypatch, label, rules=(), profile=None, day="2026-12-24"):
    from datetime import date
    monkeypatch.setattr(answers, "extra_answers", lambda: list(rules))
    monkeypatch.setattr(answers, "today", lambda: date.fromisoformat(day))
    f = {"id": "a", "kind": "radio", "label": label, "options": ["Yes", "No"]}
    p = profile or config.profile()
    return answers._shared_version(f, p, str(config.ROOT / p["resumes"]["SDE"]["pdf"]), "SDE")


def test_an_answer_is_kept_until_something_about_it_changes(monkeypatch):
    p, q = config.profile(), "Will you require sponsorship?"
    kept = version(monkeypatch, q)
    assert version(monkeypatch, q, [("driver.?s licen[sc]e", "Yes")]) == kept      # a rule about something else
    assert version(monkeypatch, q, day="2026-12-25") == kept
    assert version(monkeypatch, q, [("sponsorship", "Yes")]) != kept
    assert version(monkeypatch, q, profile={**p, "work_authorization": {**p["work_authorization"], "requires_sponsorship_now_or_future": "changed"}}) != kept


def test_an_answer_about_today_is_worked_out_every_day(monkeypatch):
    q = "Have you applied here within the past 12 months?"
    assert version(monkeypatch, q) != version(monkeypatch, q, day="2026-12-25")


def test_the_company_site_is_looked_for_once():
    """An employer's "How Did You Hear" was searched ten times, 24 s, before "Corporate Website" was found."""
    names = ["Social Media", "Internet", "Company Website", "Career Site", "Corporate Website"]
    picks = forms._searched_together([(v, lambda texts, v=v: v if v in texts else None) for v in names])
    assert [v for v, _ in picks] == ["Social Media", "Internet", "Website", "Career"]
    assert picks[2][1](["Corporate Website", "Other Website"]) == "Corporate Website"
    assert picks[2][1](["Corporate Website", "Company Website"]) == "Company Website" and picks[2][1](["Career Site"]) is None


def test_the_choices_of_an_unanswered_question_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "CHOICES", tmp_path / "c.json")
    runner.note_choices(["Your eligibility?"], [{"label": "Your  eligibility?", "options": ["A", "B"]}, {"label": "Name"}])
    runner.note_choices(["Your eligibility?", "Shift?"], [{"label": "Your eligibility?", "options": ["A", "B"]}, {"label": "Shift?", "options": ["Day"]}])
    assert json.loads((tmp_path / "c.json").read_text()) == {"your eligibility?": ["A", "B"], "shift?": ["Day"]}
    assert not list(tmp_path.glob("*.new"))
    runner.note_choices(["Night?（选项：Yes / No / Maybe）"], [{"label": "Night?", "options": ["Yes", "No", "Maybe"]}])
    assert json.loads((tmp_path / "c.json").read_text())["night?"] == ["Yes", "No", "Maybe"]
    # a question about the source brings its list along in the text: it was never matched to its box, so nothing was kept (BMO, GE Vernova)
    runner.note_choices(["How Did You Hear About Us?（没有你指定的来源，列表只有：Select One、Agency、Current Employee）"],
                        [{"label": "How Did You Hear About Us?", "options": ["Select One", "Agency", "Current Employee"]}])
    assert json.loads((tmp_path / "c.json").read_text())["how did you hear about us?"] == ["Select One", "Agency", "Current Employee"]


NESTED = ("const lists = {'Career Fair': null, 'Job Board': ['Monster', 'Craigslist'], 'Former Associate': null};"
          "const first = () => { show(Object.keys(lists)); for (const d of pop.children) { const l = lists[d.innerText]; if (l) d.onclick = (e) => { e.stopPropagation(); show(l); }; } };"
          "q.onclick = first;")


def test_the_real_sources_are_kept_when_none_may_be_picked(page, monkeypatch):
    """700 letters of the names we look for stood in the reason, and its real sources behind them."""
    monkeypatch.setattr(config, "heard_options", lambda company="": ["Social Media", "Other", "Company Website"])
    page.set_content(PROMPT % ("How Did You Hear About Us?", NESTED))
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "combobox")
    err = forms._fill_prompt(page, f, "Social Media")
    assert f["offered"] == ["Career Fair", "Job Board：Monster", "Job Board：Craigslist", "Former Associate"] and pills(page) == []
    assert err == "列表里没有你指定的选项（看到的选项：Career Fair、Former Associate、Monster、Craigslist）"


def test_a_source_that_stops_the_job_leaves_its_list_behind(page, tmp_path, monkeypatch):
    """The step itself: the box is tried twice, then the job stops, and what the page offers is on file under the question."""
    monkeypatch.setattr(runner, "CHOICES", tmp_path / "c.json")
    f = {"id": "h", "kind": "combobox", "label": "How Did You Hear About Us?", "required": True, "options": [], "value": ""}
    other = {"id": "s", "kind": "combobox", "label": "Shift", "required": True, "options": ["Day"], "value": ""}
    snap = SimpleNamespace(fields=[f, other], errors=[], uploads=[], has_captcha=False)
    monkeypatch.setattr(forms, "snapshot", lambda *a, **k: snap)
    for name in ("load_dropdown_options", "close_list"):
        monkeypatch.setattr(forms, name, lambda *a, **k: None)
    for name, says in (("page_signature", "x"), ("all_there", True), ("is_locked", False)):
        monkeypatch.setattr(forms, name, lambda *a, says=says: says)
    monkeypatch.setattr(runner, "_called_empty", lambda s: [])
    monkeypatch.setattr(answers, "plan", lambda fields, *a, **k: answers.Plan(items=[answers.Item(x, "Night", "fact") for x in fields]))

    def put(page, box, it, ctx, row):
        box["offered"] = ["Career Fair", "Former Associate"] if box is f else None
        return "列表里没有你指定的选项（看到的选项：…）"
    monkeypatch.setattr(runner, "_put", put)
    ctx = runner.ApplyContext.__new__(runner.ApplyContext)
    ctx.__dict__.update(profile={}, llm=None, answer_cache={}, field_options={}, posting="", letter_sent=None, letter=None, seen=[], corrections={})
    adapter = SimpleNamespace(root="body", prepare=lambda *a: False, relevant=lambda f: True, filled=lambda f: False, clear_way=lambda *a: None,
                              leave_out_school=lambda *a: 0, more_files=lambda p: None, resume_read=lambda *a: None)
    with pytest.raises(runner.Failed, match="How Did You Hear"):
        runner._fill_step(page, adapter, snap, {"company": "Elm", "title": "T"}, ctx, tmp_path / "r.pdf", [])
    assert json.loads((tmp_path / "c.json").read_text()) == {"how did you hear about us?": ["Career Fair", "Former Associate"]}


def test_the_source_above_an_unanswerable_follow_up_is_kept_too():
    """"Details" under "Social Media" are Facebook, Twitter and a recruiter's InMail."""
    fields = [{"label": "Name"}, {"label": "How did you hear about this position?", "options": []}, {"label": "Details", "options": ["Facebook", "Twitter"]}, {"label": "Gender"}]
    ctx = SimpleNamespace(field_options={("How did you hear about this position?", 0): ["Career Fair", "Job Board", "Social Media"]})
    asked = ["Details（选项：Direct - LinkedIn Inmail / Facebook / Twitter）"]
    assert runner._source_above(asked, fields, ctx) == [{"label": "How did you hear about this position?", "options": ["Career Fair", "Job Board", "Social Media"]}]
    assert runner._source_above(["Gender"], fields, ctx) == [] == runner._source_above(["Name"], fields, ctx)


def test_a_pick_that_is_there_already_is_left_alone(monkeypatch):
    asked = []
    monkeypatch.setattr(forms, "_pill_texts", lambda *a: ["United States of America (+1)"])
    monkeypatch.setattr(forms, "_fill_prompt_once", lambda page, f, v, *a: asked.append(v))
    monkeypatch.setattr(forms, "_clear_pills", lambda *a: asked.append("cleared"))
    f = {"id": "f1", "label": "Country Phone Code"}
    assert forms._fill_prompt(None, f, "United States") is None and asked == []
    forms._fill_prompt(None, f, "Canada")
    assert asked == ["cleared", "Canada"]


def test_a_work_permit_the_applicant_does_not_hold_is_never_claimed():
    """An employer's "employment eligibility" list: one run of two picked the permit for an F-1 student without one."""
    prof = copy.deepcopy(config.profile())
    prof["work_authorization"].pop("holds_work_permit", None)
    f = {"label": "Please select the appropriate option describing your employment eligibility.", "kind": "combobox"}
    for claim in ("I have an active temporary work permit.", "Employment Authorization Document (EAD)", "I hold a valid work visa"):
        assert answers._sensitive_conflict(f, claim, prof), claim
    for fine in ("I do not have a work permit", "I will require a work visa", "F-1 student visa (CPT/OPT work permit)", "Other"):
        assert not answers._sensitive_conflict(f, fine, prof), fine
    prof["work_authorization"]["holds_work_permit"] = True
    assert not answers._sensitive_conflict(f, "I have an active temporary work permit.", prof)


def test_a_page_that_never_answers_is_ended_and_the_next_one_works(tmp_path, monkeypatch):
    """An employer's page ran its own script without end after Next; the program waited for it for good."""
    from concurrent.futures import ThreadPoolExecutor

    from jobagent.apply import browser
    monkeypatch.setattr(browser, "STUCK_SECONDS", 3)
    monkeypatch.setattr(browser, "LOOK_SECONDS", 0.5)

    def visit() -> tuple[float, list[str], str]:
        errors = []
        with browser.BrowserSession(tmp_path / "profile") as session:
            page, t = session.new_page(), time.monotonic()
            page.set_content("<p>form</p>")
            for js in ("() => { while (true) {} }", "1"):
                try:
                    page.evaluate(js)
                except PlaywrightError as e:
                    errors.append(str(e))
            took = time.monotonic() - t
            page.close()
            page = session.new_page()
            page.set_content("<p>next</p>")
            return took, errors, page.inner_text("p")

    with ThreadPoolExecutor(1) as pool:  # a worker thread, as in a real run
        took, errors, text = pool.submit(visit).result(timeout=60)
    assert took < 20 and len(errors) == 2 and all("crash" in e.lower() for e in errors) and text == "next"


def test_a_skill_two_employers_do_not_list_is_not_looked_for_again(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    forms.note_skills("a.wd12.example", ["Python (Programming Language)"], ["Wind", "Impala"])
    assert forms.skills_not_listed() == set()  # one employer may have had a bad moment
    forms.note_skills("a.wd12.example", [], ["Wind"])
    assert forms.skills_not_listed() == set()
    forms.note_skills("b.wd12.example", ["Impala"], ["Wind"])
    assert forms.skills_not_listed() == {"wind"}
    forms.note_skills("c.wd12.example", ["Wind"], [])
    assert forms.skills_not_listed() == set()


def fill_step(page, monkeypatch, values):
    """One step filled as in a real run, read again as often as the page asks for it."""
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(Workday, "prepare", lambda self, *a, **k: False)
    monkeypatch.setattr(answers, "plan", lambda todo, *a, **k: answers.Plan(
        items=[answers.Item(f, values[f["label"]], "fact") for f in todo if f["label"] in values]))
    ctx = SimpleNamespace(field_options={}, llm=None, profile={"resumes": {}}, answer_cache={}, corrections={}, audit_rounds=0)
    qa = []
    for _ in range(4):
        if not runner._fill_step(page, Workday(), forms.snapshot(page), {"id": "1", "company": "Acme", "resume": "SDE"}, ctx, None, qa):
            return qa
    raise AssertionError("read again and again")


@pytest.mark.parametrize("again", [["No", "Yes"], ["Prefer not to say", "Yes", "No"]])
def test_choices_drawn_in_another_order_are_still_answered_right(page, monkeypatch, again):
    """The record said No to "Do you need sponsorship?" and Yes was ticked: found on a made-up page before it was used."""
    page.set_content("""<label>Country*<input oninput='g.innerHTML = r(%s)'></label><fieldset><legend>Do you need sponsorship?*</legend><div id=g></div></fieldset>
      <script>const r = (o) => o.map((t) => `<label><input type=radio name=r value="${t}">${t}</label>`).join(''); g.innerHTML = r(['Yes', 'No'])</script>""" % json.dumps(again))
    qa = fill_step(page, monkeypatch, {"Country": "x", "Do you need sponsorship?": "No"})
    assert page.evaluate("document.querySelector('input[name=r]:checked')?.value") == "No" and not any(q["error"] for q in qa)


def test_a_box_drawn_anew_with_the_sites_own_guess_is_filled_again(page, monkeypatch):
    page.set_content("""<div id=s></div><script>const draw = (v) => { s.innerHTML = `<label>City*<input id=c value="${v}"></label><label>Zip*<input id=z></label>` };
      draw(''); s.addEventListener('change', (e) => { if (e.target.id === 'z' && !window.once) { window.once = 1; const z = e.target.value; setTimeout(() => { draw('Parsed'); document.getElementById('z').value = z }, 300) } })</script>""")
    fill_step(page, monkeypatch, {"City": "St. Louis", "Zip": "63101"})
    page.wait_for_timeout(500)
    assert page.input_value("#c") == "St. Louis"


@pytest.mark.parametrize("ms", [300, 900])
def test_the_list_of_the_question_before_is_not_clicked(page, ms):
    page.set_content("""<label for=a1>Authorized to work?*</label><button id=a1 aria-haspopup=listbox>Select One</button><label for=a2>Need sponsorship?*</label><button id=a2 aria-haspopup=listbox>Select One</button><div id=pops></div><script>
      for (const b of [a1, a2]) b.onclick = () => { const l = document.createElement('div'); for (const t of ['Yes','No']) { const d = document.createElement('div'); d.setAttribute('role','option'); d.innerText = t;
        d.onclick = () => { b.innerText = t; setTimeout(() => l.remove(), %d) }; l.append(d) } pops.append(l) };
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape') pops.innerHTML = '' })</script>""" % ms)
    fs = [f for f in forms.snapshot(page).fields if f["kind"] == "combobox"]
    for f, v in zip(fs, ("Yes", "No")):
        f["options"], f["option_count"] = ["Yes", "No"], 2
        assert forms.fill_field(page, f, v, lambda v: None) is None
    assert [page.locator(b).inner_text() for b in ("#a1", "#a2")] == ["Yes", "No"]


@pytest.mark.parametrize("draw", [400, 1000])
def test_hits_drawn_a_while_after_the_answer_are_seen(page, draw):
    script = "q.onkeydown = (e) => { if (e.key === 'Enter') { const v = q.value; fetch('/200').then(() => setTimeout(() => show([v]), %d)) } };" % draw
    assert fill(page, "Type to Add Skills", script, "Python, SQL")[0] is None and pills(page) == ["Python", "SQL"]


def test_the_exact_hit_is_clicked_though_others_are_drawn_above_it(page):
    script = "q.onkeydown = (e) => { if (e.key === 'Enter' && q.value) { show(['Finance']); let n = 0; const t = setInterval(() => {" \
             " if (++n > 20 || !pop.firstChild) return clearInterval(t); const d = document.createElement('div'); d.innerText = 'Finance and Law ' + n; d.onclick = () => { pick(d.innerText); pop.innerHTML = '' };" \
             " d.setAttribute('data-automation-id', 'promptOption'); pop.prepend(d); }, 10); } };"
    assert fill(page, "Field of Study", script, "Finance")[0] is None and pills(page) == ["Finance"]  # "Finance and Law 1" was


SOURCES = """const LISTS = %s, SLOW = %d; let typed = 0;
const open = (t) => t in LISTS ? setTimeout(() => { show(LISTS[t]); rewire(); }, SLOW) : pick(t);
const rewire = () => { for (const d of pop.children) d.onclick = () => open(d.innerText); };
q.onclick = () => setTimeout(() => { show(LISTS['']); rewire(); }, SLOW);
q.addEventListener('keydown', (e) => { if (e.key === 'Enter') { window.typed = ++typed; setTimeout(() => show(['No Items.']), SLOW); } });"""


@pytest.mark.parametrize("lists, want, most", [
    # 254 s, and "Career Website" wasn't taken
    ({"": ["Employee Referral", "Online / Website", "Social Media", "Other"], "Online / Website": ["Career Website", "LinkedIn", "Indeed"],
      "Social Media": ["Facebook", "Instagram"], "Other": ["Billboards", "Radio", "Spotify"], "Employee Referral": ["Employee"]}, "Career Website", 14),
    # the applicant's order holds across the lists: "Other" stands before the company's own site
    ({"": ["Website", "Job Board"], "Website": ["Company Website"], "Job Board": ["Indeed", "Other"]}, "Other", 14),
    ({"": ["Agency", "LinkedIn", "Other"]}, "Other", 6),
    ({"": ["Online", "Job Fair or Other Event"], "Online": ["Company Website (Indeed)", "NVIDIA.COM"], "Job Fair or Other Event": ["Other"]}, "NVIDIA.COM", 14),
    # nothing allowed: said so in time for the rest of the form, with what the lists hold
    ({"": ["Agency", "Social Media"], "Social Media": ["Facebook", "TikTok"]}, None, 25),
])
def test_the_source_list_is_read_before_anything_is_searched(page, monkeypatch, lists, want, most):
    allowed = ["Social Media", "Other", "Job Board", "Internet", "Company Website", "Company Career Site", "Careers Page", "Career Website", "Online", "Web Search", "NVIDIA.com", "NVIDIA Website"]
    monkeypatch.setattr(config, "heard_options", lambda *a: allowed)
    err, took = fill(page, "How Did You Hear About Us?*", SOURCES % (json.dumps(lists), 250), "Social Media")
    assert pills(page) == ([want] if want else []) and (err is None) == bool(want) and took < most
    assert want is None or not page.evaluate("window.typed")
    assert want or "Facebook、TikTok" in err


def test_plain_business_is_not_a_longer_name_that_starts_with_it():
    """"Business" took a marketing major; putting it right later cost the second school."""
    long = "Business and Personal/Financial Services Marketing Operations"
    assert forms.strict_option("Business", ["Agricultural Business", long]) is None
    assert forms.strict_option("Business", [long, "Business/Commerce, General"]) == "Business/Commerce, General"
    assert forms.strict_option("Business", [long, "Business and Management"]) == "Business and Management"


def test_a_day_first_date_written_the_pages_own_way_is_read():
    assert forms.date_parts("25/12/2026", "DD/MM/YYYY") == ["25", "12", "2026"] == forms.date_parts("2026-12-25", "DD/MM/YYYY")
    assert forms.date_parts("12/25/2026", "DD/MM/YYYY") == ["25", "12", "2026"]
    assert forms.date_parts("25/12/2026", "MM/DD/YYYY") is None


@pytest.mark.parametrize("shows,reads", [("Chooses not to disclose their gender identity", "Chooses not to disclose their gender identity"), ("Choose One", ""), ("Select One", ""),
                                         ("Select...", ""), ("SelectOne", ""), ("Selection required", ""), ("Selected by a recruiter", "Selected by a recruiter")])
def test_an_answer_that_begins_like_an_empty_list(page, shows, reads):
    """"Chooses not to disclose ..." was on the page and passed for "Choose", so two applications were not sent."""
    page.set_content(f"<label for=b>Sex/Gender*</label><button id=b aria-haspopup=listbox>{shows}</button><label for=s>Sex</label><select id=s><option value=1>{shows}</option></select>")
    assert [f["value"] for f in forms.snapshot(page).fields if f["label"].startswith("Sex")] == [reads, reads]
@pytest.mark.parametrize("options, want", [
    (["Business and Social Skills", "Finance"], None), (["Business and Tourism"], None), (["Business - Airline Transport"], None), (["Business (Airline)"], None), (["Business Education"], None),
    (["Business and Tourism", "Business"], "Business"), (["Business/Commerce, General"], "Business/Commerce, General"), (["Business and Management"], "Business and Management"),
    (["Business, Management, Marketing, and Related Support Services"], "Business, Management, Marketing, and Related Support Services"), (["Business - General"], "Business - General"),
    (["Business - Accounting", "Business - Finance"], "Business - Finance"), (["Business, Tourism", "Finance"], None), (["Business and Administration"], None),
    (["Business and Data Analytics"], "Business and Data Analytics"), (["Business (Undeclared)"], "Business (Undeclared)")])
def test_a_subject_of_its_own_is_not_plain_business(options, want):
    """An employer, Heidelberg, an employer: the check before Submit turned all three down."""
    assert forms.strict_major("Business", options) == want


def test_without_plain_business_the_next_on_the_list_is_finance(monkeypatch):
    monkeypatch.setattr(forms.config, "major_alternatives", lambda v: ["Business", "Finance"])
    f = {"label": "Field of Study", "kind": "combobox"}
    assert forms.major_pick(f, "Business Analytics", ["Business and Social Skills", "Finance"]) == (True, "Finance")
    assert forms.major_pick(f, "Business Analytics", ["Business and Social Skills", "Business Analytics", "Finance"]) == (True, "Business Analytics")
