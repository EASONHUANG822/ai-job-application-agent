"""Cornerstone (ats_cornerstone.py): the rows it reads out of the resume go, the resume's own come, and a date is written the way the
box takes it. A local copy of its pages with a fictional applicant."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import resume
from jobagent.apply import adapters, answers, ats_cornerstone, forms, resume_fill, runner
from jobagent.apply.adapters import Failed, Stalled, adapter_for
from jobagent.apply.ats_cornerstone import Cornerstone

JOBS = [{"company": "Acme Cloud", "title": "SWE Intern", "start": "2026-05", "end": "2026-08", "bullets": ["Built it"], "location": "Austin, TX"},
        {"company": "Globex", "title": "Data Intern", "start": "2025-06", "end": "2025-08", "bullets": ["Counted it"], "location": "Austin, TX"},
        {"company": "Initech", "title": "Tutor", "start": "2024-09", "end": "2025-05", "bullets": ["Taught it"], "location": "Austin, TX"}]
SCHOOLS = [{"school": "State University", "degree": "Master of Science", "level": "master", "field": "Statistics", "start": "2026-09", "end": "2028-05", "expected": True},
           {"school": "City College", "degree": "Bachelor of Science", "level": "bachelor", "field": "Mathematics", "start": "2021-09", "end": "2025-06"}]
DATA = {"experience": JOBS, "education": SCHOOLS, "skills": ["Python"]}
PAGE = """<h1>Data Intern</h1><div class=p-preloader id=busy hidden>Loading</div><p>%s</p>
<h2>Resume</h2><div id=file><button type=button title="Delete File" aria-label="Delete File Resume.pdf">x</button></div><div class=p-viewSL-applicationrenderersection id=all></div>
<h2>Education documents</h2><label for=q>Are you 18 or older?</label><input id=q><a href="#" role=button>Add Another Document</a><button type=button data-tag=btnNext aria-label="Go to next step">Next</button>
<script>
const HOW = '%s', WANTED = HOW === 'mm/yyyy' ? /^\\d\\d\\/\\d{4}$/ : /^\\d\\d?\\/\\d\\d?\\/\\d{4}$/;
const PARTS = [
  {title: 'Role/Experience', cols: ['Company*', 'Position', ['Start Date', 'End Date'], 'Responsibilities / Key Accomplishments'], rows: %s},
  {title: 'Education', cols: ['Institution*', 'City*', 'Major*', 'Degree in Progress', 'Highest Degree', ['Graduation Date']], rows: [['State Univ', 'x', 'Stats', '', '', '1/1/2020'], ['Coursework', 'x', 'y', '', '', '']]},
  {title: 'Certifications/Licenses', cols: ['Certificate*'], rows: []},
  {title: 'Skills', cols: ['Skills*', 'Proficiency*'], rows: Array.from({length: 12}, (_, i) => ['Skill ' + i, ''])}];
const box = (id, name) => `<div class=p-textbox><label for="${id}">${name.replace('*', '')}${name.endsWith('*') ? '<span>*</span>' : ''}</label>`;
function draw() {
  all.innerHTML = PARTS.map((p, a) => `<div><h2>${p.title}</h2><p></p>` + p.rows.map((row, b) => '<div>' + p.cols.map((c, i) => {
    const id = `$resume-field_${a}_${b}_${i}`, v = row[i] || '';
    if (Array.isArray(c)) return c.map((n, k) => box(id + '_' + (k + 1), n) + `<div class=p-input-wrapper><input class=p-input id="${id}_${k + 1}" type=text aria-label="" data-day value="${v}"><span class=p-calendar></span><div><div role=alert></div></div></div></div>`).join('-');
    if (c.startsWith('Degree Type')) return box(id, c) + `<select id="${id}"><option></option><option>Bachelor</option><option${v ? ' selected' : ''}>Master</option></select></div>`;
    if (c.endsWith('Progress') || c.startsWith('Highest')) return `<div data-tag="${id}"><div><label for="${id}" class=p-checkbox><span class=checkbox-label>${c}</span><input type=checkbox id="${id}"><div class=checkbox-indicator></div></label></div></div>`;
    return box(id, c) + (c.startsWith('Resp') ? `<textarea id="${id}">${v}</textarea>` : `<input id="${id}" type=Text value="${v}">`) + '</div>'; }).join('')
    + (b < (p.stay || 0) ? '' : `<a href="javascript:void(0)" role=button onclick="gone(${a}, ${b})"><span>Delete ${p.title}</span></a>`) + '</div>').join('') + `<a href="javascript:void(0)" role=button onclick="more(${a})">Add ${p.title}</a></div>`).join('');
}
const later = (f) => setTimeout(() => { f(); draw(); }, 30);
function gone(a, b) { if (window.stuck !== a) later(() => PARTS[a].rows.splice(b, 1)); }
function more(a) { later(() => PARTS[a].rows.push([])); }
document.addEventListener('change', (e) => { const t = e.target;
  if (!t.matches('[data-day]')) return;
  const ok = !t.value || WANTED.test(t.value);
  t.closest('.p-input-wrapper').querySelector('[role=alert]').textContent = ok ? '' : HOW ? `Please enter a valid date in the format of ${HOW}.` : 'Please enter a valid date.';
  t.value = ok ? HOW === 'mm/yyyy' ? t.value : t.value.replace(/\\b0/g, '') : ''; });
draw();</script>"""
READ = """[['Acme', 'Intern', '5/1/2026', 'x'], ['Globex', 'Intern', '', 'x'], ['Robot project', '', '', 'x'], ['Thesis', '', '', ''], ['Award', '', '', '']]"""
JOB = "https://acme.csod.com/ux/ats/careersite/4/requisition/3731/application?c=acme"
CTX = SimpleNamespace(row={"id": "1", "company": "Acme", "resume": "X", "url": JOB}, resume_pdf=None, qa=[])


@pytest.fixture
def show(monkeypatch):
    """`show(how, rows)`: the step with the rows, for a site that writes its dates like `how`."""
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    with sync_playwright() as p:
        b = p.chromium.launch()

        def go(how="mm/dd/yyyy", rows=READ, words="Tell us about yourself. " * 30, html=""):
            page = b.new_page()
            page.set_content(html or PAGE % (words, how, rows))
            return page, Cornerstone()
        yield go
        b.close()


count = lambda page: page.evaluate(ats_cornerstone._COUNT_JS)  # noqa: E731
read = lambda page, a: {f["label"]: f for f in forms.snapshot(page, a.root).fields}  # noqa: E731


@pytest.mark.parametrize("url", [JOB, JOB.replace("requisition/3731/application", "home/requisition/3731"), JOB.replace("/application", "/application/")])
def test_the_posting_and_the_form_have_their_own_addresses(url):
    for ats in ("cornerstone", "other"):
        a = adapter_for(ats, url)
        assert isinstance(a, Cornerstone)
        assert a.start_url({"url": url}) == "https://acme.csod.com/ux/ats/careersite/4/home/requisition/3731?c=acme"
        assert a.form_url(None, {"url": url}) == JOB
    assert not isinstance(adapter_for("other", "https://csod.com.evil.test/ux/ats/careersite/4/requisition/1/application"), Cornerstone)


def test_the_rows_are_the_resumes_own(show):
    page, a = show()
    assert count(page) == [["work", 5, "Role/Experience"], ["edu", 2, "Education"], ["other", 0, "Certifications/Licenses"], ["other", 12, "Skills"]]
    assert a.prepare(page, CTX)
    assert [n for _, n, _ in count(page)] == [3, 2, 0, 0]
    f = read(page, a)
    assert not [n for n, x in f.items() if x["value"]], "nothing the site read is left"
    assert {"Work Experience 1 — Company", "Work Experience 3 — Job Title", "Work Experience 2 — Description", "Education 2 — School or University",
            "Education 1 — Field of Study", "Education 1 — City", "Are you 18 or older?"} <= set(f)
    assert f["Work Experience 1 — Company"]["required"] and not f["Work Experience 1 — Job Title"]["required"]
    byrule = resume_fill.resolve(list(f.values()), DATA)
    got = {x["label"]: byrule[x["id"]] for x in f.values() if x["id"] in byrule}
    assert got["Work Experience 3 — Company"] == "Initech" and got["Work Experience 1 — Job Title"] == "SWE Intern" and "Counted it" in got["Work Experience 2 — Description"]
    assert (got["Work Experience 1 — Start Date"], got["Work Experience 1 — End Date"]) == ("2026-05", "2026-08-31")
    assert got["Education 1 — Degree in Progress"] is True and not got.get("Education 2 — Degree in Progress")
    assert {f[f"Education {n} — {what}"]["kind"] for n in (1, 2) for what in ("Degree in Progress", "Highest Degree")} == {"checkbox_single"}
    assert got["Education 1 — School or University"] == "State University" and got["Education 2 — Field of Study"] == "Mathematics"


def test_what_was_filled_in_stays(show):
    page, a = show()
    a.prepare(page, CTX)
    for name, value in (("Work Experience 1 — Company", "Acme Cloud"), ("Education 2 — School or University", "City College")):
        assert forms.fill_field(page, read(page, a)[name], value, None) is None
    a.prepare(page, CTX)
    f = read(page, a)
    assert [n for _, n, _ in count(page)] == [3, 2, 0, 0] and f["Work Experience 1 — Company"]["value"] == "Acme Cloud" and f["Education 2 — School or University"]["value"] == "City College"


def test_nothing_goes_before_the_resume_was_read_or_without_one_of_ours(show, monkeypatch):
    page, a = show()
    page.evaluate("document.querySelector('[title=\"Delete File\"]').remove()")
    a.prepare(page, CTX)
    assert [n for _, n, _ in count(page)] == [5, 2, 0, 12]
    page, a = show()
    monkeypatch.setattr(resume, "structured", lambda kind: None)
    a.prepare(page, CTX)
    assert [n for _, n, _ in count(page)] == [5, 2, 0, 12]


def test_a_part_the_site_read_nothing_for_is_known_by_its_heading(show):
    page, a = show(rows="[]")
    assert count(page)[0] == ["work", 0, "Role/Experience"]
    a.prepare(page, CTX)
    assert [n for _, n, _ in count(page)] == [3, 2, 0, 0] and "Work Experience 3 — Company" in read(page, a)


@pytest.mark.parametrize("rows", ["[[]]", "[['State Univ', 'x', 'Stats', '', '', '1/1/2020'], ['Coursework', 'x', 'y', '', '', '']]"])
def test_a_first_row_that_can_t_be_deleted_stays_empty(show, rows):
    """Turner: the first school has no "Delete"."""
    page, a = show()
    page.evaluate("(rows) => { PARTS[1].cols.push('Degree Type'); rows[0][6] = 'Master'; PARTS[1].rows = rows; PARTS[1].stay = 1; draw(); }", page.evaluate(f"() => ({rows})"))
    a.tidy(page)
    assert read(page, a)["Education 1 — Degree Type"]["value"] == "Master"
    a.prepare(page, CTX)
    assert [n for _, n, _ in count(page)] == [3, 2, 0, 0] and not [n for n, f in read(page, a).items() if f["value"]]
    page, a = show(rows="[]")
    page.evaluate("() => { PARTS[3].stay = 1; draw(); }")  # a skill that stays is one the resume doesn't list
    with pytest.raises(Failed, match="Skills"):
        a.prepare(page, CTX)


@pytest.mark.parametrize("name", ["Name of School (High School, College, Other)", "Name of the University", "School"])
def test_schools_under_a_long_name_are_schools(show, name):
    """"Name of School (High School, College, Other)" was no school, so its one row, which has no "Delete",
    was one too many and the job stopped. Two rows for jobs can't be deleted either."""
    page, a = show(rows="[[], []]")
    page.evaluate("""(name) => { Object.assign(PARTS[0], {title: 'Professional Experience', cols: ['Employer*', ['Start Date', 'End Date'], 'Position*', 'Reason for Leaving*'], stay: 2});
      Object.assign(PARTS[1], {cols: [name + '*', ['Date Completed'], 'City*', 'State*', 'Did you graduate?*'], rows: [['State Univ']], stay: 1}); draw(); }""", name)
    assert [k for k, *_ in count(page)][:2] == ["work", "edu"]
    assert a.prepare(page, CTX) and [n for _, n, _ in count(page)] == [3, 2, 0, 0]
    f = read(page, a)
    byrule = resume_fill.resolve(list(f.values()), DATA)
    got = {x["label"]: byrule[x["id"]] for x in f.values() if x["id"] in byrule}
    assert [got[f"Education {n} — School or University"] for n in (1, 2)] == ["State University", "City College"] and got["Work Experience 3 — Company"] == "Initech"
    assert not f["Education 1 — School or University"]["value"], "what the site had read is gone"
    assert a.check(page, forms.snapshot(page, a.root), CTX), "empty schools are still found before sending"


def test_the_employers_own_questions(show):
    """Barge, Kentucky: the question's name is raw HTML, a box takes only a number, and "I agree" was one question with the places to work."""
    page, a = show(rows="[]")
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend', `
      <div class=p-viewSF-psqnumeric><input class=p-input type=text aria-label='What is your desired salary?<a style="color: #B74743;">*</a>'></div>
      <textarea aria-label='Please explain.<a style="color: #B74743;">*</a>'></textarea>
      <fieldset aria-labelledby=where><legend id=where>Where would you like to work?</legend><label>Atlanta, GA<input type=checkbox id=option1></label>
        <label>Dayton, OH<input type=checkbox id=option2></label></fieldset>
      <div data-tag=DisclaimerCheckbox><label class=p-checkbox for=agree><span class=checkbox-label>I agree</span><input type=checkbox id=agree></label></div>`)""")
    assert a.tidy(page)
    f = read(page, a)
    assert (f["What is your desired salary?"]["kind"], f["What is your desired salary?"]["required"]) == ("number", True)
    assert f["Please explain."]["required"] and f["Where would you like to work?"]["options"] == ["Atlanta, GA", "Dayton, OH"]
    assert [x["kind"] for n, x in f.items() if n.startswith("I agree")] == ["checkbox_single"]
    assert not a.tidy(page), "the second look changes nothing"


def test_a_disclaimer_is_read_with_its_yes_and_no(show):
    """"Disclaimer", a text about a background report, then a bare Yes / No. Unread, it was answered No; and a
    text that binds (arbitration) must be seen as well."""
    page, a = show(rows="[]")
    one = """<div class=p-view-applicationworkflowdisclaimeraction><h2>%s</h2><div class=p-htmlviewer role=document><p>%s</p></div>
      <fieldset id=q%d role=radiogroup data-tag=DisclaimerRadioButtonList><label for=y%d><input type=radio id=y%d name=q%d value=yes>Yes</label>
      <label for=n%d><input type=radio id=n%d name=q%d value=no checked>No</label></fieldset></div>"""
    texts = [("Disclaimer", "I understand that Acme may obtain a background report with my consent."), ("Terms", "I agree that every dispute goes to binding arbitration.")]
    page.evaluate("(h) => document.body.insertAdjacentHTML('beforeend', h)", "".join(one % (h, said, *[i] * 7) for i, (h, said) in enumerate(texts)))
    assert a.tidy(page) and not a.tidy(page)
    f = {k: v for k, v in read(page, a).items() if v["kind"] == "radio"}
    assert [(k.split(" (")[0], v["note"], v["options"]) for k, v in f.items()] == [(h, said, ["Yes", "No"]) for h, said in texts]
    report, court = f.values()
    assert not answers.binds(report, "Yes", "Acme") and answers.binds(court, "Yes", "Acme") and not answers.binds(court, "No", "Acme")


@pytest.mark.parametrize("title, cols, rows, first", [
    ("Professional References", ["Name*", "Company*", "Phone*"], [["", "", ""]], "Reference 1 — Name"),
    ("Certifications/Licenses", ["Certificate*", "Institution"], [["Cloud Practitioner", "Amazon"]], "Certifications/Licenses 1 — Certificate"),
    ("Volunteer Experience", ["Organization*", "Role*"], [], "Volunteer Experience 1 — Organization"),
    ("Military Experience", ["Branch*", "Rank*"], [], "Military Experience 1 — Branch"),
    ("Education Documents", ["File name"], [], "Education Documents 1 — File name")])
def test_a_part_is_what_its_heading_says(show, title, cols, rows, first):
    """References have a "Company" too: three rows came, with the applicant's own employers in them, under "Work Experience 1 — Name"."""
    page, a = show()
    page.evaluate("([title, cols, rows]) => { PARTS[2] = {title, cols, rows}; draw(); }", [title, cols, rows])
    a.prepare(page, CTX)
    assert [n for _, n, _ in count(page)] == [3, 2, 0, 0]
    page.evaluate("() => { PARTS[2].rows = [[]]; draw(); }")  # one the page insists on: its questions say what they are about
    a.prepare(page, CTX)
    f = read(page, a)
    assert first in f and f[first]["required"] is cols[0].endswith("*") and [n for n in f if n.startswith("Work Experience 1 — Company")] == ["Work Experience 1 — Company"]
    assert not {x["id"] for n, x in f.items() if n.startswith(first.split(" — ")[0])} & set(resume_fill.resolve(list(f.values()), DATA))


@pytest.mark.parametrize("title, aside", [
    ("Professional Experience", False), ("Role/Experience", False), ("Prior Experience", False), ("Applicant Education", False), ("Education / Certifications", False),
    ("Work and Volunteer Experience", False), ("Professional Experience and Skills", False), ("Skills / Certifications", True), ("Certifications/Designations", True),
    ("Professional License", True), ("Work References", True), ("Military Experience", True), ("Volunteer Work", True), ("Education Documents", True)])
def test_which_headings_are_neither_jobs_nor_schools(show, title, aside):
    page, _ = show()
    assert page.evaluate("(title) => { " + ats_cornerstone._ASIDE_JS + " return aside(title); }", title) is aside


def test_a_date_the_page_has_set_itself_is_left_alone(show):
    page, a = show()
    page.evaluate("() => document.body.insertAdjacentHTML('afterbegin', '<div class=p-input-wrapper><input readonly value=12/28/2026><span class=p-calendar></span></div>')")
    a.prepare(page, CTX)
    assert page.evaluate("document.querySelector('input[readonly]').value") == "12/28/2026"


@pytest.mark.parametrize("part, title", [(0, "Role/Experience"), (3, "Skills")])
def test_a_row_that_won_t_go_is_said(show, part, title):
    page, a = show()
    page.evaluate("(n) => { window.stuck = n; }", part)
    with pytest.raises(Failed, match=title):
        a.prepare(page, CTX)


@pytest.mark.parametrize("how, value, shown", [("mm/dd/yyyy", "2026-05-01", "5/1/2026"), ("mm/dd/yyyy", "05/2026", "5/1/2026"),
                                               ("mm/yyyy", "2026-05", "05/2026"), ("", "2026-05-01", "5/1/2026")])  # Barge says only "a valid date"
def test_a_date_goes_in_the_way_the_box_takes_it(show, how, value, shown):
    page, a = show(how)
    a.prepare(page, CTX)
    f = read(page, a)["Work Experience 1 — Start Date"]
    assert (f["kind"], f["format"], f["value"]) == ("date_parts", how.upper() or "MM/DD/YYYY", "")
    assert forms.fill_field(page, f, value, None) is None
    f = read(page, a)["Work Experience 1 — Start Date"]
    assert f["value"] == shown and f["kind"] == "date_parts"
    page.evaluate("document.addEventListener('change', (e) => { if (e.target.matches('[data-day]')) e.target.value = ''; })")
    assert "日期没填上" in forms.fill_field(page, read(page, a)["Work Experience 2 — Start Date"], value, None)


def test_a_date_that_is_there_already_stays(show):
    page, a = show()
    page.evaluate("document.querySelector('[title=\"Delete File\"]').remove()")  # the rows are kept
    a.prepare(page, CTX)
    f = next(f for f in forms.snapshot(page, a.root).fields if f["label"] == "Work Experience 1 — Start Date")
    assert f["value"] == "5/1/2026" and f["format"] == "MM/DD/YYYY"


def test_too_few_rows_and_an_empty_start_date_are_found_before_sending(show):
    page, a = show("mm/yyyy")
    a.prepare(page, CTX)
    f = read(page, a)
    byrule = resume_fill.resolve(list(f.values()), DATA)
    for x in f.values():
        if x["id"] in byrule and x["label"] != "Work Experience 3 — Start Date":
            assert forms.fill_field(page, x, byrule[x["id"]], None) is None, x["label"]
    said = " ".join(a.check(page, forms.snapshot(page, a.root), CTX))
    assert "Work Experience 3 — Start Date" in said and "Work Experience 1 — Start Date" not in said and "工作经历有" not in said
    assert "Education" not in said, "a school that is finished has no tick at \"Degree in Progress\" (Linde, Chartway)"
    page.evaluate("() => { PARTS[0].rows.pop(); draw(); }")
    assert "工作经历有 2 段（简历上有 3 段）" in " ".join(a.check(page, forms.snapshot(page, a.root), CTX))


def test_the_resume_is_read_when_the_spinner_has_gone(show, monkeypatch):
    page, a = show()
    page.evaluate("() => { busy.hidden = false; setTimeout(() => { busy.hidden = true; }, 1500); }")
    a.resume_read(page)
    assert page.evaluate("busy.hidden")
    monkeypatch.setattr(ats_cornerstone, "READ_SECONDS", 1)
    page.evaluate("busy.hidden = false")
    with pytest.raises(Stalled, match="网站读简历"):
        a.resume_read(page)


def test_the_posting_is_read_when_it_has_been_drawn(show):
    page, a = show(words="")
    page.set_content("<div class=p-preloader id=busy>Loading</div><script>setTimeout(() => { busy.remove(); document.body.append('Pay: $20 per hour. '.repeat(40)); }, 2500);</script>")
    a.drawn(page)
    assert "$20 per hour" in page.inner_text("body")


BOX = """<h2>Upload Attachments</h2><p>%s</p><label for=cv><input type=file id=cv name=cv><span role=button>Upload Resume/CV</span></label><p id=cv-error></p><ul id=list></ul><script>
sent = []; cv.addEventListener('change', async () => { const f = cv.files[0]; sent.push(f.name); document.getElementById('cv-error').textContent = '';
  if (LIMIT && f.name.length > LIMIT) { document.getElementById('cv-error').textContent = `* File name cannot exceed ${LIMIT} characters.`; return; }
  list.innerHTML = `<li>${f.name}</li>`; got = await f.text(); });</script>"""


@pytest.mark.parametrize("limit, name, sent", [
    (50, "Resume_Alex_Rivera_Investment_Banking_and_Research_.pdf", ["Resume_Alex_Rivera_Investment_Banking_and.pdf"]),
    (50, "R" * 60 + ".pdf", ["R" * 46 + ".pdf"]),
    (50, "Resume_Alex_Rivera_Quantitative_Finance_Jobs.pdf", []),  # 48: it fits
    (0, "Resume_Alex_Rivera_Investment_Banking_and_Research_.pdf", [])])
def test_a_file_name_that_is_too_long_for_the_site_is_cut(show, tmp_path, limit, name, sent):
    """Turner: "* File name cannot exceed 50 characters.", and the form went on without a resume."""
    page, _ = show()
    page.set_content(f"<script>LIMIT = {limit}</script>" + BOX % "")
    (path := tmp_path / name).write_text("the resume itself")
    f = next(f for f in forms.snapshot(page, None).fields if f["kind"] == "file")
    forms.SENT_AS.clear()
    assert forms.fill_field(page, f, "resume", lambda kind: path) is None
    page.wait_for_function("() => window.got")
    assert page.evaluate("[sent, got]") == [[name, *sent], "the resume itself"]
    assert runner._uploaded(page, path), "and it is known as uploaded"


@pytest.mark.parametrize("ms, shown, said", [(0, "f.name", None), (1500, "f.name.slice(0, 27) + '...'", None), (0, "", "网站没收下文件：文件名最多 50 个字符")])
def test_the_red_line_of_the_first_try_stays_until_the_file_is_listed(show, tmp_path, ms, shown, said):
    """Henkel: the file was up under its short name, the old line was read after 0.4 s, and the last check was told "no resume"."""
    page, _ = show()
    page.set_content("""<label for=cv><input type=file id=cv><span role=button>Upload Resume/CV</span></label><p id=err></p><ul id=list></ul><script>
      cv.addEventListener('change', () => { const f = cv.files[0]; if (f.name.length > 50 || !%r) { err.textContent = '* File name cannot exceed 50 characters.'; return; }
        setTimeout(() => { list.innerHTML = `<li>${%s}</li>`; }, %d); });</script>""" % (shown, shown or "''", ms))
    (path := tmp_path / "Resume_Alex_Rivera_Investment_Banking_and_Research_.pdf").write_text("the resume itself")
    f = next(f for f in forms.snapshot(page, None).fields if f["kind"] == "file")
    forms.SENT_AS.clear()
    assert forms.fill_field(page, f, "resume", lambda kind: path) == said


def test_a_long_list_is_read_to_its_end(show):
    """Turner lists 2713 schools; what came after the 400th was never offered."""
    page, a = show()
    page.evaluate("""() => { const s = document.createElement('select'); s.setAttribute('aria-label', 'School'); s.innerHTML = '<option></option>' +
      Array.from({length: 2700}, (_, i) => `<option>College ${i}</option>`).join('') + '<option>Lincoln University in St. Louis</option>'; document.body.append(s); }""")
    f = read(page, a)["School"]
    assert f["options"][-1].startswith("Lincoln University") and forms.fill_field(page, f, "Lincoln University", None) is None
    assert read(page, a)["School"]["value"] == "Lincoln University in St. Louis"


@pytest.mark.parametrize("last, want", [("0-Not Available", "0-Not Available"), ("Toronto College of Arts", None), ("Univ of Toronto", "Univ of Toronto"),
                                        ("University of Toronto, Canada", "University of Toronto, Canada")])
def test_a_school_is_never_one_with_a_similar_name(show, last, want):
    """Turner: "Shepherd University" was picked for Nanjing University, the nearest by its letters."""
    page, a = show()
    page.evaluate("""(last) => document.body.insertAdjacentHTML('beforeend', `<select aria-label="School"><option></option><option>0-High School</option>
      <option>University of Trento</option><option>University of Toronto-Mississauga Alumni</option><option>0-Not Applicable/None</option><option>${last}</option></select>`)""", last)
    page.evaluate("document.querySelector('select').options[3].remove()")
    f = read(page, a)["School"]
    err = forms.fill_field(page, f, "University of Toronto", None)
    assert (read(page, a)["School"]["value"] or None) == want and bool(err) is (want is None) and f.get("picked") == (want if want == "0-Not Available" else None)


@pytest.mark.parametrize("value, options, want", [
    ("University of Michigan", ["Michigan State University", "Univ. of Michigan - Flint", "Univ. of Michigan, MI", "Other"], "Univ. of Michigan, MI"),
    ("University of Michigan", ["University of Michigan-Dearborn", "Univ. of Michigan - Ann Arbor", "Other"], "Univ. of Michigan - Ann Arbor"),  # where the resume has it
    ("University of Michigan", ["Michigan University", "Western Univ of Michigan", "My school is not listed"], "My school is not listed"),
    ("University of Michigan", ["Michigan State University"], None)])
def test_a_place_more_is_the_same_school(value, options, want):
    assert forms._school_option({"options": options}, value) == want


@pytest.mark.parametrize("value, options, want", [
    ("Lincoln University", ["Abraham Lincoln University", "University of Lincoln", "Other"], "Other"),
    ("Lincoln University", ["Abraham Lincoln University", "Lincoln University in Elm City"], "Lincoln University in Elm City"),
    ("Lincoln University in Elm City", ["Abraham Lincoln University", "Lincoln Univ"], "Lincoln Univ"),
    ("Lincoln University in Elm City", ["LUEC - Lincoln University in Elm City", "Other"], "LUEC - Lincoln University in Elm City"),
    ("Harbor University", ["Harbor University of Technology", "South Harbor University"], None)])
def test_a_short_name_is_not_looked_for_inside_a_longer_one(monkeypatch, value, options, want):
    """The short name of the applicant's school picked another university whose name ends the same."""
    monkeypatch.setattr(forms.config, "profile", lambda: {"education": [{"school": "Lincoln University in Elm City", "aliases": ["Lincoln University"]}, {"school": "Harbor University"}]})
    assert forms._school_option({"options": options}, value) == want


@pytest.mark.parametrize("value, option, taken", [
    ("Lincoln University in Elm City", "Lincoln University", True), ("Lincoln University in Elm City", "Lincoln University (MO)", True),
    ("Lincoln University in Elm City", "Lincoln Univ., Missouri", True), ("Lincoln University in Elm City", "Elm City - Lincoln University", True),
    ("Lincoln University in Elm City", "0123 Lincoln University", True), ("Lincoln University in Elm City", "Lincoln University (PA)", False),
    ("Lincoln University in Elm City", "Lincoln University of Missouri", False), ("Lincoln University in Elm City", "Lincoln University - Oakland, CA", False),
    ("Lincoln University in Elm City", "Lincoln University of Virginia", False), ("Lincoln University in Elm City", "Lincoln University, New Zealand", False),
    ("Harbor University", "Harbor University (HBU)", True), ("Harbor University", "Harbor University, Harbor, P.R. China", True),
    ("Harbor University", "China - Harbor University", True), ("Harbor University", "Harbor University (CA)", False),
    ("Harbor University", "Harbor University of Technology", False), ("Harbor University", "Harbor University Health Science Center", False)])
def test_a_place_after_the_name_has_to_be_the_schools_own(monkeypatch, value, option, taken):
    """A short name with any other state behind it is another university ("Lincoln University of Virginia"); the resume says where this one is."""
    monkeypatch.setattr(forms.config, "profile", lambda: {"education": [{"school": "Lincoln University in Elm City", "aliases": ["Lincoln University"]}, {"school": "Harbor University"}], "resumes": {"SDE": {}}})
    monkeypatch.setattr(resume, "structured", lambda kind: {"education": [{"school": "Lincoln University in Elm City", "location": "Elm City, MO"}, {"school": "Harbor University", "location": "Harbor, China"}]})
    assert forms._school_option({"options": ["Abraham Lincoln University", option, "South Harbor University", "Other"]}, value) == (option if taken else "Other")


def test_only_the_applicants_own_schools_go_by_name(show):
    page, a = show()
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<select aria-label=\"School Type\"><option></option><option>High School</option><option>College/Univ.</option><option>Other</option></select>')")
    assert forms.fill_field(page, read(page, a)["School Type"], "College", None) is None and read(page, a)["School Type"]["value"] == "College/Univ."


def test_a_name_the_site_refuses_twice_is_said(show, tmp_path):
    page, _ = show()
    page.set_content("<script>LIMIT = 50</script>" + (BOX % "").replace("f.name.length > LIMIT", "f.name.length > 20"))
    (path := tmp_path / ("Resume_Alex_Rivera_" + "x" * 40 + ".pdf")).write_text("the resume itself")
    f = next(f for f in forms.snapshot(page, None).fields if f["kind"] == "file")
    assert "最多 50 个字符" in forms.fill_field(page, f, "resume", lambda kind: path)


def test_a_limit_the_page_names_beforehand_is_kept_at_once(show, tmp_path):
    page, _ = show()
    page.set_content("<script>LIMIT = 50</script>" + BOX % "PDF or Word. The file name must not exceed 45 characters.")
    (path := tmp_path / "Resume_Alex_Rivera_Quantitative_Finance_Jobs.pdf").write_text("the resume itself")
    f = next(f for f in forms.snapshot(page, None).fields if f["kind"] == "file")
    assert forms.fill_field(page, f, "resume", lambda kind: path) is None and page.evaluate("sent") == ["Resume_Alex_Rivera_Quantitative_Finance.pdf"]


def test_a_file_that_is_listed_was_taken_whatever_red_line_is_left(show, tmp_path):
    page, _ = show()
    page.set_content("<script>LIMIT = 50</script>" + (BOX % "").replace("document.getElementById('cv-error').textContent = '';", ""))
    (path := tmp_path / ("Resume_Alex_Rivera_" + "x" * 40 + ".pdf")).write_text("the resume itself")
    f = next(f for f in forms.snapshot(page, None).fields if f["kind"] == "file")
    assert forms.fill_field(page, f, "resume", lambda kind: path) is None and "cannot exceed" in page.inner_text("body") and runner._uploaded(page, path)


NAMED = """<label for=cv><input type=file id=cv><span role=button>Upload Resume/CV</span></label><span id=chosen></span><p id=err></p><ul id=list></ul><script>
  const no = '* File name cannot exceed 50 characters.'; cv.addEventListener('change', () => { const f = cv.files[0]; if (!f) return; %s });</script>"""


@pytest.mark.parametrize("site, said", [
    ("err.textContent = no", "网站没收下文件：文件名最多 50 个字符"),   # refuses whatever it gets: the second look took its old red line for a note that had always been there
    ("err.textContent = ''; setTimeout(() => { err.textContent = no }, 600)", "网站没收下文件：文件名最多 50 个字符"),   # wipes the line first, says it again after a moment
    ("err.textContent = f.name + ': ' + no", "网站没收下文件：文件名最多 50 个字符"),   # names the file it refused
    ("err.textContent = no; list.innerHTML += '<li>' + f.name + '<br>Upload failed</li>'", "网站没收下文件：文件名最多 50 个字符"),   # lists it, and says so underneath
    ("chosen.textContent = f.name; if (f.name.length > 50) err.textContent = no", None),   # the chosen file's name stands beside the button, the red line stays
    ("if (f.name.length > 50) err.textContent = no; else { err.textContent = ''; list.innerHTML = '<li>' + f.name + '</li>' }", None)])
def test_a_refused_file_is_never_taken_for_uploaded(show, tmp_path, site, said):
    page, _ = show()
    page.set_content(NAMED % site)
    (path := tmp_path / "Resume_Alex_Rivera_Investment_Banking_and_Research_.pdf").write_text("the resume itself")
    f = next(f for f in forms.snapshot(page, None).fields if f["kind"] == "file")
    forms.SENT_AS.clear()
    assert forms.fill_field(page, f, "resume", lambda kind: path) == said
    if said:  # a required box is tried once more
        assert forms.fill_field(page, f, "resume", lambda kind: path) == said and forms.SENT_AS == {}


# Manhattan Construction: the form starts with two empty jobs and one empty school that can't be deleted, and a row added later leaves the
# others as they are, while PAGE above draws everything anew
STAYS = """<h1>Internship</h1><p>%s</p><h2>Upload Resume</h2><div id=file></div><div class=p-viewSL-applicationrenderersection id=all></div>
<button type=button data-tag=btnNext aria-label="Go to next step">Next</button><script>
const PARTS = [{title: 'Professional Experience', stay: 2, n: 0, cols: ['Employer*', ['Start Date*', 'End Date'], 'Position*']},
  {title: 'Education', stay: 1, n: 0, cols: ['Name of School (High School, College, Other)*', ['Date Completed']]}];
const lab = (id, n) => `<div class=p-textbox><label for="${id}">${n.replace('*', '')}${n.endsWith('*') ? '<span>*</span>' : ''}</label>`;
PARTS.forEach((p, a) => { const s = document.createElement('div');
  s.innerHTML = `<h2>${p.title}</h2><div class=rows></div><a href="javascript:void(0)" role=button onclick="setTimeout(() => more(${a}), 30)">Add ${p.title}</a>`;
  all.append(s); p.el = s.querySelector('.rows'); for (let i = 0; i < p.stay; i++) more(a); });
function more(a, vals = []) { const p = PARTS[a], b = p.n++, d = document.createElement('div'); d.className = 'row';
  d.innerHTML = p.cols.map((c, i) => { const id = `$resume-field_${a}_${b}_${i}`;
    return Array.isArray(c) ? c.map((n, k) => lab(id + '_' + (k + 1), n) + `<div class=p-input-wrapper><input class=p-input id="${id}_${k + 1}" data-day value="${(vals[i] || [])[k] || ''}"><span class=p-calendar></span><div role=alert></div></div></div>`).join('-')
      : lab(id, c) + `<input id="${id}" value="${vals[i] || ''}"></div>`; }).join('')
    + (b >= p.stay ? `<a href="javascript:void(0)" role=button onclick="setTimeout(() => { this.closest('.row').remove(); PARTS[${a}].n--; }, 30)">Delete ${p.title}</a>` : '');
  p.el.append(d); }
function upload() { file.innerHTML = '<button type=button title="Delete File" aria-label="Delete File Resume.pdf">x</button>';
  more(0, ['Robot project', ['01/2020', '02/2020'], 'x']); more(1, ['Coursework', ['01/2020']]); }
document.addEventListener('change', (e) => { const t = e.target; if (!t.matches('[data-day]')) return;
  const ok = !t.value || /^\\d\\d\\/\\d{4}$/.test(t.value);
  t.parentElement.querySelector('[role=alert]').textContent = ok ? '' : 'Please enter a valid date in the format of mm/yyyy.'; if (!ok) t.value = ''; });
</script>""" % ("Tell us about yourself. " * 30)


def _fill(page, a):
    fields = forms.snapshot(page, a.root).fields
    byrule = resume_fill.resolve(fields, DATA)
    for f in fields:
        value = byrule.get(f["id"]) or {"Education 1 — Date Completed": "12/2027", "Education 2 — Date Completed": "06/2026"}.get(f["label"])
        if value and not f["value"]:
            assert forms.fill_field(page, f, value, None) is None, f["label"]


def test_every_date_stays_in_its_own_row(show):
    page, a = show(html=STAYS)
    a.prepare(page, CTX)
    _fill(page, a)  # before the resume is up: whatever is filled in now is in the rows that stay
    page.evaluate("upload()")
    page.wait_for_timeout(100)
    for _ in range(3):  # the third job and the second school come now, beside the boxes that were numbered already
        a.prepare(page, CTX)
        _fill(page, a)
        f = read(page, a)
        assert [[f[f"Work Experience {n} — {what} Date"]["value"] for what in ("Start", "End")] for n in (1, 2, 3)] == [
            ["05/2026", "08/2026"], ["06/2025", "08/2025"], ["09/2024", "05/2025"]]
        assert [f[f"Education {n} — Date Completed"]["value"] for n in (1, 2)] == ["12/2027", "06/2026"]
    assert not [x for x in a.check(page, forms.snapshot(page, a.root), CTX) if "日期" in x]


@pytest.mark.parametrize("box, wrong, said", [("0_0_1_1", "09/2024", ["第 1 段工作（Acme Cloud）的开始日期是 09/2024，简历上是 2026-05"]),
                                              ("0_1_1_2", "05/2026", ["第 2 段工作（Globex）的结束日期是 05/2026，简历上是 2025-08"]),
                                              ("0_1_1_2", "", []), ("0_1_1_2", "2025", [])])
def test_a_date_that_isn_t_the_resumes_is_said_before_next(show, box, wrong, said):
    page, a = show(html=STAYS)
    page.evaluate("upload()")
    a.prepare(page, CTX)
    _fill(page, a)
    page.evaluate("([id, v]) => { document.getElementById('$resume-field_' + id).value = v; }", [box, wrong])
    assert [x for x in a.check(page, forms.snapshot(page, a.root), CTX) if "日期是" in x] == said


def test_the_row_is_known_by_its_company_and_two_jobs_at_one_are_left_alone(monkeypatch):
    row = lambda n, who, start: [{"label": f"Work Experience {n} — {k}", "value": v} for k, v in (("Company", who), ("Start Date", start))]  # noqa: E731
    off = lambda *rows: adapters.entry_dates_off(SimpleNamespace(fields=sum(rows, [])), CTX)  # noqa: E731
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    assert off(row(1, "Globex — Remote", "06/2025"), row(2, "ACME Cloud", "05/2026"), row(3, "Somebody Else", "01/2001")) == []  # the site sorted them anew
    assert len(off(row(1, "Globex", "05/2026"))) == 1
    monkeypatch.setattr(resume, "structured", lambda kind: {"experience": [JOBS[0], {**JOBS[1], "company": "Acme Cloud"}]})
    assert off(row(1, "Acme Cloud", "09/2024")) == []


@pytest.mark.parametrize("label, now, meant, other", [("Work Experience 1 — Start Date", "06/2023", "2026-04", True), ("Work Experience 1 — Start Date", "4/1/2026", "2026-04", False),
                                                      ("Education 1 — Date Completed", "06/2026", "12/2027", True), ("Work Experience 1 — End Date", "Present", "2026-04", False),
                                                      ("Education 2 — End Year", "2025", "2026", True), ("Education 2 — End Year", "2026", "2026-06", False),
                                                      ("Work Experience 1 — Current position", True, True, False), ("When can you start?", "06/2023", "2026-04", False)])
def test_another_month_in_a_row_counts_as_written_over(label, now, meant, other):
    assert runner._other_date({"label": label, "value": now}, meant) is other
