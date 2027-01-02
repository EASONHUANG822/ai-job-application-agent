"""SuccessFactors' older portal, "My Candidate Profile" before the application (ats_successfactors_profile.py): a small copy of the page as seen at
Belden with a fictional applicant. Nothing goes online."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, resume
from jobagent.apply import answers, forms, runner
from jobagent.apply import ats_successfactors_profile as profile
from jobagent.apply import ats_successfactors_form as sf_form
from jobagent.apply.adapters import Failed
from jobagent.apply.ats_successfactors import SuccessFactors, _stage
from test_reuse import LLM, ROW, _own_cache, browser  # noqa: F401

DATA = {"experience": [{"company": "Acme", "title": "Data Intern", "location": "Austin, TX", "start": "2026-04", "end": "2026-07", "bullets": ["Built a map."]},
                       {"company": "Globex", "title": "Analyst Intern", "location": "Austin, TX", "start": "2024-06", "end": "2024-09", "bullets": ["Read reports."]}],
        "education": [{"school": "State University", "degree": "M.S.", "level": "master", "field": "Statistics", "start": "2026-08", "end": "2099-12"},
                      {"school": "City College", "degree": "B.S.", "level": "bachelor", "field": "Mathematics", "start": "2020-09", "end": "2024-06"}]}

# The page's own script, after the site's: a list is drawn anew for every change and gives all ids anew; a row that is taken out stays with "Undo";
# a new one goes on top; a saved one is shut. "set" is what the test wants the page to be like
PAGE = r"""<title>Career Opportunities: My Candidate Profile</title><style>.shut{display:none} .attachment_lg{display:inline-block;width:20px;height:20px}</style>
<div id=rcmCareerLangDropDown class=rcmCareerLangDropDown><span>Language</span><a href="javascript:void(0)" role=combobox aria-haspopup=true title=Language aria-label=Language onclick="touched++">English US</a></div>
<div id=page style="height:330px;overflow:auto"></div><div id=pop></div><script>
var n = 100, touched = 0, uploads = 0, clicked = 0, wrong = '', file = '', number = 413455, next = 0;
var set = Object.assign({required: true, file: '', first: true, read: 400, refuse: 0, stuck: false}, %s);
var KINDS = ['', 'Public', 'Private'], LEVELS = ['', 'High School', 'University/College'];
var work = set.work || [], edu = set.edu || [];
const id = () => `${++n}:`, esc = (v) => (v || '').replace(/"/g, '&quot;');
const ROWS = { work: () => work, edu: () => edu };
function box(list, i, label, key, need) { const r = ROWS[list]()[i], k = id();
  return `<tr><td><label for="${k}x">${label}${need ? '<span class=required>*</span>' : ''}</label></td><td><input type=text id="${k}" aria-label="${label}" ${need ? 'aria-required=true' : ''} value="${esc(r[key])}" oninput="ROWS.${list}()[${i}]['${key}'] = this.value"></td></tr>`; }
customElements.define('ui5-date-picker-test', class extends HTMLElement { connectedCallback() { const r = this.attachShadow({mode: 'open'}); r.innerHTML = '<input>'; const i = r.firstChild;
  i.value = this.getAttribute('value'); i.onchange = () => { this.setAttribute('value', i.value); ROWS.work()[this.dataset.i][this.dataset.key] = i.value; }; } });
function day(list, i, label, key) { const k = id();
  return `<tr><td><label for="${k}">${label}<span class=required>*</span></label></td><td><div id="${k}_datepicker" class=datePicker><ui5-date-picker-test style="display:inline-block" title="${label}" format-pattern="MM/dd/yyyy" required value="${ROWS[list]()[i][key] || ''}" data-i=${i} data-key=${key}></ui5-date-picker-test></div></td></tr>`; }
function pick(list, i, label, key, options) { const r = ROWS[list]()[i], k = id();
  return `<tr><td><label for="${k}">${label}<span class=required>*</span></label></td><td><select id="${k}" required onchange="ROWS.${list}()[${i}]['${key}'] = this.value">${options.map((o) => `<option ${o === r[key] ? 'selected' : ''}>${o}</option>`).join('')}</select></td></tr>`; }
function row(list, i) { const r = ROWS[list]()[i], k = id(), live = ROWS[list]().filter((x) => !x.gone);
  const fields = list === 'work' ? box(list, i, 'Company Name', 'company', true) + day(list, i, 'From Date', 'from') + day(list, i, 'End Date', 'end') + box(list, i, 'Title', 'title', true) + pick(list, i, 'Type of Company', 'type', KINDS)
    : pick(list, i, 'Education Type', 'type', LEVELS) + box(list, i, 'Institution', 'school', false);
  return `<div id="${k}NEW_ROW_${i}"><div id="${k}_row" class="bg_info bgElem"><div class=sr-only>Entry ${i + 1} of ${live.length}</div><div class="opposite_floats${r.gone ? ' strikethrough' : ''}"><h4><span id="${k}_primaryTitle">${esc(r.company || r.school)}</span></h4>
    <span class=deleteUndo>${r.gone ? 'Undo' : 'Remove'}</span>` + (r.gone ? `<a class="undo_button sapIcon" title=Undo onclick="ROWS.${list}()[${i}].gone = false; draw()">u</a>`
      : `<a tabindex=0 role=button class="delete_button sapIcon" onclick="if (!set.stuck) { ROWS.${list}()[${i}].gone = true; draw(); }">x</a>`) + `</div>
    <a role=button tabindex=0 id="${k}_detailBtn" aria-expanded=${!r.shut} onclick="ROWS.${list}()[${i}].shut = !${!!r.shut}; draw()">Details</a><div class="${r.shut ? 'shut' : ''}"><table>${fields}</table></div></div></div>`; }
function list(name, kind) { const rows = ROWS[kind] ? ROWS[kind]() : [], k = id();
  return `<div id="portlet_${k}" class="sfCollapse fd-panel" aria-label="${name}" role=region><span role=heading>${name}</span><span class="globalFloatRight topBar_right"><span><a id="${k}_link" href="javascript:void(0);" role=button onclick="add('${kind}')">+ Add</a></span></span>
    <div>${rows.length ? rows.map((r, i) => row(kind, i)).join('') : '<div class="bg_info empty">There are no items in this section.</div>'}</div></div>`; }
function add(kind) { if (ROWS[kind]) { ROWS[kind]().unshift({}); draw(); } else wrong += 'added ' + kind; }
function upper(what, need, has) { const k = id();
  return `<div><div class=candidate_summary><table><tr><td>${need ? '<span class=required>*</span>' : ''}</td><td>` + (has
    ? `<a id="${k}_fileImg" class=attachment_lg></a><div id="resume_exists_${k}" class=resume_exists><a class="link openAttach" id="${k}" href="javascript:void(0);" onclick="get('/attachmentdownload?attachmentId=${number}&amp;x=1')">Alex Doe’s ${what} (pdf)</a>
       <span id="${k}_uploadButton" role=button tabindex=0 aria-required=${need} aria-label="Update ${what}" onclick="ask('${what}')">pencil</span></div>`
    : `<a id="${k}_fileImg" class=attachment_lg aria-label="Upload ${what}" aria-required=${need} onclick="ask('${what}')"></a><div id="resume_empty_${k}"><span>Your ${what} is not on file.</span>
       <div><a role=button tabindex=0 id="${k}_uploadButton" aria-required=${need} onclick="ask('${what}')">Click here to attach your ${what}</a></div></div>`) + `</td></tr></table></div></div>`; }
function draw() { document.getElementById('page').innerHTML = `<h1>My Candidate Profile</h1><p id=errors>${wrong}</p><table><tr><td><label for="${n + 1}:">First Name:<span class=required>*</span></label><input type=text id="${id()}" value=Alex></td>
  <td><div class="candProfileUpperRight">${upper('Resume', set.required, file)}${upper('Cover Letter', false, '')}</div></td></tr></table><div class="profileLowerLayout">
  ${list('What is your previous work experience?', 'work')}${list('What is your educational background?', 'edu')}${list('What are your language abilities?', 'lang')}</div><button type=button onclick="go()">Next</button>`; }
function ask(what) { clicked++; const k = id(); document.getElementById('pop').insertAdjacentHTML('beforeend', `<div role=dialog id="${k}wrapper" class=rcmUpload style="position:fixed;inset:0;background:#fff"><h2>Upload ${what}</h2><p class=said>The first step in creating your profile is to upload your resume.</p>
  <form onsubmit="return false"><label for="${k}f">Choose File</label><input type=file id="${k}f"></form><button type=button onclick="send(this, '${what}')">Upload</button><button type=button onclick="this.parentElement.remove()">Cancel</button></div>`); }
document.addEventListener('keydown', (e) => { const all = document.querySelectorAll('#pop [role=dialog]'); if (e.key === 'Escape' && all.length) all[all.length - 1].remove(); });
function send(button, what) { const d = button.parentElement, f = d.querySelector('input').files[0]; if (!f) return; uploads++;
  if (set.refuse >= uploads) { setTimeout(() => d.remove(), 200); return; }
  d.querySelector('.said').innerText = 'File is uploaded successfully'; setTimeout(() => { d.remove();
    setTimeout(() => { file = f.name; number++; set.file = file;
      work.forEach((r) => { r.gone = true; }); edu.forEach((r) => { r.gone = true; });
      work.push({company: 'Acme; Acme Labs', title: 'Data Intern', from: '04/01/2026', end: '07/31/2026'}, {company: 'GLOBEX', title: 'Analyst', from: '06/01/2024', end: '09/30/2024'},
                {company: 'State University (course project)', title: '', from: '11/01/2026', end: ''});
      edu.push({school: 'STATE UNIVERSITY, Austin; CITY COLLEGE'}, {school: 'CITY COLLEGE, Austin'}, {school: ''}); draw(); }, set.read); }, 200); }
function go() { next++; const live = (l) => l.filter((r) => !r.gone); wrong = '';
  if (set.required && !file) wrong = 'Resume: field is required.';
  else if (live(work).some((r) => !(r.company && r.title && r.from && r.end && r.type)) || live(edu).some((r) => !r.type)) wrong = 'Please correct the errors below.';
  if (wrong) { draw(); return; }
  const k = id();
  document.title = 'Career Opportunities: Intern (7)';
  document.getElementById('page').innerHTML = `<h1>Career Opportunities: Intern (7)</h1><form onsubmit="return false"><table><tr><th>* <label>Resume/CV</label></th><td><div id=uploadResume><div class=resume_exists>
    <a class=openAttach onclick="get('/attachmentdownload?attachmentId=${number}&amp;x=1')">Alex Doe’s Resume (pdf)</a><span id="${k}_uploadButton" role=button aria-required=true onclick="again()">pencil</span></div></div></td></tr></table>
    <label for=city>City</label><input id=city><button type=submit id=fbja_apply onclick="window.applied = true">Apply</button></form>`; }
function again() { const k = id(); document.getElementById('pop').innerHTML = `<div role=dialog><input type=file id="${k}f"><button type=button onclick="if (this.previousSibling.files[0]) { uploads++; number++; this.parentElement.remove(); document.querySelector('#uploadResume .openAttach').setAttribute('onclick', 'attachmentId=' + number); }">Upload</button></div>`; }
file = set.file; draw(); if (!file && set.first && set.required) { ask('Resume'); clicked = 0; } </script>"""


def page_like(**kw):
    import json
    return PAGE % json.dumps(kw)


SAVED = {"file": "older.pdf",  # left by an earlier visit, with the rows the site had made up
         "work": [{"company": "Acme", "title": "Data Intern", "from": "04/01/2026", "end": "07/31/2026", "type": "Public", "shut": True},
                  {"company": "GLOBEX", "title": "Analyst", "from": "06/01/2024", "end": "09/30/2024", "type": "Private", "shut": True},
                  {"company": "State University (course project)", "title": "Student", "from": "11/01/2026", "end": "12/31/2026", "type": "Private", "shut": True}],
         "edu": [{"school": "State University", "type": "University/College", "shut": True}, {"school": "City College", "type": "University/College", "shut": True},
                 {"school": "", "type": "High School", "shut": True}]}


@pytest.fixture
def form(monkeypatch, tmp_path):
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    pdf = tmp_path / "Resume_Alex.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    ctx = SimpleNamespace(resume_pdf=pdf, row={"id": "1", "company": "Initech", "resume": "X"}, qa=[], dialog_upload=False, unlisted=set())
    with sync_playwright() as p:
        chrome = p.chromium.launch()
        page = chrome.new_page()
        page.set_default_timeout(5000)
        page.route("**/*", lambda r: r.abort())
        yield page, ctx, SuccessFactors()
        chrome.close()


def read(page, a):
    return {f["label"]: f for f in forms.snapshot(page, a.root).fields if a.relevant(f)}


def rows(page):
    return page.evaluate("[work, edu].map((l) => l.filter((r) => !r.gone).length)")


def test_the_page_is_read_as_a_step_with_a_required_resume(form):
    """The resume's place was not seen at all, and "Language" was the list in the site's header."""
    page, ctx, a = form
    page.set_content(page_like(first=False))
    snap, seen = forms.snapshot(page, a.root), read(page, a)
    assert set(seen) == {"First Name:", "Resume"} and seen["Resume"]["required"] and not seen["Resume"]["value"]
    assert a.next_button(snap) and a.submit_button(snap) is None and not a.is_success(snap)
    assert _stage(page) == "form", "waited 15 s for a form that was there"


@pytest.mark.parametrize("first", [True, False])
def test_a_new_profile_gets_the_resume_and_the_resume_s_own_rows(form, first):
    page, ctx, a = form
    page.set_content(page_like(first=first))
    assert a.prepare(page, ctx)
    assert page.evaluate("[file, uploads, touched, wrong]") == ["Resume_Alex.pdf", 1, 0, ""] and rows(page) == [2, 2]
    assert page.evaluate("clicked") == (0 if first else 1), "the window the page opens with is the one the link opens"
    assert not page.locator("[role=dialog]").count()
    seen = read(page, a)
    assert seen["Resume"]["value"] == "Alex Doe’s Resume (pdf)" and a.filled(seen["Resume"]), "never sent up twice: the site would write the rows anew"
    assert {k for k in seen if "—" in k} == {f"Work Experience {i} — {x}" for i in (1, 2) for x in ("Company Name", "From", "End Date", "Title", "Type of Company")} | \
        {f"Education {i} — {x}" for i in (1, 2) for x in ("Education Type", "Institution")}
    assert not any(seen[f"Work Experience {i} — Company Name"]["value"] or seen[f"Education {i} — Institution"]["value"] for i in (1, 2)), "the site runs lines together"
    a.prepare(page, ctx)
    assert page.evaluate("uploads") == 1 and rows(page) == [2, 2]


def test_rows_left_by_an_earlier_visit_are_opened_and_brought_to_the_resume(form):
    page, ctx, a = form
    page.set_content(page_like(**SAVED))
    assert not any("—" in k for k in read(page, a)), "a shut row shows nothing but its title"
    assert a.prepare(page, ctx)
    assert page.evaluate("[file, uploads]") == ["older.pdf", 0] and rows(page) == [2, 2]
    seen = read(page, a)
    assert seen["Work Experience 2 — Type of Company"]["value"] == "Private" and "Work Experience 3 — Title" not in seen and "Education 3 — Institution" not in seen
    page.locator('[id$="_detailBtn"]').first.click()
    assert a.prepare(page, ctx) and "Work Experience 1 — Title" in read(page, a), "opened again"


def test_rows_scrolled_out_of_their_pane_are_read_as_well(form):
    """Belden's profile lies in a pane of its own: after the last rows had been opened the first ones were above the window's top, were taken for boxes
    parked outside the page, and kept the site's run-together names. What is really parked there stays out."""
    page, ctx, a = form
    page.set_content(page_like(**{**SAVED, "work": [{**w, "company": w["company"] + "; Acme Labs"} for w in SAVED["work"]]}))
    a.prepare(page, ctx)
    all_of_them = read(page, a)
    assert not all_of_them["Work Experience 1 — Company Name"]["value"] and not all_of_them["Education 1 — Institution"]["value"]
    page.evaluate("""() => { const pane = document.getElementById('page'); pane.insertAdjacentHTML('beforeend', '<label for=trap>Leave this empty</label><input id=trap style="position:absolute;top:-9999px">'
        + '<label for=aside>Nor this</label><input id=aside style="position:absolute;left:-9999px">'); pane.scrollTop = 99999; }""")
    assert page.evaluate("document.querySelector('.candidate_summary').getBoundingClientRect().bottom < 0")
    assert set(read(page, a)) == set(all_of_them)


def test_the_name_of_a_date_box_is_waited_for(form):
    """Both dates of a row just opened were called "Date picker" in the first reading (Belden)."""
    page, ctx, a = form
    page.set_content(page_like(**SAVED) + """<script>const was = draw; draw = () => { was(); document.querySelectorAll('.datePicker > *').forEach((d) => {
        const name = d.title; d.title = 'Date picker'; setTimeout(() => { d.title = name; }, 700); }); };</script>""")
    a.prepare(page, ctx)
    assert {"Work Experience 2 — From", "Work Experience 2 — End Date"} <= set(read(page, a))


def test_a_row_too_few_is_added(form):
    page, ctx, a = form
    page.set_content(page_like(**{**SAVED, "work": SAVED["work"][:1]}))
    a.prepare(page, ctx)
    assert rows(page) == [2, 2]


def test_an_empty_list_stays_empty(form):
    """The page doesn't ask for them, and a row once begun has boxes it can't do without."""
    page, ctx, a = form
    page.set_content(page_like(file="older.pdf"))
    a.prepare(page, ctx)
    assert rows(page) == [0, 0] and not profile.problems(forms.snapshot(page, a.root), ctx)


def test_a_profile_that_wants_no_resume_is_left_as_it_is(form):
    """Five applications went in past it, with its rows shut."""
    page, ctx, a = form
    page.set_content(page_like(**{**SAVED, "required": False}))
    assert not a.prepare(page, ctx)
    assert page.evaluate("[uploads, work.length, edu.length]") == [0, 3, 3] and set(read(page, a)) == {"First Name:"}


def test_a_file_that_was_not_taken_is_sent_once_more_and_then_given_up(form, monkeypatch):
    page, ctx, a = form
    wait = page.wait_for_timeout
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: wait(min(ms, 30)))
    page.set_content(page_like(refuse=1))
    a.prepare(page, ctx)
    assert page.evaluate("[file, uploads, clicked]") == ["Resume_Alex.pdf", 2, 1]
    ctx.row = {**ctx.row, "id": "2"}
    page.goto("about:blank")  # a page names its date boxes once
    page.set_content(page_like(refuse=9))
    with pytest.raises(Failed, match="个人资料页的简历没传上去"):
        a.prepare(page, ctx)
    assert page.evaluate("[uploads, next]") == [2, 0]


def test_a_row_that_cannot_be_taken_out_stops_the_job(form):
    page, ctx, a = form
    page.set_content(page_like(**SAVED, stuck=True))
    with pytest.raises(Failed, match="工作经历的行数改不了（现在 3 行，简历上 2 条）"):
        a.prepare(page, ctx)


def test_the_list_for_jobs_at_this_employer_is_not_given_the_others(form):
    page, ctx, a = form
    page.set_content(page_like(**SAVED).replace("What is your previous work experience?", "Work Experience with Initech"))
    a.prepare(page, ctx)
    assert rows(page) == [0, 2]


@pytest.mark.parametrize("field, value, said", [
    ("Work Experience 2 — End Date", "08/31/2024", "工作经历第 2 行的结束日期是 08/31/2024，简历上是 2024-09"),
    ("Work Experience 1 — From", "05/01/2026", "工作经历第 1 行的开始日期是 05/01/2026"),
    ("Education 2 — Institution", "STATE UNIVERSITY", "教育经历第 2 行的学校是「STATE UNIVERSITY」，简历上是 City College"),
    ("Education 1 — Institution", "", "教育经历第 1 行的学校是「空」"),
])
def test_what_is_looked_at_before_next(form, field, value, said):
    page, ctx, a = form
    page.set_content(page_like(**SAVED))
    a.prepare(page, ctx)
    right = {"Work Experience 1 — Company Name": "Acme", "Work Experience 1 — Title": "Data Intern", "Work Experience 2 — Company Name": "Globex", "Work Experience 2 — Title": "Analyst Intern",
             "Education 1 — Institution": "State University", "Education 2 — Institution": "City College"}
    fill = lambda label, v: forms.fill_field(page, read(page, a)[label], v, lambda v: None)  # noqa: E731
    for label, v in right.items():
        fill(label, v)
    assert not a.check(page, forms.snapshot(page, a.root), ctx)
    fill(field, value)
    assert any(said in p for p in a.check(page, forms.snapshot(page, a.root), ctx))


def test_what_the_site_sends_when_it_reads_the_file():
    reads = sf_form._READING.search
    base = "https://career4.successfactors.com"
    assert reads(f"{base}/upload") and reads(f"{base}/upload?_s.crb=x") and reads(f"{base}/xi/ajax/remoting/call/plaincall/extCandidateProfileControllerProxy.getCandidateProfileByParsingResume.dwr")
    assert not reads(f"{base}/uploads/logo.png") and not reads(f"{base}/xi/ajax/remoting/call/plaincall/picklistControllerProxy.getPicklistByPageWithExcludeOption.dwr")


@pytest.mark.parametrize("saved", [False, True])
def test_from_the_profile_to_the_last_page(browser, tmp_path, monkeypatch, saved):  # noqa: F811
    """The whole way, with the model made up: filled, Next, the application, and there it ends."""
    at, seen = {}, []

    class Portal(SuccessFactors):
        def open(self, page, row, ctx, snapshot):
            page.set_content(page_like(**(SAVED if saved else {})))
            at["page"] = page

        def handle_auth(self, page, snap, ctx):
            return False
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": Portal())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    monkeypatch.setattr(runner, "_shut", lambda page: None, raising=False)
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    monkeypatch.setattr(answers, "structured_resume", lambda kind: DATA)
    monkeypatch.setattr(config, "settings", lambda was=config.settings: {**was(), "applying": {**was()["applying"], "structured_resume": True}})
    keep = Portal.check_before_submit
    monkeypatch.setattr(Portal, "check_before_submit", lambda self, page, ctx: seen.append(page.evaluate("[work, edu].map((l) => l.filter((r) => !r.gone)).concat([next, !!window.applied])")) or keep(self, page, ctx))
    llm = LLM(**{f"Work Experience {i} — Type of Company": "Private" for i in (1, 2)}, **{f"Education {i} — Education Type": "University/College" for i in (1, 2)}, City="Ann Arbor")
    ctx = runner.ApplyContext(llm=llm, profile=config.profile(), mode="dry_run", mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db")
    out = runner.apply_job(browser, {**ROW, "ats": "successfactors"}, ctx)
    assert out.status == "dry_run", out.reason
    work, edu, pressed, applied = seen[-1]
    assert [(w["company"], w["title"]) for w in work] == [("Acme", "Data Intern"), ("Globex", "Analyst Intern")] and [e["school"] for e in edu] == ["State University", "City College"]
    assert all(w["type"] for w in work) and {e["type"] for e in edu} == {"University/College"} and (pressed, applied) == (1, False)


def test_no_whole_sentence_goes_into_a_list_of_languages(monkeypatch):
    """Belden: "The applicant's languages are Chinese (Mandarin" was typed into the list."""
    said = "The applicant's languages are Chinese (Mandarin, native) and English. Where the list has several kinds of Chinese: 'Mandarin'"
    assert answers.first_offered(said, []) is None and answers.first_offered("English – Fluent; Chinese (Mandarin) – Native", []) == "English"
    assert answers.first_offered("Chinese (Mandarin), English", ["Spanish", "English"]) == "English"
