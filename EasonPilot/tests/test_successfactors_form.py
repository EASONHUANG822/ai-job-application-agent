"""SuccessFactors' application form (ats_successfactors_form.py): a small copy of its two layouts, as seen at an employer with a fictional applicant. Nothing goes online."""
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import resume
from jobagent.apply import ats_successfactors as sf
from jobagent.apply import ats_successfactors_form as sf_form
from jobagent.apply import adapters, answers, audit, forms, resume_fill, runner
from jobagent.apply.adapters import Blocked, Failed
from jobagent.apply.ats_successfactors import SuccessFactors

DATA = {"experience": [{"company": "Acme", "title": "Data Intern", "location": "Austin, TX", "start": "2026-04", "end": "2026-07", "bullets": ["Built a map.", "Ran a shop."]},
                       {"company": "Globex", "title": "Analyst Intern", "location": "Austin, TX", "start": "2024-06", "end": "2024-09", "bullets": ["Read reports."]}],
        "education": [{"school": "State University", "degree": "M.S.", "level": "master", "field": "Statistics", "start": "2026-08", "end": "2099-12"},
                      {"school": "City College", "degree": "B.S.", "level": "bachelor", "field": "Mathematics", "start": "2020-09", "end": "2024-06"}]}

# the page's own script: it draws the form anew, with other ids, after every upload, and adds what it read from the resume
LONG = r"""<title>Career Opportunities: Intern (1)</title><style>.shut{display:none} .displayNone{display:none}</style>
<div class=rcmUserLangDropDown><a role=combobox aria-haspopup=true id=lang aria-label="English US">English US</a></div>
<div id=rcmJobApplicationCtr></div><div id=pop></div><script>
let n = 30, file = '', rows = {work: [], edu: []}, shown = {docs: true}, said = {}, sent = 0, picked = {};
customElements.define('ui5-date-picker-test', class extends HTMLElement { connectedCallback() { const r = this.attachShadow({mode: 'open'});
  r.innerHTML = '<input>'; const i = r.querySelector('input'); i.value = this.getAttribute('value') || ''; this.value = i.value;
  i.onchange = () => { this.value = /^\d\d\/\d\d\/\d{4}$/.test(i.value) ? i.value : ''; }; } });
const id = () => ++n + ':';
const box = (label, name, value = '', req = true, more = '') => { const i = id(), l = id();
  return `<div class=RCMFormField><label id="${l}" for="${i}_txtFld" class=rcmFormFieldLabel>${req ? '<span class=requiredField>*</span>' : ''}&nbsp;${label}</label>
    <input id="${i}_txtFld" name=${name} type=text value="${value}" aria-required=${req} ${more}><div role=alert class="rcmValidationMsgArea displayNone"></div></div>`; };
const pick = (label, options, req = true, off = '') => { const i = id();
  return `<div class=RCMFormField><label for="${i}_input" class=rcmFormFieldLabel>${req ? '<span class=requiredField>*</span>' : ''}&nbsp;${label}</label>
    <input id="${i}_input" class=rcmpaginatedselectinput role=combobox aria-required=${req} aria-label="${label}" placeholder="No Selection" ${off} value="${picked[label] || ''}" onclick="drop(this, ${JSON.stringify(options).replaceAll('"', '&quot;')})"></div>`; };
const day = (label, value, req) => `<div class=RCMFormField><label class=rcmFormFieldLabel>${req ? '*' : ''} ${label}</label><div class=datePicker><div>
  <ui5-date-picker-test style="display:inline-block" title="${label}" format-pattern="MM/dd/yyyy" value="${value}" ${req ? 'required' : ''}></ui5-date-picker-test></div></div></div>`;
const radio = (label, options, on = '') => { const g = id(), l = id();
  return `<div class=RCMFormField><label id="${l}" for="${g}" class=rcmFormFieldLabel><span class=requiredField>*</span> ${label}</label><div id="${g}" class=radioGroup role=radiogroup aria-labelledby="${l}">` +
    options.map((o) => { const r = id(); return `<span><span id="${r}_anchor" role=radio aria-checked=${o === on} aria-labelledby="${r}_l" tabindex=0
      onclick="this.closest('.radioGroup').querySelectorAll('[role=radio]').forEach((x) => x.setAttribute('aria-checked', x === this))">(o)</span><label id="${r}_l">${o}</label></span>`; }).join('') + '</div></div>'; };
const tile = (label, name) => { const l = id(), w = id(); return `<div><label id="${l}">${label}</label><div id="${w}_attachWrapper" class=attachWrapper>
  <span id="${w}_attachDownloadLabelLink">${name}</span><span role=button aria-labelledby="${l} x" class="${name ? 'removeAttachments' : 'addAttachments'}" onclick="${name ? 'ask()' : `up(${label === 'Resume / CV'})`}">+</span>
  <div id="${w}_validationMsg" class=displayNone></div></div></div>`; };
const section = (key, name, inside) => { const i = id(); return `<div id="${i}section" class=rcmFormSection><h2 class=rcmFormSectionTitle><button type=button class=rcmFormSectionTopBar aria-expanded=${!!shown[key]}
  onclick="shown['${key}'] = !shown['${key}']; draw()"><span id="${i}_x" aria-hidden=true>v</span><span>${name}</span><span class=hidden></span></button></h2><div class="${shown[key] ? '' : 'shut'}">${inside}</div></div>`; };
const row = (k, i, inside) => { const r = id(); return `<div><span id="${r}_rowNum">Row number ${i + 1}</span><div id="${r}_sectionComponent" class=rcmSectionComponent>${inside}</div>
  <div title="Delete Row" role=button onclick="rows['${k}'].splice(${i}, 1); draw()">Remove</div></div>`; };
function drop(el, options) { const p = document.getElementById('pop'); p.innerHTML = ''; setTimeout(() => { p.innerHTML = '<ul role=listbox>' + ['No Selection', ...options].map((o) => `<li role=option>${o}</li>`).join('') + '</ul>';
  p.querySelectorAll('li').forEach((li) => li.onclick = () => { el.value = li.innerText; picked[el.getAttribute('aria-label')] = el.value; p.innerHTML = '';
    const s = document.querySelector('[aria-label="State"]'); if (s && el.getAttribute('aria-label') === 'Country') s.disabled = false; }); }, 900); }
function up(resume) { document.getElementById('pop').innerHTML = '<div role=dialog><input type=file name=fileData1></div>'; document.querySelector('#pop input').onchange = (e) => {
  const name = e.target.files[0].name; document.getElementById('pop').innerHTML = ''; if (!resume) return; file = name;
  setTimeout(() => { rows = {work: [['Data Intern', 'ACME; Springfield', '04/01/2026', '07/31/2026'], ['x', 'y', '', ''], ['made up', 'nobody', '', '']], edu: [['STATE UNIVERSITY, Austin; CITY COLLEGE']]}; draw(); }, 700); }; }
function ask() { document.getElementById('pop').innerHTML = '<div role=dialog>Are you sure you want to delete this file?<button>Cancel</button><button onclick="file = \'\'; document.getElementById(\'pop\').innerHTML = \'\'; draw()">OK</button></div>'; }
function number(el) { const m = el.parentElement.querySelector('.rcmValidationMsgArea'), bad = el.value && !/^\d+$/.test(el.value); m.innerText = bad ? 'Invalid number.' : ''; m.classList.toggle('displayNone', !bad); }
function draw() { document.getElementById('rcmJobApplicationCtr').innerHTML = 'Thank you for your interest in this position.' + (window.noAll ? '' : `<a role=button id="30:_expandAllSections" onclick="for (const k of ['docs','me','work','edu','job']) shown[k] = true; draw()">Expand all sections</a>`) +
  section('docs', 'My Documents', tile('Resume / CV', file) + tile('Cover Letter', '')) +
  section('me', 'Profile Information', box('First Name:', 'firstName', 'Alex') + pick('Country', ['Canada', 'United States']) + pick('State', ['Missouri', 'Texas'], true, 'disabled') + box('Salary', 'sal', '', false, 'onblur="number(this)"')) +
  section('work', 'Previous Employment', rows.work.map((w, i) => row('work', i, day('Start Date', w[2] || '', true) + day('End Date', w[3] || '', false) + box('Job Title', 'VFLD3', w[0] || '') + box('Company', 'VFLD1', w[1] || '') + box('Summary of Work Performed', 'VFLD2', '', false))).join('') +
    '<div class=addRowButton role=button onclick="rows.work.push([]); draw()">Add</div>') +
  section('edu', 'Formal Education', rows.edu.map((e, i) => row('edu', i, day('From Date', '', false) + day('End Date', '', false) + pick('Type', ['Bachelors', 'Masters']) + box('Subject', 'VFLD2', e[0] ? 'M.S.; B.S.' : '') + box('School Name', 'VFLD1', e[0] || '') +
    pick('Result', ['Did Not Complete', 'Graduated', 'In Progress']))).join('') + '<div class=addRowButton role=button onclick="rows.edu.push([]); draw()">Add</div>') +
  section('job', 'Job-Specific Information', radio('Gender:', ['No Selection', 'Female', 'Male'], 'No Selection') + radio('Are you enrolled?', ['Yes', 'No'])) +
  `<span role=button id="259:_saveBtn">Save</span><span role=button id="259:_submitBtn" onclick="sent++">Apply</span>`; }
draw();</script>"""

SHORT = """<title>Career Opportunities: Intern (2)</title><form><div class=rcmUserLangDropDown><a role=combobox title=Language aria-label="English US">English US</a></div>
<label for=p>Mobile Phone:*</label><input id=p>
<div><div id="44:_groupLabel">Gender:</div><ul role=radiogroup aria-labelledby="44:_groupLabel"><li><input type=radio id=g0 name=g checked><label for=g0>No Selection</label></li><li><input type=radio id=g1 name=g><label for=g1>Female</label></li></ul></div>
<fieldset role=radiogroup aria-required=true><legend>Are you authorized to work in the US?</legend><div><input type=radio id=y name=q><label for=y>Yes</label></div><div><input type=radio id=o name=q><label for=o>No</label></div></fieldset>
<button type=button id=viewProfile>View Profile</button><button type=button id=fbqa_apply>Apply</button></form>"""


@pytest.fixture
def form(monkeypatch, tmp_path):
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    pdf = tmp_path / "Resume_Alex.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    ctx = SimpleNamespace(resume_pdf=pdf, row={"id": "1", "company": "Acme", "resume": "X"}, qa=[], dialog_upload=False)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.route("**/*", lambda r: r.abort())
        yield page, ctx, SuccessFactors()
        browser.close()


def read(page, a):
    return {f["label"]: f for f in forms.snapshot(page, a.root).fields if a.relevant(f)}


def test_long_form_is_opened_uploaded_and_filled_with_the_resume_s_own_words(form):
    page, ctx, a = form
    page.set_content(LONG)
    seen = read(page, a)
    assert set(seen) == {"Resume / CV", "Cover Letter"}, "the other sections are folded, the language list is not a question"
    assert a.prepare(page, ctx)
    seen = read(page, a)
    assert seen["Resume / CV"]["value"] == "Resume_Alex.pdf" and not seen["Cover Letter"]["value"]
    assert [sum(k.startswith(s) and k.endswith(t) for k in seen) for s, t in (("Work", "Company"), ("Education", "School Name"))] == [2, 2]
    # nothing the site made up is left to be taken for an answer
    assert not seen["Work Experience 1 — Company"]["value"] and not seen["Education 1 — School Name"]["value"]
    assert seen["Education 1 — From"]["format"] == "MM/DD/YYYY" and seen["Are you enrolled?"]["required"] and not seen["Gender:"]["value"]
    assert seen["Gender:"]["options"] == ["Female", "Male"]
    assert not a.prepare(page, ctx), "the resume goes up once"

    fields = list(seen.values())
    forms.load_dropdown_options(page, fields)
    assert seen["Education 1 — Result"]["options"] == ["Did Not Complete", "Graduated", "In Progress"]  # not "No Selection"
    want = {**{f["id"]: v for f in fields for v in [resume_fill.resolve(fields, DATA).get(f["id"])] if v not in (None, "")},
            seen["Are you enrolled?"]["id"]: "Yes", seen["Country"]["id"]: "United States", seen["Salary"]["id"]: "Negotiable"}
    for f in fields:
        if f["id"] in want and f["kind"] != "file":
            assert forms.fill_field(page, f, want[f["id"]], lambda v: None) is None, f["label"]
    now = {k: f["value"] for k, f in read(page, a).items()}
    assert "State" in now, "it opens once the country is chosen"
    assert (now["Work Experience 1 — Company"], now["Work Experience 1 — Start Date"], now["Work Experience 1 — End Date"]) == ("Acme", "04/01/2026", "07/31/2026")
    assert now["Work Experience 1 — Description"] == "• Built a map. • Ran a shop."
    assert [now[f"Education 1 — {k}"] for k in ("School Name", "Field of Study", "Degree", "Result", "From", "End Date")] == \
        ["State University", "Statistics", "Masters", "In Progress", "08/01/2026", "12/31/2099"]
    assert [now[f"Education 2 — {k}"] for k in ("School Name", "Degree", "Result")] == ["City College", "Bachelors", "Graduated"]
    assert now["Are you enrolled?"] == ["Yes"] and now["Gender:"] == []

    ctx.qa.append({"label": "Salary", "nth": 0, "value": "Negotiable", "basis": "fact"})
    assert a.check(page, forms.snapshot(page, a.root), ctx) == []
    assert read(page, a)["Salary"]["value"] == "" and "Invalid number" in ctx.qa[-1]["basis"], "a number box it doesn't need is left out"
    assert page.evaluate("sent") == 0


# "Work Experience with Precision / Grey Wolf or Affiliates" stands before "Previous Employment"
TWO_LISTS = LONG.replace("section('work', 'Previous Employment'", """section('here', HERE, rows.here.map((w, i) => row('here', i, box('Position Title', 'VFLD1') + box('Department/Rig', 'VFLD2'))).join('') +
    '<div class=addRowButton role=button onclick="rows.here.push([]); draw()">Add</div>') + section('work', LIST""") \
    .replace("let n = 30,", "let HERE = 'Work Experience with Acme / Zenith or Affiliates', LIST = 'Previous Employment', n = 30,") \
    .replace("rows = {work: [], edu: []}", "rows = {here: [[], []], work: [], edu: []}").replace("rows = {work: [['Data", "rows = {here: rows.here, work: [['Data") \
    .replace("'me','work'", "'me','here','work'")


def jobs(page):
    return page.evaluate("[rows.here.length, rows.work.length, rows.edu.length]")


def test_jobs_go_into_the_list_for_other_employers(form):
    page, ctx, a = form
    ctx.row["company"] = "Zenith Corporation"
    page.set_content(TWO_LISTS.replace("Acme / Zenith", "Zenith / Acme"))
    assert a.prepare(page, ctx) and jobs(page) == [0, 2, 2]
    seen = read(page, a)
    assert "Work Experience 2 — Company" in seen and not any("Rig" in label for label in seen)
    assert not a.prepare(page, ctx) and not [e for e in a.check(page, forms.snapshot(page, a.root), ctx) if "行" in e]


def test_the_only_list_is_filled_even_when_it_names_the_employer(form):
    page, ctx, a = form
    ctx.row["company"] = "Zenith"
    page.set_content(LONG.replace("'Previous Employment'", "'Zenith Work Experience'"))
    assert a.prepare(page, ctx) and page.evaluate("rows.work.length") == 2


def test_a_job_had_at_this_employer_is_left_to_the_person(form):
    page, ctx, a = form  # the resume's first job is at Acme
    page.set_content(TWO_LISTS)
    with pytest.raises(Failed, match="请自己填"):
        a.prepare(page, ctx)


NOT_THERE = "Education %d — College/University/School：下拉框里找不到 'City College'（看到的选项：ABE College）"
# its paged list: a search brings up the hits, or shuts the list and says "There were no results" beside the box
SEARCHED = """
let SCHOOLS = [], LAG = 200, turn = 0;
const school = (i) => { const n = id(); return `<div class=RCMFormField><label for="${n}_input" class=rcmFormFieldLabel><span class=requiredField>*</span>&nbsp;College/University/School</label>
  <div class=paginatedPicklistContainer><input id="${n}_input" class=rcmpaginatedselectinput role=combobox aria-required=true aria-label="College/University/School" placeholder="No Selection"
  autocomplete=off onclick="look(this, 200)" onkeyup="look(this, LAG)"><span role=status></span></div></div>`; };
function look(el, ms) { const p = document.getElementById('pop'), mine = ++turn, q = el.value.toLowerCase(); setTimeout(() => { if (mine !== turn) return;
  const hits = SCHOOLS.filter((s) => s.toLowerCase().includes(q)).slice(0, 100); el.parentElement.querySelector('[role=status]').innerText = hits.length ? 'One or more results available.' : 'There were no results';
  p.innerHTML = hits.length ? '<ul role=listbox>' + hits.map((o) => `<li role=option>${o}</li>`).join('') + '</ul>' : ''; }, ms); }
"""
MANY = ["State University", "Christian Brothers University", "Notre Dame College", "Beijing Foreign Studies University"] + [f"{a}{b} University" for a in ("Aber", "Ban", "Cor", "Dun") for b in "abcdefghijklmnopqrstuvwxyz"]


def with_lists(page, a, ctx, schools, lag=200, rows=2):
    ctx.unlisted = set()
    page.set_content(LONG.replace("function drop(el", SEARCHED + "function drop(el").replace("box('School Name', 'VFLD1', e[0] || '')", "school(i)"))
    # as it stands once `prepare` is through (8 s each time)
    page.evaluate("""([s, lag, n]) => { SCHOOLS = s; LAG = lag; file = 'Resume_Alex.pdf'; for (const k of ['docs', 'me', 'work', 'edu', 'job']) shown[k] = true;
      rows = {work: [[], []], edu: Array.from({length: n}, () => [])}; draw(); }""", [schools, lag, rows])


@pytest.mark.parametrize("errors, rows, gone", [
    ({("combobox", "Education 2 — College/University/School", 0): NOT_THERE % 2}, 2, 2),
    ({("combobox", "Education 2 — College/University/School", 0): NOT_THERE % 2, ("text", "Salary", 0): "Salary：填了但网页上还是空的"}, 2, 2),
    ({("combobox", "Education 1 — College/University/School", 0): NOT_THERE % 1}, 2, 0),  # the school the applicant is at
    ({("combobox", "Education 2 — College/University/School", 0): NOT_THERE.replace("City College", "State University") % 2}, 2, 0),  # his own again, in the other row
    ({("combobox", "Education 2 — Degree", 0): "Education 2 — Degree：下拉框里找不到 'B.S.'（看到的选项：Masters）"}, 2, 0),
    ({("combobox", "Education 2 — College/University/School", 0): "Education 2 — College/University/School：TimeoutError: Locator.click"}, 2, 0),  # not looked up yet
    ({("combobox", "Education 2 — College/University/School", 0): NOT_THERE % 2}, 3, 0)])
def test_an_entry_whose_school_the_list_has_no_word_for_is_left_out(form, errors, rows, gone):
    """Fluor: a school in every row, a list without his first one and without "Other". The resume file still says it."""
    page, ctx, a = form
    with_lists(page, a, ctx, MANY, rows=rows)
    assert a.leave_out_school(page, errors, ctx) == gone
    assert page.evaluate("rows.edu.length") == rows - bool(gone) and ctx.unlisted == ({"City College"} if gone else set())
    if gone:
        assert adapters.resume_targets(ctx) == {"work": 2, "edu": 1} and not a.leave_out_school(page, errors, ctx), "once only"
        a.prepare(page, ctx)
        assert page.evaluate("rows.edu.length") == 1, "it isn't added again"
        seen = [f for f in forms.snapshot(page, a.root).fields if f["label"].startswith("Education")]
        assert {f["label"][:11] for f in seen} == {"Education 1"} and not any("City College" in p for p in adapters.entry_problems(
            SimpleNamespace(fields=[{"label": "Education 1 — School Name", "kind": "text", "value": "State University"}]), ctx))


@pytest.mark.parametrize("schools, lag, gone", [
    (MANY, 2500, 2),                       # slow, but it does say so
    ([*MANY, "City College"], 2500, 0),    # it was there all along
    ([*MANY, "Zz Other Institution"], 200, 0),
    ([*MANY, "Foreign Institution"], 200, 0),
    (MANY, 60000, 0),                      # no answer at all
    (MANY, None, 0)])                      # the list doesn't open: says nothing about the school
def test_only_the_site_s_own_no_results_leaves_a_school_out(form, monkeypatch, schools, lag, gone):
    """A list that takes its time looked just like one without the school, and the row was gone."""
    page, ctx, a = form
    with_lists(page, a, ctx, schools, lag or 200)
    if not lag:
        monkeypatch.setattr(forms, "_open_paged", lambda page, loc: [])
    assert a.leave_out_school(page, {("combobox", "Education 2 — College/University/School", 0): NOT_THERE % 2}, ctx) == gone
    assert page.evaluate("rows.edu.length") == 2 - bool(gone)


def test_the_page_is_read_again_after_an_entry_was_left_out(form, monkeypatch):
    page, ctx, a = form
    ctx.__dict__.update(unlisted=set(), field_options={}, llm=None, profile={"resumes": {}}, answer_cache={}, corrections={}, audit_rounds=0, seen=[])
    page.set_content("<label>Education 1 — School*<input required></label><label>Education 2 — School*<input required></label>")
    monkeypatch.setattr(answers, "plan", lambda todo, *a, **k: answers.Plan(items=[answers.Item(f, "x", "resume") for f in todo]))
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(forms, "fill_field", lambda page, f, value, resolve: "下拉框里找不到 'x'" if "2" in f["label"] else None)
    asked = []
    monkeypatch.setattr(adapters.Adapter, "leave_out_school", lambda self, page, errors, ctx: asked.append(errors) or 2)
    qa = [{"label": "Education 2 — From", "kind": "text", "value": "", "basis": "", "error": "TimeoutError", "nth": 0}]  # left from the first try
    assert runner._fill_step(page, adapters.Adapter(), forms.snapshot(page), ctx.row, ctx, None, qa) is True
    assert [q["label"] for q in qa] == ["Education 1 — School", "Education 2"] and qa[-1]["kind"] == "note" and [f["label"] for f in ctx.seen] == ["Education 2"]
    assert ["Education 2 — School" in key[1] for key in asked[0]] == [True]


def test_an_older_resume_in_the_profile_is_replaced(form):
    page, ctx, a = form
    page.set_content(LONG)
    page.evaluate("file = 'Resume_Alex.pdf'; window.noAll = true; draw()")  # same name: maybe another resume; no "Expand all" link
    assert a.prepare(page, ctx)
    assert page.evaluate("[file, rows.work.length, rows.edu.length]") == ["Resume_Alex.pdf", 2, 2]
    assert not page.locator('.rcmFormSectionTopBar[aria-expanded="false"]').count()


def test_a_section_that_stays_shut_stops_the_job(form):
    page, ctx, a = form
    page.set_content(LONG)
    assert any("My" not in p and "折叠" in p for p in a.check(page, forms.snapshot(page, a.root), ctx))


def test_a_file_the_site_refuses_is_an_error(form):
    page, ctx, a = form
    page.set_content(LONG)
    page.evaluate("""up = () => { document.getElementById('pop').innerHTML = '<div role=dialog><input type=file></div>';
      document.querySelector('#pop input').onchange = () => { const m = document.querySelector('[id$="_validationMsg"]'); m.innerText = 'File too large'; m.classList.remove('displayNone'); }; }""")
    with pytest.raises(Failed, match="File too large"):
        a.prepare(page, ctx)


def test_short_form(form):
    page, ctx, a = form
    page.set_content(SHORT)
    seen = read(page, a)
    assert set(seen) == {"Mobile Phone:", "Gender:", "Are you authorized to work in the US?"}
    assert seen["Are you authorized to work in the US?"]["required"]
    assert seen["Gender:"]["value"] == [] and seen["Gender:"]["options"] == ["Female"] and not seen["Gender:"]["required"]
    assert a.submit_button(forms.snapshot(page, a.root))["dom"] == "fbqa_apply" and not a.prepare(page, ctx)


def test_the_sending_button_and_what_counts_as_sent(form):
    page, ctx, a = form
    page.set_content(LONG)
    snap = forms.snapshot(page, a.root)
    assert a.submit_button(snap)["dom"] == "259:_submitBtn" and a.next_button(snap) is None
    assert "Thank you for your interest" in snap.text and not a.is_success(snap), "the form says so itself"


MENU = "<title>Career Opportunities</title><div>Why Work With Us <a>Job Opportunities</a> Connect With Us</div>"  # read as one line


@pytest.mark.parametrize("says", [
    "<title>Career Opportunities: Successfully Applied to Intern (1)</title>Jobs you may like",
    MENU + "<b>Your application has been sent.&nbsp; Thank you!</b><a>Back to Job Listings</a>",  # 没确认 at first
    MENU + "<b>Your Application has been sent. Thank you!</b>",  # 没确认 for its capital A
    MENU + "<p>Your application was successfully submitted.</p>", MENU + "<p>The application has been submitted.</p>",
    MENU + "<p>Once you apply, watch your inbox.</p>Your application has been submitted. A confirmation email has been sent to a***@mail.com.",
    MENU + "<p>We have received your application.</p>", MENU + "<p>Thank you for applying to Acme!</p>"])
def test_what_counts_as_sent(form, says):
    page, ctx, a = form
    page.set_content(says)
    assert a.is_success(forms.snapshot(page, a.root))


@pytest.mark.parametrize("says", [
    "Thank you for your interest in Acme. Search jobs", "Once your application was submitted, you can follow it here.",
    "Changes are not possible after your application has been submitted.", "You will get an email when we have received your application",
    "Once your application has been sent, you can follow it here.", "If Your application was submitted by mistake, call us.",
    "A passcode to complete your application has been sent to your email.", "A code for your application was sent to a***@mail.com.",
    "A code for your application has been sent by email.", "The verification code for your application was sent.",
    "Your application has been sent back to you for changes.", "Your application was sent to you by email as a draft.",
    "Thank you for applying. Enter the code we sent to your email.", "Thank you for your application! Your verification code was sent to a***@mail.com.",
    "We have received your application form. Follow the link to confirm your application.",
    "Thank you for applying. Please verify your email address to finish.", "Your application has been submitted. Confirm your e-mail to complete it.",
    "Thank you for applying! We have sent a verification email to a***@mail.com.",
    'Thank you for applying.<label for=c>Verification code</label><input id=c>',
    "Your application has been sent. Thank you!<button id=fbqa_apply>Apply</button>", "A code for Your Application was sent to a***@mail.com.",
    "A link to activate Your Application has been sent to your email.", "None of Your Application was submitted.",
    'Your application has been submitted.<span role=button id="9:_submitBtn">Apply</span>'])
def test_what_does_not_count_as_sent(form, says):
    page, ctx, a = form
    page.set_content(MENU + f"<p>{says}</p>")
    assert not a.is_success(forms.snapshot(page, a.root))


def test_the_judge_is_told_what_a_closed_dropdown_offers(monkeypatch):
    asked = []
    monkeypatch.setattr(audit, "readback", lambda *a: ([{"label": "Veteran", "nth": 0, "kind": "combobox", "value": "I am not a protected veteran", "options": []}], ""))
    monkeypatch.setattr(audit, "rule_problems", lambda *a: [])
    monkeypatch.setattr(audit, "judge", lambda llm, profile, row, items, *a: asked.append(items) or [])
    ctx = SimpleNamespace(profile={}, row=None, llm=None, field_options={("Veteran", 0): ["Disabled Veteran", "I am not a protected veteran"]})
    audit.run(None, None, None, ctx, [])
    assert asked[0][0]["options"] == ["Disabled Veteran", "I am not a protected veteran"]


PAGED = """<div id=rcmJobApplicationCtr class=RCMFormField><label for=c>College/University</label><input id=c class=rcmpaginatedselectinput role=combobox aria-expanded=false></div><ul id=l role=listbox></ul>
<script>const all = [...Array(120)].map((_, i) => 'Aaa School ' + i).concat(['Washington & Lee U', 'Lincoln U', 'Lincoln State U', 'Other']), box = document.getElementById('c'); let clicks = 0, asked = 0;
const show = (found) => { const mine = ++asked; document.getElementById('l').innerHTML = ''; setTimeout(() => { if (mine !== asked) return; document.getElementById('l').innerHTML = ['No Selection', ...found.slice(0, 99)].map((o) => `<li role=option>${o}</li>`).join('');
  document.querySelectorAll('li').forEach((li) => li.onclick = () => { box.value = li.innerText; document.getElementById('l').innerHTML = ''; }); }, 600); };
box.onclick = () => { if (++clicks % 2) return; box.setAttribute('aria-expanded', 'true'); show(all); };  // every other click only takes the focus
box.onkeyup = (e) => { if (e.key.length === 1) show(all.filter((o) => o.includes(box.value))); };</script>"""


@pytest.mark.parametrize("want, shown, picked", [("Lincoln University in St. Louis", "Lincoln U", "Lincoln U"), ("City College", "Other", "Other")])
def test_a_long_list_is_searched_and_shortened_school_names_are_known(form, want, shown, picked):
    page, ctx, a = form
    page.set_content(PAGED)
    f = read(page, a)["College/University"]
    assert forms.fill_field(page, f, want, lambda v: None) is None
    assert page.locator("#c").input_value() == shown and f.get("picked") == picked


def test_a_school_list_whose_last_word_is_others(form):
    """An employer: "Other" brings up CHRISTIAN BROTHERS UNIVERSITY and OTHERS, and the job stopped there."""
    page, ctx, a = form
    page.set_content(PAGED.replace("o.includes(box.value)", "o.toLowerCase().includes(box.value.toLowerCase())").replace("'Other']", "'CHRISTIAN BROTHERS UNIVERSITY', 'OTHERS']"))
    f = read(page, a)["College/University"]
    assert forms.fill_field(page, f, "City College", lambda v: None) is None and f["picked"] == page.locator("#c").input_value() == "OTHERS"


def test_an_entry_beyond_the_first_page_that_is_written_differently(form):
    """Tractor Supply: 116 counties, 100 at a time, and "St. Louis City" stands there as "St. Louis, City of MO"."""
    page, ctx, a = form
    page.set_content(PAGED.replace("College/University", "County").replace("['Washington & Lee U', 'Lincoln U', 'Lincoln State U', 'Other']", "['St. Charles County MO', 'St. Louis County MO', 'St. Louis, City of MO']"))
    f = read(page, a)["County"]
    assert forms.fill_field(page, f, "St. Louis City", lambda v: None) is None and page.locator("#c").input_value() == "St. Louis, City of MO"
    page.evaluate("clicks = 0")
    assert "找不到" in forms.fill_field(page, read(page, a)["County"], "St. Joseph County", lambda v: None)


SLOW = """<form style="padding-top:20px"><div class=RCMFormField><label for=a>College/University</label><input id=a></div><div class=RCMFormField><label for=b>Country</label><input id=b></div></form><script>
let came = 0;
for (const [id, wait, list] of [['a', 1700, ['Other', 'State University']], ['b', 100, ['Canada', 'United States']]]) { const e = document.getElementById(id);
  e.className = 'rcmpaginatedselectinput'; e.setAttribute('role', 'combobox'); e.setAttribute('aria-expanded', 'false');
  const shut = () => { document.getElementById(id + 'l')?.remove(); e.setAttribute('aria-expanded', 'false'); };
  e.onclick = () => setTimeout(() => { shut(); came++; e.setAttribute('aria-expanded', 'true');
    document.body.insertAdjacentHTML('beforeend', `<ul id=${id}l role=listbox style="position:fixed;inset:0;margin:0;background:#fff">${list.map((o) => `<li role=option>${o}</li>`).join('')}</ul>`);
    document.querySelectorAll(`#${id}l li`).forEach((li) => li.onclick = () => { e.value = li.innerText; shut(); }); }, wait);
  e.onkeydown = (k) => { if (k.key === 'Escape') shut(); }; }</script>"""


def test_a_list_that_comes_late_and_stays(form):
    """1.7 s after the click, over everything, its own box too; leaving the box doesn't close it."""
    page, _, a = form
    page.set_content(SLOW)
    school, country = forms.snapshot(page, a.root).fields
    begun = time.monotonic()
    assert forms.fill_field(page, school, "State University", lambda v: None) is None
    page.locator("#a").click()
    page.wait_for_timeout(200)
    page.locator("#b").focus()
    page.wait_for_timeout(1800)  # the list of the first is there now, and nobody wants it
    assert page.locator("#al").count() == 1
    assert forms.fill_field(page, country, "United States", lambda v: None) is None
    assert page.evaluate("[a.value, b.value]") == ["State University", "United States"] and time.monotonic() - begun < 9


def test_same_school_never_takes_another_campus():
    assert forms.same_school("Lincoln University in St. Louis", ["Lincoln State U", "George Lincoln U", "U Lincoln"]) is None
    assert forms.same_school("University of Texas at Austin", ["U of Texas", "Texas U"]) is None
    assert forms.same_school("Boston College", ["Boston U", "Boston C"]) == "Boston C"


@pytest.mark.parametrize("mode, url, at, allowed, stops", [
    ("submit", "https://jobs.acme.com/job/1", "about:blank", [], True),
    ("submit", "https://jobs.acme.com/job/1", "about:blank", ["jobs.acme.com"], False),
    ("dry_run", "https://jobs.acme.com/job/1", "about:blank", [], False),
    ("submit", "https://career4.successfactors.com/careers?company=acme", "https://career4.successfactors.com/careers?company=acme", ["jobs.other.com"], True),
    ("submit", "https://career4.successfactors.com/careers?company=acme", "https://career4.successfactors.com/careers?company=acme", ["successfactors:acme"], False)])
def test_a_real_application_only_goes_to_employers_whose_form_was_checked(monkeypatch, mode, url, at, allowed, stops):
    monkeypatch.setattr(sf.config, "settings", lambda: {"applying": {"unsupported": ["successfactors"], "allowed_sites": allowed}})
    go = lambda: sf.SuccessFactors()._released(SimpleNamespace(url=at), {"url": url}, SimpleNamespace(mode=mode))  # noqa: E731
    if stops:
        with pytest.raises(Blocked):
            go()
    else:
        go()


LATE = """<form><div class=RCMFormField><label for=r class=rcmFormFieldLabel>* Education 1 - Result</label><input id=r class=rcmpaginatedselectinput role=combobox aria-required=true
  onclick="setTimeout(() => { l.innerHTML = '<li role=option>No Selection</li><li role=option>Graduated</li><li role=option>In Progress</li>'; l.querySelectorAll('li').forEach((o) => o.onclick = () => { r.value = o.innerText; l.innerHTML = ''; }); }, 300)"></div>
<ul id=l role=listbox></ul></form>"""


def test_a_list_that_came_late_is_planned_again_with_its_options(form, monkeypatch, tmp_path):
    page, ctx, a = form
    page.set_content(LATE)
    asked, load = [], forms.load_dropdown_options

    def plan(todo, *rest):
        asked.append([list(f.get("options") or []) for f in todo])
        return answers.Plan(items=[answers.Item(f, "In Progress" if f.get("options") else "No", "resume-data") for f in todo])
    monkeypatch.setattr(answers, "plan", plan)
    monkeypatch.setattr(answers, "_education_by_school", lambda *a: {})
    monkeypatch.setattr(forms, "load_dropdown_options", lambda *a, **k: load(*a, **k) if asked else None)  # nothing came the first time
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    step = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, resume_pdf=None, row={"resume": "X"}, qa=[], dialog_upload=True)
    qa = []
    runner._fill_step(page, a, forms.snapshot(page, a.root), {}, step, tmp_path / "r.pdf", qa)
    assert page.locator("#r").input_value() == "In Progress" and asked == [[[]], [["Graduated", "In Progress"]]]
    assert (qa[0]["value"], qa[0]["error"]) == ("In Progress", None)


def test_the_school_s_state_comes_from_the_resume(monkeypatch):
    data = {"education": [{"school": "Lincoln University in St. Louis", "location": "St. Louis, MO"}, {"school": "Far College", "location": "Nanjing, China"}]}
    ask = lambda n, options: {"id": f"f{n}", "label": f"Education {n} — School State", "kind": "combobox", "options": options}  # noqa: E731
    names = ["Guangdong", "Missouri", "Montana", "Washington"]
    assert resume_fill.resolve([ask(1, names), ask(2, names)], data) == {"f1": "Missouri"}
    assert resume_fill.resolve([ask(1, ["MO", "WA"])], data) == {"f1": "MO"} and resume_fill.resolve([ask(1, ["WA"])], data) == {}


def test_a_required_file_can_only_be_replaced(form):
    """Several employers: a pencil instead of a bin, the old name stays, and "uploaded" shows for a moment."""
    page, ctx, a = form
    page.set_content("""<div id=rcmJobApplicationCtr><label id="1:">Resume</label><div id="4:_attachWrapper" class=attachWrapper><div id="4:_attach" class=successBtn>
      <div id="4:_attachSuccess" class="attachSuccessIcon" style="display:none">ok</div><span id="4:_attachDownloadLabelLink">Resume_<br>Alex.pdf</span>
      <span role=button id=i aria-labelledby="1: x" class="glyphicon-pencil addAttachments" onclick="ask()">+</span></div><div id="4:_validationMsg"></div></div></div><div id=pop></div>
      <script>let up = 0; function ask() { pop.innerHTML = '<div role=dialog><input type=file></div>'; pop.querySelector('input').onchange = () => { pop.innerHTML = '';
        setTimeout(() => { up++; const t = document.getElementById('4:_attachSuccess'); t.style.display = ''; setTimeout(() => { t.style.display = 'none'; }, 3000); }, 1500); }; }</script>""")
    assert read(page, a)["Resume"]["value"].replace(" ", "") == "Resume_Alex.pdf"
    a._resume_first(page, ctx)
    assert page.evaluate("up") == 1, "waited for the new file, not the old name"


CLOSES = """<form><div class=RCMFormField><label for=c class=rcmFormFieldLabel>* Education 1 - Completed</label><select id=c aria-required=true onchange="const off = c.value === 'No';
  d.disabled = off; d.shadowRoot.querySelector('input').disabled = off; e.disabled = true; setTimeout(() => { e.disabled = false; }, 400)"><option value="">No Selection<option>Yes<option>No</select></div>
<div class=RCMFormField><label class=rcmFormFieldLabel>* Education 1 - Graduation Date</label><div class=datePicker><ui5-date-picker-test id=d style="display:inline-block" title="Graduation Date" format-pattern="MM/dd/yyyy" required></ui5-date-picker-test></div></div>
<div class=RCMFormField><label for=e class=rcmFormFieldLabel>* Subject</label><input id=e aria-required=true></div></form><script>customElements.define('ui5-date-picker-test', class extends HTMLElement {
  connectedCallback() { this.attachShadow({mode: 'open'}).innerHTML = '<input>'; this.shadowRoot.querySelector('input').onchange = (x) => { this.value = x.target.value; }; } });</script>"""


@pytest.mark.parametrize("done, date, basis", [("No", "", "网页变灰，不用填"), ("Yes", "12/31/2027", "resume-data")])
def test_a_box_another_answer_closes_is_left(form, monkeypatch, tmp_path, done, date, basis):
    """Corning's Graduation Date after "Completed: No" was tried for 16 s and stopped the application. A box that is grey
    only for a moment is waited for."""
    page, ctx, a = form
    page.set_content(CLOSES)
    want = {"Education 1 - Completed": done, "Education 1 - Graduation Date": "2027-12-31", "Subject": "Statistics"}
    monkeypatch.setattr(answers, "plan", lambda todo, *rest: answers.Plan(items=[answers.Item(f, want[f["label"].replace("—", "-")], "resume-data") for f in todo]))
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    step = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, resume_pdf=None, row={"resume": "X"}, qa=[], dialog_upload=True)
    qa = []
    runner._fill_step(page, a, forms.snapshot(page, a.root), {}, step, tmp_path / "r.pdf", qa)
    said = {q["label"].split("— ")[-1].split("- ")[-1]: q for q in qa}
    assert (page.evaluate("d.value || ''"), said["Graduation Date"]["basis"]) == (date, basis) and page.locator("#e").input_value() == "Statistics"
    assert not any(q["error"] for q in qa)


STATE = """<form><label for=c>Country *</label><input id=c required><label for=s>State *</label><input id=s required><label for=z>City *</label><input id=z required></form>
<script>c.oninput = () => { s.disabled = true; s.value = "%s"; if (%d) setTimeout(() => { s.disabled = false; }, %d); };</script>"""


@pytest.mark.parametrize("own, shut_for, ends", [("", 3000, "Missouri"), ("", 0, ""), ("Alaska", 0, None)])
def test_a_box_that_waits_for_the_answer_before_it(form, monkeypatch, tmp_path, own, shut_for, ends):
    """"State" is grey until its list has come for the country: left after 0.7 s, it was noted as "不用填" and went out empty. And a
    box that the site fills with its own and shuts isn't an empty one."""
    page, _, _ = form
    page.set_content(STATE % (own, shut_for, shut_for))
    a = adapters.Adapter()
    want = {"Country *": "United States", "State *": "Missouri", "City *": "Riverton"}
    monkeypatch.setattr(answers, "plan", lambda todo, *rest: answers.Plan(items=[answers.Item(f, want.get(f["label"]) or want[f["label"] + " *"], "resume-data") for f in todo]))
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    step = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, resume_pdf=None, row={"resume": "X"}, qa=[], dialog_upload=True)
    qa, fill = [], lambda: runner._fill_step(page, a, forms.snapshot(page, a.root), {"company": "Acme"}, step, tmp_path / "r.pdf", qa)
    if ends is None:
        with pytest.raises(Failed, match="State"):
            fill()
        return
    fill()
    assert page.evaluate("[c.value, s.value, z.value]") == ["United States", ends, "Riverton"]
    assert [(q["value"], q["basis"], q["error"]) for q in qa if "State" in q["label"]] == [(ends, "resume-data" if ends else "网页变灰，不用填", None)]


def test_boxes_that_open_one_after_the_other(form, monkeypatch, tmp_path):
    page, _, _ = form
    page.set_content("""<form><label for=c>Country *</label><input id=c required><label for=s>State *</label><input id=s required><label for=z>County *</label><input id=z required></form>
      <script>c.oninput = () => { s.disabled = z.disabled = true; setTimeout(() => { s.disabled = false; }, 2000); }; s.oninput = () => setTimeout(() => { z.disabled = false; }, 1500);</script>""")
    a, want = adapters.Adapter(), {"Country": "United States", "State": "Missouri", "County": "Riverton"}
    monkeypatch.setattr(answers, "plan", lambda todo, *rest: answers.Plan(items=[answers.Item(f, want[f["label"].strip(" *")], "resume-data") for f in todo]))
    monkeypatch.setattr(runner, "_match_education_to_schools", lambda *a: None)
    monkeypatch.setattr(runner.audit, "correction", lambda ctx, f: None)
    step = SimpleNamespace(profile={}, llm=None, answer_cache={}, field_options={}, resume_pdf=None, row={"resume": "X"}, qa=[], dialog_upload=True)
    runner._fill_step(page, a, forms.snapshot(page, a.root), {"company": "Acme"}, step, tmp_path / "r.pdf", qa := [])
    assert page.evaluate("[c.value, s.value, z.value]") == [*want.values()] and [q["value"] for q in qa] == [*want.values()]


def test_an_older_answer_of_the_server_is_not_the_one_waited_for(form, server):
    page, _, _ = form
    page.goto(server[1])
    ask = "fetch('/xi/ajax/ControllerProxy.getJobApplication.dwr', {method: 'POST'}).then(() => { window.read = (window.read || 0) + 1; });"
    page.evaluate(f"() => {{ {ask} }}")
    page.wait_for_timeout(1200)
    with sf_form._until_read(page):
        page.evaluate(f"() => {{ {ask} }}")
    assert page.evaluate("window.read") == 2


def test_a_school_s_type_is_not_its_name(monkeypatch):
    """Colgate-Palmolive has "School Type: University/College" beside "Name of School"."""
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    row = lambda n, name: [{"label": f"Education {n} — {k}", "kind": "text", "value": v} for k, v in  # noqa: E731
                           (("Name of School", name), ("School Type", "University/College"), ("Degree", "Master's"))]
    ctx = SimpleNamespace(row={"resume": "X"})
    on = lambda *names: SimpleNamespace(fields=[f for i, name in enumerate(names, 1) for f in row(i, name)])  # noqa: E731
    assert adapters.entry_problems(on("State University", "City College"), ctx) == []
    assert "没有 City College" in "".join(adapters.entry_problems(on("State University", "Valley College"), ctx))
    assert "没有 City College（页面上是：State University、空）" in "".join(adapters.entry_problems(on("State University", ""), ctx))
    assert "多了简历上没有的学校：Valley College" in "".join(adapters.entry_problems(on("State University", "City College", "Valley College"), ctx))
    bare = on("State University", "City College")
    bare.fields[1]["value"] = ""
    assert adapters.entry_problems(bare, ctx) == [], "its type may stay empty"


def test_a_date_closed_by_another_answer_is_not_asked(form):
    page, ctx, a = form
    page.set_content(LONG)
    a.prepare(page, ctx)
    page.evaluate("document.querySelector('[data-ja-id^=d]').disabled = true")
    assert len([f for f in forms.snapshot(page, a.root).fields if f["kind"] == "date_parts"]) == page.locator("[data-ja-id^=d]").count() - 1


ACCOUNT = """<form><label for=m>Email Address:*</label><input id=m><label for=m2>Retype Email Address:*</label><input id=m2>
<label for=w>Choose Password:*</label><input id=w type=password><label for=w2>Retype Password:*</label><input id=w2 type=password>
<label for=n>First Name:*</label><input id=n><label for=fbclc_country>Country/Region of Residence:*</label><select id=fbclc_country><option value="">- Select -</option><option value=US>United States</option></select><div class=notifications>Notification: <input type=checkbox id=fbclc_emailEnabled checked> Receive new job posting notifications
<input type=checkbox id=fbclc_campaignEmailEnabled checked> Receive Talent Community emails</div><input type=checkbox class=cookiecheckbox checked>
<a role=button id=dataPrivacyId onclick="if (fbclc_country.value &amp;&amp; ++tries > 1) d.style.display = 'block'">Terms of Use</a><div id=d role=dialog style="display:none">Data Privacy<button type=button onclick="d.style.display = 'none'; ok = 1">Accept</button><button type=button>Decline</button></div>
<button type=button id=fbqa_apply onclick="sent = 1">Apply</button></form><script>var ok = 0, sent = 0, tries = 0;</script>"""


def test_the_account_boxes_inside_a_form(form, monkeypatch):
    """An employer: applying also makes the account. No job alerts, nothing sent, and the password is in no list of questions."""
    page, ctx, a = form
    page.set_content(ACCOUNT)
    monkeypatch.setattr(sf.accounts, "login", lambda ctx, site: ("alex@example.test", "Secret-1234"))
    monkeypatch.setattr(sf.SuccessFactors, "site", lambda self, page, ctx: sf.accounts.Site(name="SF", key="successfactors:acme", domains=("example.test",)))
    ctx.profile = {"contact": {"address": {"country": "United States"}}}
    assert a.prepare(page, ctx) and not a.prepare(page, ctx)
    assert page.evaluate("[m.value, m2.value, w.value, w2.value, fbclc_emailEnabled.checked, fbclc_campaignEmailEnabled.checked, ok, sent]") == \
        ["alex@example.test"] * 2 + ["Secret-1234"] * 2 + [False, False, 1, 0]
    asked = [f for f in forms.snapshot(page, a.root).fields if a.relevant(f)]
    assert [f["label"] for f in asked if forms.is_empty(f)] == ["First Name:"] and "Secret" not in repr(forms.snapshot(page, a.root)) + repr(ctx.qa)
    assert any("条款" in q["label"] for q in ctx.qa)


def test_answers_kept_from_the_last_application_are_read_with_their_lists(form):
    page, ctx, a = form
    page.set_content(LATE)
    page.evaluate("r.value = 'In Progress'; window.opened = 0; r.addEventListener('click', () => opened++)")
    (f,) = [f for f in forms.snapshot(page, a.root).fields if f["kind"] == "combobox"]
    forms.load_dropdown_options(page, [f])
    assert (f["value"], f["options"], page.locator("#r").input_value()) == ("In Progress", ["Graduated", "In Progress"], "In Progress")
    school = {"education": [{"school": "State University", "end": "2099-12"}]}
    assert resume_fill.resolve([{**f, "label": "Education 1 — Result"}], school) == {f["id"]: "In Progress"}
    before = page.evaluate("opened")
    assert forms.fill_field(page, f, "In Progress", lambda v: None) is None and page.evaluate("opened") == before, "nothing to do"


@pytest.mark.parametrize("want, options, gets", [
    ("Social Media", ["Social Media - Facebook", "Social Media - LinkedIn", "Other Source"], None), ("Social Media", ["Radio", "Social Media"], "Social Media"),
    ("Social Media", ["Social Media/LinkedIn", "Social Media, LinkedIn"], None), ("Social Media", ["Social Media / Networking"], "Social Media / Networking"),
    ("Social Media", ["Social Media (Facebook)"], None), ("Social Media", ["Social Media (LinkedIn, Facebook, etc.)"], "Social Media (LinkedIn, Facebook, etc.)"),
    ("Other", ["Other - Radio", "Other: please specify"], "Other: please specify"), ("Other", ["Other (please specify)"], "Other (please specify)"),
    ("Company Website", ["Company Website - Careers"], "Company Website - Careers")])
def test_a_source_never_names_a_platform_the_applicant_did_not_name(want, options, gets):
    assert forms.heard_option(want, options) == gets


def test_a_replacement_major_is_that_very_one(form, monkeypatch):
    """Seagate: "Business" was looked for among the first hundred majors and became "Agricultural Business and Management"."""
    page, ctx, a = form
    page.set_content(PAGED.replace("College/University", "Education 1 - Major").replace("'Aaa School ' + i", "i ? 'Aaa ' + i : 'Agricultural Business and Management'")
                     .replace("'Washington & Lee U'", "'Business', 'Business Law'"))
    monkeypatch.setattr(forms.config, "major_alternatives", lambda v: ["Data Science", "Business", "Finance"])
    f = next(iter(read(page, a).values()))
    assert forms.fill_field(page, f, "Business", lambda v: None) is None
    assert page.locator("#c").input_value() == "Business"
    assert [p[0] for p in forms._own_picks(f, "Business")] == ["Business", "Finance"] * 3, "itself, then \"Business - …\", then a merged entry; the ones before it were not in the list"


def test_the_record_says_what_was_picked(form):
    page, ctx, a = form
    page.set_content(PAGED.replace("College/University", "Country of birth").replace("'Lincoln U'", "'Lincoln U (main)'").replace("'Lincoln State U', ", ""))
    f = read(page, a)["Country of birth"]
    assert forms.fill_field(page, f, "Lincoln U", lambda v: None) is None and f["picked"] == "Lincoln U (main)"


def test_one_school_block_takes_the_finished_degree():
    """An employer: "Highest Level of Education Completed" was the bachelor's, with the master's school below it, and the school of
    the certificate section got a name too."""
    data = {"education": [{"school": "Acme Tech", "level": "master", "start": "2026-08", "end": "2099-12"},
                          {"school": "Beta College", "level": "bachelor", "start": "2020-09", "end": "2024-06"}]}
    box = lambda i, label, kind="text": {"id": i, "label": label, "kind": kind, "options": []}  # noqa: E731
    page = [box("h", "School - Highest Level of Education Completed", "combobox"), box("s", "School Name"), box("m", "Second Major/ Minor", "combobox"),
            box("c", "Certification/License"), box("d", "Description"), box("i", "Institution")]
    page[0]["options"] = ["Associates", "Bachelors", "Masters"]
    assert resume_fill.resolve(page, data) == {"h": "Bachelors", "s": "Beta College", "m": "", "i": ""}
    rest = [box("c1", "School - City"), box("c2", "School - Country"), box("d1", "School Start Date", "date_parts"), box("d2", "School - End Date", "date_parts"),
            {**box("g1", "School - Did you graduate?", "combobox"), "options": ["No", "Yes"]}, box("m1", "School - Major", "combobox")]
    data["education"][1]["location"] = "Lyon, France"
    got = resume_fill.resolve([*page, *rest], data)
    assert {k: got.get(k) for k in ("c1", "c2", "d1", "d2", "g1", "m1")} == {"c1": "Lyon", "c2": "France", "d1": "2020-09", "d2": "2024-06", "g1": "Yes", "m1": None}
    data["education"][1]["field"], rest[-1]["options"] = "Mathematics and Applied Mathematics", ["BUSINESS", "MATHEMATICS", "MATHEMATICS EDUCATION"]
    assert resume_fill.resolve([*page, *rest], data)["m1"] == "MATHEMATICS", "the finished degree's own, not the current one's (NYPA, 2026-12-24)"
    assert resume_fill.resolve(page[1:], data)["s"] == "Acme Tech", "nothing asks for a finished degree"
    assert resume_fill.resolve([*page, box("g", "Degree")], data)["s"] == "Acme Tech", "the block names its own degree: the question is another one"
    assert resume_fill.resolve([page[0], box("i", "Institution")], data)["i"] == "Beta College", "the only school box"


def test_the_exact_source_is_the_one_just_picked():
    """An employer: "Social media (Facebook, Twitter, etc)" picked, "Online job board" typed as the exact source right below."""
    item = lambda label, kind, value: answers.Item({"id": label, "label": label, "kind": kind}, value, "fact")  # noqa: E731
    out = answers.Plan()
    out.items = [item("Where did you hear about the New York Power Authority (NYPA)?", "buttons", "Social media (Facebook, Twitter, etc)"),
                 item("Thank you for sharing how you found us! If you remember the exact source, we would love to know.", "textarea", "Online job board"),
                 item("If applicable, please specify other source", "text", "N/A")]
    answers._one_source(out)
    assert [it.value for it in out.items] == ["Social media (Facebook, Twitter, etc)", "Social media", "N/A"]
    out.items = out.items[1:]
    out.items[0].value = "Online job board"
    answers._one_source(out)
    assert out.items[0].value == "Online job board", "nothing was picked on this page"


MAJORS = ["Not Applicable", "Agriculture / Animal Science", "Accounting / Finance", "Business Management", "Mathematics / Statistics"]


def test_an_entry_shared_by_several_majors(monkeypatch):
    """No "Finance" of its own, only "Accounting / Finance"; "Business Management" is another major."""
    monkeypatch.setattr(forms.config, "major_alternatives", lambda v: ["Business", "Finance"])
    f = {"id": "m", "label": "Education 1 — Major", "kind": "combobox", "options": MAJORS}
    school = {"education": [{"school": "State University", "level": "master", "field": "Business Analytics", "end": "2099-12"}]}
    assert resume_fill.resolve([f], school) == {"m": "Accounting / Finance"}
    assert resume_fill.resolve([{**f, "options": [*MAJORS, "Finance"]}], school) == {"m": "Finance"}, "its own entry comes first"
    assert next(o for _, pick in forms._own_picks(f, "Business Analytics") if (o := pick(MAJORS))) == "Accounting / Finance"
    for wrong in ("Accounting and Finance Operations", "Personal Finance / Tax", "Social Sciences (Economics/Finance/History)", "Business Administration / Finance", "International Business / Finance"):
        assert forms.shared_option("Finance", [wrong], ["Business", "Finance"]) is None, wrong
    part = {**f, "editable": True, "options": [*MAJORS, *(f"Studies {i}" for i in range(100))]}
    assert resume_fill.resolve([part], school) == {"m": "Business Analytics"}, "read in part: the search decides"
    assert not any(pick(["Accounting / Finance"]) for _, pick in forms._own_picks(f, "Business Analytics", merged=False))


def test_a_school_the_list_cannot_have_is_left_to_the_other_box():
    """An employer: no school at all in the list for China, and "If other, enter School/Institution Name"."""
    data = {"education": [{"school": "State University", "degree": "M.S.", "level": "master"}, {"school": "City College", "degree": "B.S.", "level": "bachelor"}]}
    f = lambda i, label, **k: {"id": i, "label": label, "kind": "combobox", "value": "", **k}  # noqa: E731
    page = [f("a", "Education 1 — School/Institution Name", paged=True, options=["State University"]), f("b", "Education 1 — If other, enter School/Institution Name"),
            f("c", "Education 2 — School/Institution Name", paged=True), f("d", "Education 2 — If other, enter School/Institution Name")]
    got = resume_fill.resolve(page, data)
    assert got.get("c") == "" and got.get("d") == "City College" and "a" not in got and "b" not in got
    page[2]["required"] = True
    assert "c" not in resume_fill.resolve(page, data)
    page[2]["required"] = False
    assert "c" not in resume_fill.resolve(page[:3], data)  # no such box beside it


def test_school_written_in_the_other_box_is_not_left_open(monkeypatch):
    page = [{"id": "c", "label": "Education 2 — School/Institution Name", "nth": 0, "kind": "combobox", "value": "", "options": ["x"]},
            {"id": "d", "label": "Education 2 — If other, enter School/Institution Name", "nth": 0, "kind": "text", "value": "City College"}]
    qa = [{"label": page[0]["label"], "nth": 0, "kind": "combobox", "value": "City College", "error": "下拉框里找不到 'City College'"}]
    monkeypatch.setattr(forms, "snapshot", lambda *a, **k: SimpleNamespace(fields=page))
    monkeypatch.setattr(forms, "is_locked", lambda *a: False)
    adapter = SimpleNamespace(root=None, relevant=lambda f: True, page_says_empty=lambda p: [])
    ctx = SimpleNamespace(seen=[], field_options={}, row={"ats": "successfactors"})
    monkeypatch.setattr(runner.reuse, "drop", lambda *a: None)
    look = lambda: runner._nothing_left_open(None, adapter, ctx, qa, lambda *a: None)  # noqa: E731
    look()
    page[1]["value"] = "Other College"
    with pytest.raises(Blocked):
        look()
    page[1]["value"], page[0]["value"] = "City College", "Yo San University"
    with pytest.raises(Blocked):
        look()


def test_a_country_box_out_of_sight_is_left_alone(form, monkeypatch):
    """TÜV SÜD: the account's own country box is hidden; picking in it waited five seconds and gave up."""
    page, ctx, a = form
    page.set_content(ACCOUNT.replace("<select id=fbclc_country>", "<select id=fbclc_country hidden>").replace("fbclc_country.value &amp;&amp; ", ""))
    monkeypatch.setattr(sf.accounts, "login", lambda ctx, site: ("alex@example.test", "Secret-1234"))
    monkeypatch.setattr(sf.SuccessFactors, "site", lambda self, page, ctx: sf.accounts.Site(name="SF", key="successfactors:acme", domains=("example.test",)))
    ctx.profile = {"contact": {"address": {"country": "United States"}}}
    assert a.prepare(page, ctx) and page.evaluate("[fbclc_country.value, w.value, ok, sent]") == ["", "Secret-1234", 1, 0]


def test_the_form_s_own_country_opens_the_privacy_statement(form, monkeypatch):
    """TÜV SÜD: the statement needs a country, the account's own box is out of sight and "Country/Region" stands in the form."""
    page, ctx, a = form
    page.set_content(ACCOUNT.replace("<select id=fbclc_country>", "<select id=fbclc_country hidden>")
                     .replace("</form>", """<div class=RCMFormField><label for=own>Country/Region</label><input id=own role=combobox class=rcmpaginatedselectinput readonly
                       onclick="document.getElementById('lst').hidden = false"></div><ul id=lst role=listbox hidden><li role=option onclick="own.value = this.innerText; fbclc_country.value = 'US'; this.parentNode.hidden = true">United States</li></ul></form>""", 1))
    monkeypatch.setattr(sf.accounts, "login", lambda ctx, site: ("alex@example.test", "Secret-1234"))
    monkeypatch.setattr(sf.SuccessFactors, "site", lambda self, page, ctx: sf.accounts.Site(name="SF", key="successfactors:acme", domains=("example.test",)))
    ctx.profile = {"contact": {"address": {"country": "United States"}}}
    assert a.prepare(page, ctx) and page.evaluate("[own.value, ok, sent]") == ["United States", 1, 0]


RULES = "<ul><li>Password must be at least 12 characters long.</li><li>Password must not be longer than 18 characters.</li></ul>"


@pytest.mark.parametrize("rules, second, typed", [(RULES, "Longer-Horse-9", "Longer-Horse-9"), (RULES, "", "Secret-1234"), ("", "Longer-Horse-9", "Secret-1234"),
                                                  (RULES.replace("12", "8"), "Longer-Horse-9", "Secret-1234"), (RULES.replace("12", "4").replace("18", "10"), "Horse-9a", "Horse-9a")])
def test_the_second_password_where_the_page_asks_for_a_longer_one(form, monkeypatch, rules, second, typed):
    """B. Braun: at least 12 characters. The account made inside the form got the first password all the same."""
    page, ctx, a = form
    page.set_content(ACCOUNT.replace("<label for=n>", rules + "<label for=n>"))
    monkeypatch.setattr(sf.accounts, "login", lambda ctx, site: ("alex@example.test", second if sf.accounts.takes_second(site) and second else "Secret-1234"))
    monkeypatch.setattr(sf.accounts, "backup_password", lambda: second)
    monkeypatch.setattr(sf.SuccessFactors, "site", lambda self, page, ctx: sf.accounts.Site(name="SF", key="successfactors:acme-rules", domains=("example.test",)))
    ctx.profile = {"contact": {"address": {"country": "United States"}}}
    kept = sf.accounts._second_path()
    kept.unlink(missing_ok=True)
    try:
        a.prepare(page, ctx)
        assert page.evaluate("[w.value, w2.value, sent]") == [typed, typed, 0]
        said = kept.read_text() if kept.exists() else ""   # the next application there signs in with it, in another run too
        assert ("successfactors:acme-rules" in said) == (typed != "Secret-1234") and "Horse" not in said and not sf.accounts._second_now
    finally:
        kept.unlink(missing_ok=True)


@pytest.mark.parametrize("third, typed", [("Longer-Horse-Battery-9", "Longer-Horse-Battery-9"), ("", "Horse-9a-Cart"), ("Short-3", "Short-3")])
def test_the_third_password_where_the_second_is_too_short_too(form, monkeypatch, third, typed):
    page, ctx, a = form
    page.set_content(ACCOUNT.replace("<label for=n>", "<ul><li>Password must be at least 16 characters long.</li></ul><label for=n>"))
    key = "successfactors:acme-third"
    monkeypatch.setattr(sf.accounts, "backup_password", lambda: "Horse-9a-Cart")
    monkeypatch.setattr(sf.accounts, "third_password", lambda: third)
    monkeypatch.setattr(sf.SuccessFactors, "site", lambda self, page, ctx: sf.accounts.Site(name="SF", key=key, domains=("example.test",)))
    monkeypatch.setattr(sf.accounts, "login", lambda ctx, site: ("alex@example.test", sf.accounts.password_at(site, "Secret-1234")))
    ctx.profile = {"contact": {"address": {"country": "United States"}}}
    kept = sf.accounts._second_path(), sf.accounts._third_path()
    for f in kept:
        f.unlink(missing_ok=True)
    try:
        a.prepare(page, ctx)
        assert page.evaluate("[w.value, w2.value, sent]") == [typed, typed, 0]
        assert sf.accounts.password_at(sf.accounts.Site(name="SF", key=key, domains=()), "Secret-1234") == typed  # the next application there
    finally:
        for f in kept:
            f.unlink(missing_ok=True)


@pytest.mark.parametrize("url, there", [("https://career8.successfactors.com/sfcareer/jobreqcareer?jobId=94919&company=acme", False), ("https://career8.successfactors.com/career?company=acme", True),
                                        ("https://career4.successfactors.com/portalcareer?_s.crb=x", True), ("https://jobs.acme.com/job/1", False),
                                        ("https://career4.successfactors.com/career?career_ns=job_listing&company=acme&career_job_req_id=7", False),  # State of Indiana
                                        ("https://career4.successfactors.com/career?company=acme&career_ns=job_listing", False),
                                        ("https://career4.successfactors.com/career?career_ns=job_listing_summary&company=acme", True)])
def test_a_posting_at_successfactors_is_not_the_form(url, there):
    """Freeman, Ahlstrom: "no next or submit button"; Apply was never pressed."""
    assert sf.SuccessFactors().has_form(SimpleNamespace(url=url, wizard=None, buttons=[])) == there


def test_a_form_at_the_postings_address_is_the_form():
    """Its "Apply" sends the application, so enter() must not press it."""
    snap = SimpleNamespace(url="https://career5.successfactors.eu/sfcareer/jobreqcareer?jobId=1", wizard=None, buttons=[{"text": "Apply", "dom": "9:_submitBtn"}])
    assert sf.SuccessFactors().has_form(snap)


HUBBELL = """<div id=rcmJobApplicationCtr><table><tbody>
<tr><td colspan=2>Are you legally authorized to work in United States?</td></tr>
<tr><th><label for=a>Please select one of the options<span>*</span></label></th><td><select id=a><option>No Selection<option>Yes<option>No</select></td></tr>
<tr><td colspan=2>What are your salary requirements?</td></tr>
<tr><th><label for=b>Please provide a salary range<span>*</span></label></th><td><input id=b></td></tr>
<tr><th><label for=c>If yes, please name them</label></th><td><input id=c></td></tr>
<tr><th><label for=d>Please select one of the options<span>*</span></label></th><td><select id=d><option>No Selection<option>Yes<option>No</select></td></tr>
</tbody></table></div>"""


def test_a_question_in_the_row_above_its_list(form):
    """An employer: every list is called "Please select one of the options"; eight required questions stopped the job."""
    page, _, a = form
    page.set_content(HUBBELL)
    asked = [f["label"] for f in forms.snapshot(page, a.root).fields]
    assert asked == ["Are you legally authorized to work in United States?", "What are your salary requirements? Please provide a salary range",
                     "If yes, please name them", "Please select one of the options"]   # nothing but another box above the last one


COLGATE = """<div id=rcmJobApplicationCtr><div class=row><div><p>To be eligible for a position with Colgate, you cannot be related to any current employee.</p><p>To your knowledge, are you related to a Colgate employee?</p></div></div>
<div class=row><div class=RCMFormField><label for=a><span class=requiredField>*</span>Indicate Yes or No.</label><div><select id=a><option>No Selection<option>Yes<option>No</select></div></div></div>
<div class=row><h3>Applicant statement</h3></div><div class=row><div class=RCMFormField><label for=b>Please indicate yes or no</label><select id=b><option>No Selection<option>Yes<option>No</select></div></div>
<div class=row><div class=RCMFormField><label for=c>Are you 18?</label><input id=c></div></div><div class=row><div class=RCMFormField><label for=d>Select Yes or No</label><select id=d><option>Yes<option>No</select></div></div></div>"""


def test_a_question_that_stands_above_its_list(form):
    """Colgate-Palmolive. A heading asks nothing, and another question's box isn't this one's question."""
    page, _, a = form
    page.set_content(COLGATE)
    asked = [f["label"] for f in forms.snapshot(page, a.root).fields]
    assert asked == ["To be eligible for a position with Colgate, you cannot be related to any current employee. To your knowledge, are you related to a Colgate employee?",
                     "Please indicate yes or no", "Are you 18?", "Select Yes or No"]


DAIICHI = """<div id=rcmJobApplicationCtr><div class="col-md-4"><div class=RCMFormField><label for=a>Are you over 18?</label><input id=a></div></div><div class="clearfix" style="display:none"></div>
<div class="col-xs-12"><div class="RCMFormField instructionField" role=note><label for=""></label><div>Will you now or in the future require company sponsorship for an employment Visa?</div></div></div><div class="clearfix" style="display:none"></div>
<div class="col-md-4"><div class=RCMFormField><label for=b>*&nbsp;Please select an option</label><div><span><div><div class=sr-only role=status></div><select id=b><option>No Selection<option>Yes<option>No</select></div></span></div></div></div>
<div class="col-xs-12"><div class="RCMFormField instructionField" role=note>1. Are you one of the following? U.S. Citizen</div></div><div class="col-md-4"><div class=RCMFormField><label for=c>* Make Selection Here</label><input id=c></div></div>
<div class="col-xs-12"><div class="RCMFormField instructionField" role=note>Have you applied with us before? If yes, please provide the date.</div></div><div class="col-md-4"><div class=RCMFormField><label for=d>* Yes/No?</label><input id=d></div></div>
<div class="col-xs-12"><div class="RCMFormField instructionField" role=note>Signature section</div></div><div class="col-md-4"><div class=RCMFormField><label for=e>* Yes/No?</label><input id=e></div></div></div>"""


def test_a_question_in_the_note_above_its_box(form):
    """Daiichi Sankyo, Westinghouse, pSemi."""
    page, _, a = form
    page.set_content(DAIICHI)
    assert [f["label"] for f in forms.snapshot(page, a.root).fields] == [
        "Are you over 18?", "Will you now or in the future require company sponsorship for an employment Visa?", "1. Are you one of the following? U.S. Citizen",
        "Have you applied with us before? If yes, please provide the date.", "Yes/No?"]


# The site's own program behind the long form. Its server can't read a resume: the new sections are made and never drawn, the old
# form stays. The file is in the profile by then and the next load has it.
PROGRAM = """<script>
const FORM = {_sections: [], _deltaModel: {}, _model: {getResume: () => file ? {attachmentURL: '/attachmentdownload?attachmentId=1&amp;x=2'} : null}};
window.juic = {Component: {_registry: {'7:': null, '8:': {_events: {}}, '9:': {_events: {_click: [{handler: {}}, {handler: FORM}]}}}}};
const drawn = () => { FORM._sections = sessionStorage.file && location.search.includes('never') ? [{id: '901:'}] : [...document.querySelectorAll('.rcmFormSection')].map((e) => ({id: e.id.replace('section', '')})); };
const plain = draw; draw = () => { plain(); drawn(); };
up = () => { document.getElementById('pop').innerHTML = '<div role=dialog><input type=file name=fileData1></div>'; document.querySelector('#pop input').onchange = (e) => {
  sessionStorage.loads = 0; sessionStorage.file = e.target.files[0].name; document.getElementById('pop').innerHTML = ''; file = sessionStorage.file;
  const broken = () => { plain(); FORM._sections = [{id: '900:'}]; }, how = new URLSearchParams(location.search).get('after');
  if (!how) return broken();
  draw();  // whole and still while the server reads
  fetch('/xi/ajax/remoting/call/plaincall/rcmHybridJobApplicationControllerProxy.getJobApplication.dwr', {method: 'POST'}).then(() => how === 'half' ? broken() : document.body.insertAdjacentHTML('beforeend',
    '<div id=ajaxErrorDialog role=dialog style="position:fixed;inset:0;background:#eee">Error occurred. Please refresh the page and try the action again.<button>OK</button></div>')); }; };
if (sessionStorage.file) { file = sessionStorage.file; rows = {work: [['x', 'y', '', '']], edu: [['STATE UNIVERSITY; CITY COLLEGE']]}; sessionStorage.loads = +sessionStorage.loads + 1; }
draw();
</script>"""


@pytest.fixture
def server(form):
    class Site(BaseHTTPRequestHandler):
        has = b"%PDF-1.4"

        def do_GET(self):
            path, _, query = self.path.partition("?")
            body = {"/portalcareer": (LONG + PROGRAM).encode(), "/attachmentdownload": self.has if query == "attachmentId=1&x=2" else b"?"}.get(path)
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body or b"")

        def do_POST(self):
            time.sleep(2.5 if self.path.endswith("getJobApplication.dwr") else 0)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    form[0].unroute("**/*")
    yield Site, f"http://127.0.0.1:{http.server_port}/portalcareer"
    http.shutdown()
    http.server_close()


def test_a_resume_the_site_cannot_read(form, server):
    """The half-drawn form can be filled, but Apply only ever turns. Opened once more it is whole and has the file."""
    page, ctx, a = form
    page.goto(server[1])
    assert not sf_form._dead(page)
    assert a.prepare(page, ctx)
    assert page.evaluate("[file, sessionStorage.loads, rows.work.length, rows.edu.length]") == ["Resume_Alex.pdf", "1", 2, 2] and not sf_form._dead(page)
    assert not any("画到一半" in p for p in a.check(page, forms.snapshot(page, a.root), ctx))
    page.evaluate("FORM._sections = []")
    assert a.check(page, forms.snapshot(page, a.root), ctx) == ["网站的申请表画到一半坏了，现在按 Apply 什么也发不出去"]


@pytest.mark.parametrize("after", ["half", "error"])
def test_a_resume_the_site_takes_its_time_to_fail_on(form, server, after):
    """L3Harris broke off 8 s after the upload, Daiichi Sankyo and an employer laid "Error occurred" over the form."""
    page, ctx, a = form
    page.goto(f"{server[1]}?after={after}")
    assert a.prepare(page, ctx)
    assert page.evaluate("[file, sessionStorage.loads, rows.work.length, rows.edu.length]") == ["Resume_Alex.pdf", "1", 2, 2] and not sf_form._broke(page)


@pytest.mark.parametrize("has, address, says", [(b"%PDF-1.4 another resume, same name", "", "不是刚传的那份简历"), (b"%PDF-1.4", "?never", "还是坏的")])
def test_a_resume_the_site_cannot_read_and_no_way_on(form, server, has, address, says):
    page, ctx, a = form
    server[0].has = has
    page.goto(server[1] + address)
    with pytest.raises(Failed, match=says):
        a.prepare(page, ctx)


def test_a_page_without_that_program_is_not_broken(form):
    page, ctx, a = form
    page.set_content(LONG)
    assert not sf_form._dead(page) and not any("画到一半" in p for p in a.check(page, forms.snapshot(page, a.root), ctx))


HOME = "https://career5.successfactors.eu"
PRIVACY = f"POST {HOME}/xi/ajax/remoting/call/plaincall/rcmDpcsControllerProxy.getDpcs2Config.dwr"


@pytest.mark.parametrize("sent, form_there, wizard, kept", [
    ([], True, None, True), ([PRIVACY, "POST https://matomo.example/matomo.php"], True, None, True),
    ([PRIVACY, f"POST {HOME}/xi/ajax/remoting/call/plaincall/rcmHybridJobApplicationControllerProxy.applyJob.dwr"], True, None, False),
    ([f"POST {HOME}/portalcareer"], True, None, False), ([f"POST {HOME}/something/new"], True, None, False),  # no telling
    (["POPUP about:blank"], True, None, False), (["POST https://career8.successfactors.com/x"], True, None, False),  # a second window, another of its servers
    (["POST https://careers.acme.com/xi/ajax/remoting/call/plaincall/rcmHybridJobApplicationControllerProxy.applyJob.dwr"], True, None, False),
    ([], False, None, False), ([], True, {"step": 1}, False)])
def test_when_it_is_certain_that_nothing_was_sent(sent, form_there, wizard, kept):
    snap = SimpleNamespace(url=f"{HOME}/portalcareer?x=1", wizard=wizard, buttons=[{"text": "Apply", "dom": "9:_submitBtn"}] if form_there else [])
    assert sf.SuccessFactors().kept_back(snap, sent) is kept and not sf.SuccessFactors().kept_back(None, sent)


def test_what_a_page_sends_and_what_breaks_on_it(form, server):
    page = form[0]
    page.goto(server[1])
    net = forms.traffic(page)
    page.evaluate("() => { fetch('/a?secret=1', {method: 'POST', body: 'x'}).catch(() => 0); fetch('/b').catch(() => 0); navigator.sendBeacon('/c#d'); setTimeout(() => { null.length }, 0); }")
    page.wait_for_timeout(500)
    home = server[1].removesuffix("/portalcareer")
    assert sorted(net.sent) == [f"POST {home}/a", f"POST {home}/c"] and len(net.broke) == 1 and "null" in net.broke[0]


def test_what_the_site_made_of_the_resume_and_nobody_said(form, monkeypatch):
    """An employer's "Current Title" was a role in a club and the "Current Company" a course project. An employer's 130 skills
 had "Strength Training" among them, an interest, and more than 100 are not taken."""
    page, ctx, a = form
    page.set_content("""<div id=rcmJobApplicationCtr><div class=RCMFormField><label for=a>Current Title:</label><input id=a value="Team Leader"></div><div class=RCMFormField><label for=b>Current Company or Employer</label>
      <input id=b value="FLIGHT DATA"></div><div class=RCMFormField><label for=c>Current City</label><input id=c value=Austin></div><div id=k></div><script>
      for (const s of ["Python Programming Language", "Strength Training", "Apache Hive", "R (Programming Language)", "Sales", "Sales", "Fuel Cell"]) { const b = document.createElement("button"); b.className = "x candidateSkillToken";
        b.innerHTML = `<span>x</span><span data-component-name="ObjectStatusTextContainer">${s}</span><span>Informative entry</span>`; b.onclick = () => setTimeout(() => b.remove(), 150); k.append(b); }</script></div>""")
    monkeypatch.setattr(answers, "resume_skills", lambda kind: ["Python", "SQL", "R", "Hive"])
    a._blank_rows(page, ctx)
    a._own_skills(page, ctx)
    assert page.evaluate("[a.value, b.value, c.value]") == ["", "", "Austin"]
    assert page.evaluate(sf_form._SKILLS_JS) == ["Python Programming Language", "Apache Hive", "R (Programming Language)"]


@pytest.mark.parametrize("how, left_first, left_then", [("folded", ["Fuel Cell", "SQL", "Sales"], ["SQL"]), ("stuck", ["Fuel Cell", "SQL", "Sales"], ["Fuel Cell", "SQL", "Sales"])])
def test_a_skill_that_cannot_be_taken_out_does_not_cost_the_job(form, monkeypatch, how, left_first, left_then):
    """In a folded section the click ran into its time limit and the job failed; a click without effect was tried again for
    every name, six minutes and more for 110 of them."""
    page, ctx, a = form
    page.set_content("""<div id=k></div><script>window.stuck = %s;
      for (const s of ["Fuel Cell", "SQL", "Sales"]) { const b = document.createElement("button"); b.className = "candidateSkillToken";
        b.innerHTML = `<span data-component-name="ObjectStatusTextContainer">${s}</span>`; b.onclick = () => window.stuck || b.remove(); k.append(b); }
      if (!window.stuck) k.style.display = "none"; </script>""" % ("true" if how == "stuck" else "false"))
    monkeypatch.setattr(answers, "resume_skills", lambda kind: ["Python", "SQL"])
    began = time.monotonic()
    a._own_skills(page, ctx)
    assert page.evaluate(sf_form._SKILLS_JS) == left_first and time.monotonic() - began < 8
    page.evaluate("() => { k.style.display = '' }")
    said = a.check(page, forms.snapshot(page, a.root), ctx)
    assert page.evaluate(sf_form._SKILLS_JS) == left_then
    assert any("Fuel Cell" in p and "去不掉" in p for p in said) == (how == "stuck"), "it doesn't go out with skills nobody has"


def test_skills_the_site_draws_after_the_resume_was_put_in(form, monkeypatch):
    page, ctx, a = form
    page.set_content("""<div id=k></div><script>
      window.draw = () => { for (const s of ["Fuel Cell", "SQL"]) { const b = document.createElement("button"); b.className = "candidateSkillToken";
        b.innerHTML = `<span data-component-name="ObjectStatusTextContainer">${s}</span>`; b.onclick = () => b.remove(); k.append(b); } }</script>""")
    monkeypatch.setattr(answers, "resume_skills", lambda kind: ["Python", "SQL"])
    a._own_skills(page, ctx)
    page.evaluate("() => draw()")
    assert not any("技能" in p for p in a.check(page, forms.snapshot(page, a.root), ctx))
    assert page.evaluate(sf_form._SKILLS_JS) == ["SQL"]


def test_a_box_that_expects_a_number(form):
    """Aramark: "$16 per hour" stood in the box and "Salary expectations: is a required field" came back."""
    page, ctx, a = form
    page.set_content("""<div id=rcmJobApplicationCtr><label for=a>Salary expectations:</label><input id=a title="Salary expectations:
      Salary expectations: is required (expected a number)"><label for=b>Nickname</label><input id=b title="Nickname: is required"></div>""")
    assert [f["kind"] for f in forms.snapshot(page, a.root).fields] == ["number", "text"]


def test_a_form_that_folds_up_once_it_has_the_resume(form):
    """Drawn anew after the upload, every section folded: "only 1 job (the resume has 2)"."""
    page, ctx, a = form
    page.set_content(LONG)
    page.evaluate("""() => { const was = up; up = (resume) => { was(resume); const i = document.querySelector('#pop input'), then = i.onchange;
      i.onchange = (e) => { then(e); setTimeout(() => { shown = {docs: true}; draw(); }, 720); }; }; }""")
    assert a.prepare(page, ctx)
    assert page.evaluate("[file, rows.work.length, rows.edu.length]") == ["Resume_Alex.pdf", 2, 2]
    assert not page.locator('.rcmFormSectionTopBar[aria-expanded="false"]').count()


# Freeman. The dialog sends the file with a button of its own; the form then names the applicant, not the file
OLDER = """<title>Career Opportunities: Intern (3)</title><form onsubmit="return false"><table>
<tr><th><label>Cover Letter</label></th><td><div id=uploadCoverLetter><a href="#" role=button id="80:_uploadButton" onclick="ask('80')">Click here to attach your Cover Letter</a></div></td></tr>
<tr><th><span class=required>*</span> <label id=l>Resume</label></th><td><div id=uploadResume></div></td></tr></table>
<label for=m>Mobile Phone</label><input id=m><button type=submit id=%s>%s</button></form><div id=pop></div><script>
var kept = '', sent = 0, no = 750, HAS = %s;
function draw() { document.getElementById('uploadResume').innerHTML = kept ? `<div class=candidate_summary><div id="resume_exists_81:" class=resume_exists><a class="link openAttach" href="#" onclick="get('/attachmentdownload?attachmentId=${no}&x=1')">Alex Doe’s Resume (pdf)</a>
  <span id="81:_uploadButton" tabindex=0 role=button aria-required=true onclick="ask('81')">pencil</span></div></div>` : `<a href="#" role=button id="81:_uploadButton" aria-required=true onclick="ask('81')">Click here to attach your Resume</a>`; }
function ask(id) { document.getElementById('pop').innerHTML = '<div role=dialog><p id=said>Upload a file</p><input type=file id=f><button type=button onclick="send(' + id + ')">Upload</button><button type=button>Cancel</button></div>'; }
function send(id) { const f = document.getElementById('f').files[0]; if (!f) return; sent++;
  if (window.refuses) { said.innerText = 'The file is larger than allowed.'; return; }
  said.innerText = 'File is uploaded successfully'; setTimeout(() => { document.getElementById('pop').innerHTML = ''; if (id === 81 && !window.drops) { kept = f.name; no++; } draw(); }, 600); }
kept = HAS; draw(); </script>"""


@pytest.mark.parametrize("has", ["", "older.pdf"])
def test_the_older_form_takes_the_resume_through_its_own_dialog(form, has):
    page, ctx, a = form
    page.set_content(OLDER % ("fbja_apply", "Apply", repr(has)))
    seen = read(page, a)
    assert set(seen) == {"Resume", "Cover Letter", "Mobile Phone"} and seen["Resume"]["required"] and not seen["Cover Letter"]["required"]
    assert bool(seen["Resume"]["value"]) == bool(has) and a.submit_button(forms.snapshot(page, a.root))["dom"] == "fbja_apply"
    assert a.prepare(page, ctx), "also over the one an earlier application left: it may be another resume"
    assert page.evaluate("[kept, sent]") == ["Resume_Alex.pdf", 1] and read(page, a)["Resume"]["value"] == "Alex Doe’s Resume (pdf)"
    a.prepare(page, ctx)
    assert page.evaluate("sent") == 1


@pytest.mark.parametrize("has, said", [("older.pdf", "还是原来那份"), ("", "网页上还是没有")])
def test_the_older_form_that_keeps_the_resume_of_an_earlier_application(form, has, said):
    """The window closed and "Alex Doe's Resume (pdf)" stood there as before: only the number of the file tells them apart."""
    page, ctx, a = form
    page.set_content(OLDER % ("fbja_apply", "Apply", repr(has)))
    page.evaluate("window.drops = true")
    with pytest.raises(Failed, match=said):
        a.prepare(page, ctx)


def test_the_profile_before_the_older_form_is_not_given_the_resume(form):
    """There the site would write a profile of its own from the file."""
    page, ctx, a = form
    page.set_content(OLDER % ("next", "Next", "''"))
    assert set(read(page, a)) == {"Mobile Phone"} and a.submit_button(forms.snapshot(page, a.root)) is None


def test_a_file_the_older_form_refuses(form, monkeypatch):
    page, ctx, a = form
    page.set_content(OLDER % ("fbja_apply", "Apply", "''"))
    page.evaluate("window.refuses = true")
    wait = page.wait_for_timeout
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: wait(min(ms, 20)))
    with pytest.raises(Failed, match="larger than allowed"):
        a.prepare(page, ctx)
