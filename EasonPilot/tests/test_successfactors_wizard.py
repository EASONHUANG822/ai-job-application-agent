"""SuccessFactors' newer application (ui5.py, ats_successfactors_wizard.py): a small copy of its five steps as seen at several employers with a fictional applicant. Nothing goes online."""
import re
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import resume
from jobagent.apply import ats_successfactors_wizard as wizard
from jobagent.apply import audit, forms, ui5
from jobagent.apply.adapters import Failed, click_button
from jobagent.apply.ats_successfactors import SuccessFactors

DATA = {"experience": [{"company": "Acme", "title": "Data Intern", "location": "Austin, TX", "start": "2026-04", "end": "2026-07", "bullets": ["Built a map."]}],
        "education": [{"school": "State University", "degree": "M.S.", "level": "master", "field": "Statistics", "start": "2026-08", "end": "2099-12"},
                      {"school": "City College", "degree": "B.S.", "level": "bachelor", "field": "Mathematics", "start": "2020-09", "end": "2024-06"}]}

PAGE = r"""<title>Job Application</title><style>[ui5-wizard-step]:not([selected]){display:none} [ui5-input],[ui5-textarea],[ui5-date-picker],[ui5-checkbox],[ui5-radio-button],[ui5-file-uploader],[ui5-button]{display:inline-block;min-width:20px;min-height:16px}
#skip{display:block;height:0;overflow:hidden} #skip:focus{height:40px} [ui5-dialog]:not([open]){display:none}</style>
<a id=skip href="#main">Skip to main content</a><input type=search aria-label="Search jobs"><div id=app></div><div id=foot></div><div id=dlg></div><script>
let sent = 0, uploads = 0, jobs = 0, schools = [['made up', 'Business Communication; Machine Learning'], ['x', 'y'], ['z', 'w']];
const SCHOOLS = ['Alpha College', 'State University', 'State University of Ohio', 'Other - Not Listed'];
const el = (name, make) => customElements.define(name + '-test', class extends HTMLElement {
  connectedCallback() { if (this.shadowRoot) return; this.setAttribute(name, ''); const r = this.attachShadow({mode: 'open'}); make(this, r); } });
el('ui5-button', (e, r) => { r.innerHTML = '<button><slot></slot></button>'; e.disabled = e.hasAttribute('off'); r.querySelector('button').disabled = e.disabled; });
const typed = (e, r, tag) => { r.innerHTML = `<${tag}></${tag}><slot></slot>`; const i = r.querySelector(tag); i.value = e.value = e.getAttribute('value') || ''; e.required = e.hasAttribute('required'); e.valueState = 'None'; return i; };
el('ui5-input', (e, r) => { const i = typed(e, r, 'input'); const list = e.getAttribute('list'); e.open = false; e.showSuggestions = false;
  const show = (all) => { e.querySelectorAll('[ui5-suggestion-item]').forEach((x) => x.remove()); for (const t of all) { const s = document.createElement('div'); s.setAttribute('ui5-suggestion-item', ''); s.textContent = t;
      s.style = 'display:block'; s.onclick = () => { const was = e.taken; i.value = e.value = t; e.taken = t; show([]); e.open = false; next(); }; e.append(s); } };
  if (list) { const b = document.createElement('ui5-button-test'); b.textContent = 'v'; e.append(b); b.addEventListener('click', () => { e.open = true; setTimeout(() => show(SCHOOLS.slice(0, 2)), 300); }); }
  i.oninput = () => { e.value = i.value; e.taken = ''; if (list) { e.open = true; setTimeout(() => show(SCHOOLS.filter((s) => i.value && s.toLowerCase().includes(i.value.toLowerCase()))), 200); } }; i.onchange = next; i.onblur = () => { e.open = false; };
  i.onkeydown = (k) => { if (k.key === 'Escape') { show([]); e.open = false; } }; });
el('ui5-textarea', (e, r) => { const i = typed(e, r, 'textarea'); i.oninput = () => { e.value = i.value; }; });
el('ui5-date-picker', (e, r) => { const i = typed(e, r, 'input'); e.formatPattern = 'MMM d, y'; i.onchange = () => { const ok = /^[A-Z][a-z]{2} \d{1,2}, \d{4}$/.test(i.value) || !i.value; e.value = i.value; e.valueState = ok ? 'None' : 'Negative'; next(); }; });
const box = (kind) => (e, r) => { r.innerHTML = '<div style="width:20px;height:16px">o</div>'; e.checked = false; e.required = e.hasAttribute('required'); e.text = e.getAttribute('words') || ''; e.name = e.getAttribute('group') || '';
  e.addEventListener('click', () => { if (kind === 'radio') document.querySelectorAll('[ui5-radio-button]').forEach((o) => { if (o.name === e.name) o.checked = false; }); e.checked = kind === 'radio' || !e.checked; next(); }); };
el('ui5-checkbox', box('check')); el('ui5-radio-button', box('radio'));
el('ui5-file-uploader', (e, r) => { r.innerHTML = '<input type=file>'; e.required = true; r.querySelector('input').onchange = (ev) => { const name = ev.target.files[0].name; ev.target.value = '';
  const go = () => { document.querySelector('#dlg').innerHTML = '<div ui5-dialog open>Uploading your Resume. Please wait while we upload</div>'; document.querySelector('#dlg div').open = true; uploads++;
    setTimeout(() => { document.querySelector('#dlg').innerHTML = ''; put(name); setTimeout(next, 300); }, 600); };
  if (!document.querySelector('[ui5-upload-collection-item]')) return go();
  document.querySelector('#dlg').innerHTML = '<div ui5-dialog open>Uploading your resume again will overwrite the prefilled data in your application. Do you wish to proceed?<ui5-button-test>Yes</ui5-button-test><ui5-button-test>Cancel</ui5-button-test></div>';
  document.querySelector('#dlg div').open = true; document.querySelector('#dlg ui5-button-test').addEventListener('click', go); }; });
const put = (name) => { const c = document.querySelector('[ui5-upload-collection]'); c.querySelectorAll('[ui5-upload-collection-item]').forEach((x) => x.remove());
  const i = document.createElement('div'); i.setAttribute('ui5-upload-collection-item', ''); i.fileName = name; i.uploadState = 'Complete'; i.textContent = name; c.append(i); };
const item = (label, inside, req) => `<div ui5-form-item><span ui5-label ${req ? 'required' : ''}>${label}${req ? '*' : ''}</span>${inside}</div>`;
const input = (label, value = '', req = true, list = '') => item(label, `<ui5-input-test accessible-name="${label}" value="${value}" ${req ? 'required' : ''} ${list && 'list=1'}></ui5-input-test>`, req);
const day = (label, req = true) => item(label, `<ui5-date-picker-test accessible-name="${label}" ${req ? 'required' : ''}></ui5-date-picker-test>`, req);
const entries = (title, n, inside) => `<ui5-button-test accessible-name="Add ${title}">Add</ui5-button-test>` + [...Array(n).keys()].map((i) => `<div><div><span ui5-title>${title} ${i + 1}</span>
  <ui5-button-test accessible-name="Delete ${title} ${i + 1}">Delete</ui5-button-test></div><div ui5-form>${inside(i)}</div></div>`).join('') + (n ? '<ui5-button-test>Add</ui5-button-test>' : '');
const STEPS = [['Getting Started', () => `<div ui5-form-item><span ui5-label required>Resume/CV*</span></div><div ui5-form-item>Supported formats: pdf</div><div ui5-form-item><div ui5-upload-collection style="min-height:20px"><ui5-file-uploader-test accept=".pdf"></ui5-file-uploader-test></div></div>`],
  ['Profile Information', () => input('Last Name', 'Rivera') + item('Opt in to receive SMS communications', '<ui5-checkbox-test required></ui5-checkbox-test>', true)],
  ['Work Experience', () => entries('Employment', jobs, () => input('Company Name') + input('Job Title') + day('Start Date'))],
  ['Education', () => entries('Education', schools.length, (i) => input('School', schools[i][0], true, 'list') + input('If you selected Other, please enter the school name.', '', false) + input('Major', schools[i][1], false))],
  ['Job-Specific Information *', () => item('Are you enrolled?', '<ui5-radio-button-test group=g words=Yes></ui5-radio-button-test><ui5-radio-button-test group=g words=No></ui5-radio-button-test>', true) +
    `<div ui5-form-item><details><summary>IMPORTANT</summary>Employment is at will.</details></div>` + item('I Accept', '<ui5-checkbox-test required></ui5-checkbox-test>', true)],
  ['Review', () => '']];
let at = 0;
const step = () => document.querySelector('[ui5-wizard-step][selected]');
const all = (s) => [...step().querySelectorAll(s)];
function draw(i) { step().innerHTML = STEPS[i][1](); buttons(); step().querySelectorAll('ui5-button-test').forEach((b) => b.addEventListener('click', () => {
    const add = b.textContent === 'Add', edu = /Education/.test(STEPS[i][0]), n = +((b.getAttribute('accessible-name') || '').match(/\d+$/) || [0])[0]; if (b.closest('[ui5-input]')) return;
    if (add) edu ? schools.push(['', '']) : jobs++; else if (edu) schools.splice(n - 1, 1); else jobs--; draw(i); })); }
document.querySelector('#app').innerHTML = STEPS.map(([t], i) => `<div ui5-wizard-step title-text="${t}"></div>`).join('');
document.querySelectorAll('[ui5-wizard-step]').forEach((s, i) => { s.titleText = STEPS[i][0]; s.selected = false; });
function go(i) { document.querySelectorAll('[ui5-wizard-step]').forEach((s, j) => { s.selected = i === j; s.toggleAttribute('selected', i === j); }); at = i; if (!step().innerHTML) draw(i);
  if (i === 5) step().innerHTML = '<div ui5-panel>' + answers() + '</div>'; buttons(); document.querySelector('#skip').focus(); }
const ready = () => at === 0 ? !!step().querySelector('[ui5-upload-collection-item]') : all('[required]').filter((e) => e.localName.endsWith('-test') && !/checkbox/.test(e.localName)).every((e) => e.getAttribute('list') ? e.taken : e.value && e.valueState !== 'Negative')
  && (at !== 4 || all('[ui5-radio-button]').some((r) => r.checked) && all('[ui5-checkbox]')[0].checked);
function buttons() { document.querySelector('#foot').innerHTML = (at && at < 5 ? '<ui5-button-test>Previous</ui5-button-test>' : '') + (at === 5 ? '<ui5-button-test>Edit</ui5-button-test><ui5-button-test>Edit</ui5-button-test><ui5-button-test>Apply</ui5-button-test>' : `<ui5-button-test ${ready() ? '' : 'off'}>Next</ui5-button-test>`);
  document.querySelectorAll('#foot ui5-button-test').forEach((b) => b.addEventListener('click', () => { if (b.disabled) return; if (b.textContent === 'Next') go(at + 1); if (b.textContent === 'Previous') go(at - 1); if (b.textContent === 'Apply') sent++; })); }
function next() { const b = [...document.querySelectorAll('#foot ui5-button-test')].find((x) => x.textContent === 'Next'); if (!b) return; b.disabled = !ready(); b.shadowRoot.querySelector('button').disabled = b.disabled; }
function answers() { const out = []; document.querySelectorAll('[ui5-wizard-step] [ui5-form-item]').forEach((i) => { const l = i.querySelector('[ui5-label]'); if (!l) return; const e = [...i.children].find((c) => c !== l && c.localName.endsWith('-test')); if (!e) return;
    const said = /radio/.test(e.localName) ? ([...i.querySelectorAll('[ui5-radio-button]')].find((r) => r.checked) || {}).text : /checkbox/.test(e.localName) ? (e.checked ? 'Yes' : 'No') : e.value;
    out.push(`<div ui5-form-item><span ui5-label>${l.textContent}</span><span>${said || ''}</span></div>`); }); return out.join(''); }
go(0);</script>"""


@pytest.fixture
def form(monkeypatch, tmp_path):
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    pdf = tmp_path / "Resume_Alex.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    ctx = SimpleNamespace(resume_pdf=pdf, row={"id": "1", "company": "Acme", "resume": "X"}, qa=[], seen=[], dialog_upload=False, reviewer=None)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.route("**/*", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        page.goto("https://career55.sapsf.eu/portalcareer?x=1#/ja")
        yield page, ctx, SuccessFactors()
        browser.close()


def read(page, a):
    return {f["label"]: f for f in forms.snapshot(page, a.root).fields}


def press_next(page, a):
    was = forms.page_signature(page)
    b = a.next_button(forms.snapshot(page, a.root))
    assert b, "Next is grey"
    click_button(page, b)
    page.wait_for_timeout(300)
    assert forms.page_signature(page) != was, "the press did nothing"


def put(page, a, label, value):
    f = read(page, a)[label]
    err = forms.fill_field(page, f, value, lambda v: None)
    return f, err


def test_five_steps_up_to_the_button_that_sends(form):
    page, ctx, a = form
    snap = forms.snapshot(page, a.root)
    assert (snap.wizard["at"], snap.wizard["of"], snap.wizard["title"]) == (1, 6, "Getting Started")
    assert [(f["label"], f["kind"], f["required"]) for f in snap.fields] == [("Resume/CV", "file", True)], "the search box is not a question"
    assert a.next_button(snap) is None and a.submit_button(snap) is None

    assert a.prepare(page, ctx)
    assert read(page, a)["Resume/CV"]["value"] == "Resume_Alex.pdf" and page.evaluate("uploads") == 1
    assert not a.prepare(page, ctx), "the resume goes up once"
    press_next(page, a)

    now = read(page, a)
    assert now["Last Name"]["value"] == "Rivera" and not now["Opt in to receive SMS communications"]["required"]
    assert "|Profile Information|" in forms.page_signature(page)
    press_next(page, a)

    # no job is listed yet, so the step has no question: prepare() is asked all the same
    snap = forms.snapshot(page, a.root)
    assert not snap.fields and a.handle_auth(page, snap, ctx)
    assert [k for k in read(page, a)] == ["Work Experience 1 — Company Name", "Work Experience 1 — Job Title", "Work Experience 1 — Start Date"]
    assert a.check(page, forms.snapshot(page, a.root), ctx), "Next is still grey: said, not passed over"
    for label, v in (("Company Name", "Acme"), ("Job Title", "Data Intern"), ("Start Date", "04/01/2026")):
        assert put(page, a, f"Work Experience 1 — {label}", v)[1] is None
    assert read(page, a)["Work Experience 1 — Start Date"]["value"] == "Apr 1, 2026"
    press_next(page, a)

    assert a.prepare(page, ctx)
    now = read(page, a)
    assert sum(k.endswith("— School") for k in now) == 2 and not any(f["value"] for f in now.values()), "what the site read is gone"
    f = now["Education 1 — School"]
    forms.load_dropdown_options(page, [f])
    assert f["kind"] == "combobox" and f["options"] == ["Alpha College", "State University"]
    assert put(page, a, "Education 1 — School", "State University")[1] is None
    f, err = put(page, a, "Education 2 — School", "City College")
    assert (err, f["picked"], read(page, a)["Education 2 — School"]["value"]) == (None, "Other - Not Listed", "Other - Not Listed"), "never another school"
    assert a.check(page, forms.snapshot(page, a.root), ctx) == []
    now = read(page, a)
    assert now["Education 2 — If you selected Other, please enter the school name."]["value"] == "City College"
    assert now["Education 1 — If you selected Other, please enter the school name."]["value"] == ""
    press_next(page, a)

    assert a.prepare(page, ctx), "the statement is unfolded, so it is read"
    now = read(page, a)
    assert now["Are you enrolled?"]["options"] == ["Yes", "No"] and "at will" in now["I Accept"]["terms"]
    assert put(page, a, "Are you enrolled?", "Yes")[1] is None and put(page, a, "I Accept", True)[1] is None
    ctx.seen = [{"label": f["label"], "kind": f["kind"], "value": audit.shown(f)} for f in read(page, a).values()]
    press_next(page, a)

    snap = forms.snapshot(page, a.root)
    assert a.next_button(snap) is None and a.submit_button(snap)["text"] == "Apply" and a.back_button(snap)["text"] == "Edit"
    assert a.check_before_submit(page, ctx) == []
    ctx.seen[0]["value"] = "No"
    assert "Are you enrolled?" in a.check_before_submit(page, ctx)[0], "Review says something else than what was filled"
    assert page.evaluate("sent") == 0


def test_a_draft_s_resume_is_replaced(form):
    page, ctx, a = form
    page.evaluate("put('Resume_Alex.pdf'); next()")  # the same name: maybe another resume
    assert a.prepare(page, ctx)
    assert page.evaluate("uploads") == 1 and read(page, a)["Resume/CV"]["value"] == "Resume_Alex.pdf"


@pytest.mark.parametrize("pattern,text", [("MMM d, y", "Apr 1, 2026"), ("MM/dd/yyyy", "04/01/2026"), ("dd.MM.yyyy", "01.04.2026"), ("M/d/yy", "4/1/26"), ("MMMM dd, YYYY", "April 01, 2026")])
def test_dates_are_written_the_way_the_box_shows_them(pattern, text):
    assert ui5.written_date(pattern, 4, 1, 2026) == text


def test_apply_is_the_send_button_on_the_last_step_only():
    apply = {"id": "b1", "text": "Apply", "ui5": True, "disabled": False, "auto": "", "tag": "x", "href": "", "dom": "", "overlay": False}
    assert wizard.submit_button(SimpleNamespace(wizard={"at": 2, "of": 5}, buttons=[apply])) is None
    assert wizard.submit_button(SimpleNamespace(wizard={"at": 5, "of": 5}, buttons=[apply])) is apply


def test_a_list_that_shows_each_entry_twice(form):
    """"USD USD", the second one drawn by the entry itself."""
    page, ctx, a = form
    page.set_content("""<div data-ja-id=f9 ui5-select></div><script>const e = document.querySelector('[ui5-select]'); e.innerHTML = '<div><div ui5-option>AED</div><div ui5-option>CAD</div></div>';
      for (const t of ['Not Selected', 'CAD', 'USD', 'USN']) { const o = document.createElement('div'); o.setAttribute('ui5-option', ''); o.textContent = t;
        o.attachShadow({mode: 'open'}).innerHTML = `<slot></slot> <span>${t}</span>`; o.onclick = () => { window.took = t; }; e.append(o); }</script>""")
    f = {"id": "f9", "ui5": "ui5-select", "kind": "combobox", "label": "Currency", "options": ["Not Selected", "CAD", "USD", "USN"]}
    assert ui5.pick(page, f, "USD", False) is None and page.evaluate("window.took") == "USD"


WIDE = """<div id=app></div><script>
customElements.define('ui5-radio-button-wide', class extends HTMLElement { connectedCallback() { this.checked = false; this.style = 'display:block;width:900px;height:30px';
  this.attachShadow({mode: 'open'}).innerHTML = '<div class=ROOT style="display:inline-flex;height:30px"><div class=INNER style="width:22px;height:22px;margin:4px">o</div><span>' + this.title + '</span></div>';
  this.shadowRoot.firstChild.onclick = () => { document.querySelectorAll('ui5-radio-button-wide').forEach((o) => { o.checked = o === this && !STUCK; }); }; } });
app.innerHTML = '<ui5-radio-button-wide data-ja-id=a title=Yes></ui5-radio-button-wide><ui5-radio-button-wide data-ja-id=b title=No></ui5-radio-button-wide>';</script>"""


@pytest.mark.parametrize("inner, stuck, said", [("ui5-radio-inner", "false", None), ("other", "false", None), ("ui5-radio-inner", "true", "点了，没有选上")])
def test_a_radio_button_as_wide_as_the_form_is_clicked_on_its_circle(inner, stuck, said):
    """Four questions stayed empty, the click fell on the blank right of the words."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(WIDE.replace("INNER", inner).replace("STUCK", stuck))
        f = {"id": "a", "kind": "buttons", "label": "Are you enrolled?", "options": ["Yes", "No"], "option_ids": ["a", "b"]}
        for value, want in (("Yes", [True, False]), ("No", [False, True])):
            assert ui5.fill(page, f, value, None) == said
            assert page.evaluate("[...document.querySelectorAll('ui5-radio-button-wide')].map((e) => e.checked)") == (want if said is None else [False, False])
        browser.close()


@pytest.mark.parametrize("step, company, own", [
    ("Snohomish County PUD Work Experience", "Snohomish County PUD", True), ("Acme Work Experience", "The Acme Company, Inc.", True),
    ("Work Experience", "Snohomish County PUD", False), ("Previous Employment", "Acme", False), ("County Work Experience", "Snohomish County PUD", False),
    ("Work Experience", "Work & Co", False), ("Current Employment", "Current", False), ("Work Experience", None, False), ("Work Experience", "", False), (None, "Acme", False)])
def test_a_step_about_jobs_at_this_very_employer(step, company, own):
    assert wizard._names_the_employer(step, company) == own


@pytest.mark.parametrize("title, company, own", [
    ("Work Experience with Precision / Grey Wolf or Affiliates", "Precision Drilling Corporation", True), ("Snohomish County PUD Work Experience", "Snohomish County PUD", True),
    ("Previous Employment with us", "Acme", True), ("Employment at our company", "Acme", True), ("Prior Employment with the Company", "Acme", True),
    ("Work Experience at The Acme Company", "The Acme Company, Inc.", True), ("PREVIOUS EMPLOYMENT WITH US (IF ANY)", "Acme", True),
    ("Previous Employment", "Precision Drilling Corporation", False), ("Work Experience with other employers", "Other World Computing", False),
    ("Work Experience with US companies", "Acme", False), ("Work Experience with the company you work for now", "Acme", False),
    ("Employment for the last 10 years", "Acme", False), ("Work Experience with Acme competitors", "Borealis", False), ("Work Experience", "", False), (None, None, False)])
def test_a_list_for_jobs_at_this_very_employer(title, company, own):
    assert wizard.about_this_employer(title, company) == own


TITLES = "document.querySelectorAll('[ui5-wizard-step]')"


def test_jobs_at_this_very_employer_are_left_out(form):
    """Three of the applicant's jobs were opened under "Snohomish County PUD Work Experience"; "Previous Employment" comes after it."""
    page, ctx, a = form
    ctx.row["company"] = "Borealis"
    page.evaluate(f"jobs = 2; {TITLES}[2].titleText = 'Borealis Work Experience'; {TITLES}[3].titleText = 'Previous Employment'; go(2)")
    assert any(label.startswith("Work Experience 2") for label in read(page, a))
    assert a.prepare(page, ctx)
    assert read(page, a) == {} and page.evaluate("jobs") == 0
    assert not a.prepare(page, ctx) and not a.check(page, forms.snapshot(page, a.root), ctx), "an empty step is all it wants"


def test_the_only_list_of_jobs_is_filled_whatever_it_is_called(form):
    page, ctx, a = form
    ctx.row["company"] = "Borealis"
    page.evaluate(f"jobs = 2; {TITLES}[2].titleText = 'Borealis Work Experience'; go(2)")
    assert a.prepare(page, ctx) and page.evaluate("jobs") == 1


def test_a_job_the_applicant_has_had_there_is_not_left_out(form):
    page, ctx, a = form  # the resume's own job is at Acme
    page.evaluate(f"jobs = 1; {TITLES}[2].titleText = 'Acme Work Experience'; {TITLES}[3].titleText = 'Previous Employment'; go(2)")
    with pytest.raises(Failed, match="请自己填"):
        a.prepare(page, ctx)
    assert page.evaluate("jobs") == 1
