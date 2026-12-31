"""Schools and jobs the site read from the resume, corrected before the form goes on: Dayforce's records, Paylocity's employer
addresses, questions named by the wrong words, picks that vanish. Small local pages, fictional applicant, no network."""
from types import SimpleNamespace

import time

import pytest
from test_site_forms import browser, fields, job, labels, site  # noqa: F401

from jobagent import resume
from jobagent.apply import adapters, forms, resume_fill, runner
from jobagent.apply.adapters import Adapter, Dayforce, Failed

DATA = {"education": [{"school": "University of Michigan", "degree": "M.S. in Computer Science", "level": "master", "field": "Computer Science",
                       "start": "2026-09", "end": "2099-05", "gpa": "3.82/4.00"},
                      {"school": "University of Toronto", "degree": "B.S. in Computer Science", "level": "bachelor", "field": "Computer Science",
                       "start": "2022-09", "end": "2026-02", "gpa": ""}],
        "experience": [{"company": "Acme Cloud", "title": "Intern", "location": "Nanjing, China", "start": "2026-04", "end": "2026-07"},
                       {"company": "Globex", "title": "Trainee", "location": "Ann Arbor, MI", "start": "2025-04", "end": "2025-07"}]}

# a saved record shows its name with Edit / Delete; an open one has the boxes with Update / Cancel. The site invents a third
# school from a course list, and refuses a school that ends in the future without saying so when `strict`
RECORDS = """<main><label>Email Address*<input id=mail required value=alex@example.test></label>
<input type=file id=x_files_resume onchange="fetch('/api/uploadresume').then(read)"><div id=list></div></main><script>
const strict = %s, got = [['University of Michigan, Rackham','','2099-05-01',true,true],['UNIVERSITY OF TORONTO','2022-09-01','2026-02-01',true,true],['','','',true,false]];
function card(i) { const f = document.getElementById('educationHistory-' + i); f.innerHTML = '<h3>' + got[i][0] +
  '</h3><button type=button aria-label="Edit Education History record" onclick="open_(' + i + ')">e</button>' +
  '<button type=button aria-label="Delete Education History record" onclick="ask(' + i + ')">d</button>'; }
function ask(i) { const d = document.createElement('div'); d.setAttribute('role', 'dialog');
  d.innerHTML = 'Delete this item?<button onclick="this.parentElement.remove()">Cancel</button><button>OK</button>';
  d.lastChild.onclick = () => { d.remove(); document.getElementById('educationHistory-' + i).remove(); }; document.body.append(d); }
function open_(i) { const f = document.getElementById('educationHistory-' + i), p = 'jobPostingApplication_educationHistory_' + i, [s, a, b, n] = got[i];
  f.innerHTML = `<div><label for=${p}_schoolName>School</label><input id=${p}_schoolName value="${s}"></div><div><label for=${p}_effectiveStart>Start Date</label>` +
  `<input type=date id=${p}_effectiveStart value="${a}"></div><div><label for=${p}_effectiveEnd>End Date</label><input type=date id=${p}_effectiveEnd value="${b}"></div>` +
  `<div><input type=checkbox id=${p}_notCompleted ${n ? 'checked' : ''}><label for=${p}_notCompleted>Not Completed</label></div>` +
  `<div><label for=${p}_gpa>G.P.A.</label><input id=${p}_gpa></div><button type=button aria-label="Update Education History record">Update</button>` +
  `<button type=button aria-label="Cancel Education History changes">Cancel</button>`;
  f.querySelector('[aria-label^=Update]').onclick = () => { const v = (k) => document.getElementById(p + '_' + k).value;
    if (!v('effectiveStart') || (strict && v('effectiveEnd') > '2090')) return; window.saved = (window.saved || []).concat([[v('schoolName'), v('effectiveStart'), v('effectiveEnd'), v('gpa')]]); got[i][0] = v('schoolName'); card(i); };
  f.querySelector('[aria-label^=Cancel]').onclick = () => { got[i][4] ? card(i) : f.remove(); }; }
function read() { mail.value = 'alex@school.example'; [2, 1, 0].forEach((i) => { const f = document.createElement('form'); f.id = 'educationHistory-' + i;
  list.append(f); got[i][4] ? card(i) : open_(i); }); }
</script>"""


@pytest.mark.parametrize("strict", [False, True])
def test_dayforce_keeps_the_resumes_own_schools_only_and_fills_them_again(site, monkeypatch, tmp_path, strict):  # noqa: F811
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    pdf = tmp_path / "Resume.pdf"
    pdf.write_bytes(b"%PDF")
    page, a, ctx = site(RECORDS % str(strict).lower()), Dayforce(), job(resume_pdf=pdf, row={"company": "Acme", "resume": "SDE"})
    assert a.prepare(page, ctx)
    assert page.input_value("#mail") == "alex@school.example"  # read before anything is typed: the form is filled after this
    F = [f for f in fields(page) if f["label"].startswith("Education")]
    assert {f["label"][:11] for f in F} == {"Education 1", "Education 2"}
    values = resume_fill.resolve(F, DATA)
    for f in F:
        assert forms.fill_field(page, f, values[f["id"]], None) is None if values.get(f["id"]) not in (None, "") or f["kind"] == "checkbox_single" else True
    a.save(page, ctx)
    saved = {s[0]: s[1:] for s in page.evaluate("window.saved")}
    assert saved == {"University of Michigan": ["2026-09-01", "" if strict else "2099-05-31", "3.82"],
                     "University of Toronto": ["2022-09-01", "2026-02-28", ""]}
    assert not a._own_records(page, ctx)  # once: what was saved is not opened again


def test_paylocity_employers_abroad_get_their_country_first(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    one = ("<label for=public-candidate-work-history-address-%d-country>Country</label><input id=public-candidate-work-history-address-%d-country "
           "value='United States'>")
    page, picked = site("<form>" + one % (0, 0) + one % (1, 1) + "</form>"), []
    monkeypatch.setattr(forms, "fill_field", lambda page, f, v, r: picked.append((f["label"], v)))
    assert Adapter()._employer_countries(page, job(row={"company": "Acme", "resume": "SDE"}))
    assert picked == [("Work Experience 1 — Country", "China")]  # "Ann Arbor, MI" says no country: the U.S. one stays


def test_choices_are_named_after_their_question(site):  # noqa: F811
    paylocity = ("<div><div><p><b>Are you able to work on site?</b> (required)</p><div><input type=radio name=a id=a0><label for=a0>Yes</label></div>"
                 "<div><input type=radio name=a id=a1><label for=a1>No</label></div><label>Question Required</label></div></div>")
    dayforce = ("<h2>Questionnaire 1 of 3</h2><fieldset><legend aria-labelledby=q></legend><div><label for=grp><span id=q>Are you 18?</span></label>"
                "<div id=grp aria-required=true><label><input type=radio name=b aria-required=true>Yes</label><label><input type=radio name=b>No</label></div></div></fieldset>")
    got = [(f["label"], f["required"]) for f in fields(site("<form>" + paylocity + dayforce + "</form>"))]
    assert got == [("Are you able to work on site?", True), ("Are you 18?", True)]


@pytest.mark.parametrize("source, name", [("Other", 'If you selected "Other" above, please specify — Additional Details (How did you hear about us?)'),
                                          ("Job Board", "Additional Details")])
def test_a_box_opened_by_other_says_what_it_is_for(site, source, name):  # noqa: F811
    page = site(f"<form><label>How did you hear about us?<select><option>{source}</select></label><label>Additional Details<input></label></form>")
    assert labels(page)[1] == name


def test_dayforces_comment_box_carries_the_question_it_belongs_to(site):  # noqa: F811
    page = site("<form><label>Which university?<select><option>Other</select></label><label>Enter Additional Comments Here<input></label>"
                "<fieldset><legend>Do you need sponsorship?</legend><label><input type=radio name=b checked>Yes</label><label><input type=radio name=b>No</label>"
                "</fieldset><label>Enter Additional Comments Here<input></label><label>Additional Comments<input></label></form>")
    got = labels(page)
    assert got[1] == 'If you selected "Other" above, please specify — Enter Additional Comments Here (Which university?)'
    assert got[3:] == ["Enter Additional Comments Here (Do you need sponsorship?)", "Additional Comments"]


def test_escape_does_not_clear_a_closed_react_select(site):  # noqa: F811
    page = site("<div class='Select%s' id=s><input id=i onkeydown=\"if(event.key=='Escape'){ s.classList.contains('is-open') ? s.classList.remove('is-open') : i.value='' }\"></div>" % " is-open")
    page.fill("#i", "University of Michigan")
    forms.close_list(page)
    forms.close_list(page)
    assert page.input_value("#i") == "University of Michigan" and not page.locator(".is-open").count()


def test_a_degree_list_read_in_part_is_searched():
    school = {"level": "master", "degree": "M.S. in Computer Science"}
    part = ["Integrated Master of Science"] + [f"Diploma {n}" for n in range(120)]
    f = {"kind": "combobox", "editable": True, "options": part}
    assert resume_fill._edu_value(f, "degree", school) == "Master of Science"
    assert resume_fill._edu_value({**f, "options": part + ["Master of Science (MS)"]}, "degree", school) == "Master of Science (MS)"


@pytest.mark.parametrize("base, kind, first, second", [("did you graduate", "combobox", "No", "Yes"), ("not completed", "checkbox_single", True, False),
                                                       ("minor", "text", "", ""), ("end date", "date", "2099-05-31", "2026-02-28")])
def test_finished_or_not_comes_from_the_resumes_dates(base, kind, first, second):
    f = {"kind": kind, "options": ["Yes", "No"] if kind == "combobox" else []}
    assert [resume_fill._edu_value(f, base, s) for s in DATA["education"]] == [first, second]


def test_boxes_the_site_emptied_are_filled_again(site):  # noqa: F811
    page = site("<form><label>Address Line 1*<input id=a required></label><label>State<input id=s></label><label>Skill<input id=k></label></form>")
    typed, qa = {}, []
    for f in fields(page):
        typed[f["id"]] = (SimpleNamespace(field=f, value={"State": "MI", "Skill": "SQL"}.get(f["label"], "123 Main St")), len(qa))
        qa.append({"label": f["label"], "value": typed[f["id"]][0].value, "error": None})
    page.fill("#a", "123 Main St")
    adapter = Adapter()
    runner._refill_emptied(page, adapter, job(), {i: t for i, t in typed.items() if t[0].field["label"] != "Skill"}, qa)
    assert page.input_value("#s") == "MI" and page.input_value("#k") == ""  # a tag box empties itself after every tag


@pytest.mark.parametrize("degree, label, stays", [("B.S. in Mathematics and Applied Mathematics", "Field of Study", True), ("B.S. in Mathematics", "Field of Study", False),
                                                  ("B.S. in Mathematics and Applied Mathematics", "Favourite subject", False)])
def test_the_other_name_of_a_double_major_may_stay(site, degree, label, stays):  # noqa: F811
    """"Mathematics" was picked, the page went back to its own "Applied Mathematics", and nothing was sent."""
    page = site(f"<form><label>{label}<select id=s onchange=\"this.value='Applied Mathematics'\"><option></option><option>Mathematics</option><option selected>Applied Mathematics</option></select></label></form>")
    f = fields(page)[0]
    ctx, qa = job(), [{"label": label, "value": "Mathematics", "error": None}]
    ctx.profile = {**(ctx.profile or {}), "education": [{"degree": degree}]}
    typed = {f["id"]: (SimpleNamespace(field=f, value="Mathematics"), 0)}
    if stays:
        runner._refill_emptied(page, Adapter(), ctx, typed, qa)
        assert qa[0] == {"label": label, "value": "Applied Mathematics", "error": None}
    else:
        with pytest.raises(Failed, match="改了两次没改过来"):
            runner._refill_emptied(page, Adapter(), ctx, typed, qa)


def test_what_the_page_held_is_put_back_when_it_goes(site):  # noqa: F811
    """Ripken Baseball's second application: the state was there until the country was chosen."""
    page = site("<form><label>State<select id=s><option></option><option>Michigan</option></select></label><label>City<input id=c></label></form>")
    stood, qa = {}, []
    for f in fields(page):
        stood[f["id"]] = (SimpleNamespace(field=f, value="Michigan" if f["label"] == "State" else "Ann Arbor"), len(qa))
        qa.append({"label": f["label"], "value": stood[f["id"]][0].value, "error": None})
    page.fill("#c", "Ann Arbor, MI")  # the page's own way of writing it is left alone
    runner._refill_emptied(page, Adapter(), job(), {}, qa, stood)
    assert page.eval_on_selector("#s", "e => e.value") == "Michigan" and page.input_value("#c") == "Ann Arbor, MI" and not any(q["error"] for q in qa)


def test_a_date_written_over_is_put_right(site):  # noqa: F811
    """The first job's start date had turned into the third one's when the page was looked at again."""
    page = site("<form><label>Work Experience 1 — Start Date<input id=a value='06/2023'></label></form>")
    f, qa = fields(page)[0], [{"label": "Work Experience 1 — Start Date", "error": None}]
    runner._refill_emptied(page, Adapter(), job(), {f["id"]: (SimpleNamespace(field=f, value="04/2026"), 0)}, qa)
    assert page.input_value("#a") == "04/2026" and not qa[0]["error"]
    page = site("<form><label>Work Experience 1 — Start Date<input id=a value='06/2023' oninput=\"this.value='06/2023'\"></label></form>")
    f = fields(page)[0]
    with pytest.raises(Failed, match="改了两次没改过来"):
        runner._refill_emptied(page, Adapter(), job(), {f["id"]: (SimpleNamespace(field=f, value="04/2026"), 0)}, qa)


def test_a_declined_answer_takes_the_lists_own_words(site):  # noqa: F811
    page = site("<form><label for=v>Veteran Status</label><button type=button id=v aria-haspopup=listbox onclick=\"l.hidden=false\">--</button></form>"
                "<div role=listbox id=l hidden>" + "".join(f"<div role=option onclick=\"v.textContent='{t}';l.hidden=true\">{t}</div>" for t in
                                                           ("I am a veteran", "I do not wish to answer")) + "</div>")
    f = fields(page)[0]
    assert forms.fill_field(page, f, "Decline to answer", None) is None and page.inner_text("#v") == "I do not wish to answer"


def test_the_college_within_the_university_is_not_the_university(monkeypatch):
    from jobagent import config
    monkeypatch.setattr(config, "profile", lambda: {"education": [{"school": "University of Michigan", "aliases": ["UMich", "Rackham Graduate School"]}]})
    F = [{"id": "u", "label": "University ?", "kind": "combobox", "options": []},
         {"id": "c", "label": "College ?", "kind": "combobox", "options": ["Law School", "Rackham Graduate School - US", "Other"]}]
    assert resume_fill.resolve(F, DATA) == {"u": "University of Michigan", "c": "Rackham Graduate School - US"}
    # asked on a later pass, when the university is picked and only the college is left, with a list that isn't complete
    assert resume_fill.resolve([{**F[1], "options": ["Other"]}], DATA, F) == {"c": "Rackham Graduate School"}


@pytest.mark.parametrize("label, value", [("GPA/Grade (Major) Achieved", ""), ("GPA/Grade (Cumulative) Achieved", None)])
def test_a_major_gpa_nobody_gave_stays_empty(label, value):
    from jobagent import config
    from jobagent.apply import answers
    item = answers._deterministic({"id": "g", "kind": "number", "label": label, "required": False, "value": "", "options": []}, config.profile(), None)
    assert (item.value if item else None) == "" if value == "" else item is None or item.value != "" or item.basis != "default"


def test_a_box_that_stays_empty_is_recorded_so(site, monkeypatch):  # noqa: F811
    """An employer (Paylocity): "Available to Start" ignored what was put in it, and the record said it was filled."""
    monkeypatch.setattr(forms, "fill_field", lambda *a, **k: None)
    page = site("<form><label>Available to Start<input id=a></label></form>")
    f, qa = fields(page)[0], [{"label": "Available to Start", "error": None}]
    runner._refill_emptied(page, Adapter(), job(), {f["id"]: (SimpleNamespace(field=f, value="05/17/2027"), 0)}, qa)
    assert "还是空的" in qa[0]["error"]


def test_a_box_with_a_mask_is_typed_into(site):  # noqa: F811
    page = site("<form><label>Available to Start<input id=a></label></form><script>let typed = false;"
                "a.onkeydown = () => typed = true; a.oninput = () => { if (!typed) a.value = ''; }</script>")
    assert forms.fill_field(page, fields(page)[0], "05/17/2027", None) is None and page.input_value("#a") == "05/17/2027"


def test_skills_are_one_box_of_tags_and_the_sites_own_stay(site):  # noqa: F811
    box = ("<form><label>Skills</label><div class=react-tagsinput><span id=t>{tags}</span><input class=react-tagsinput-input placeholder='Add a skill'></div></form>"
           "<script>const i = document.querySelector('input'); i.onkeydown = (e) => {{ if (e.key === 'Enter') {{ e.preventDefault();"
           "t.insertAdjacentHTML('beforeend', '<span class=react-tagsinput-tag>' + i.value + '</span>'); i.value = ''; }} }}</script>")
    from jobagent import config
    from jobagent.apply import answers
    page = site(box.format(tags=""))
    f = fields(page)[0]
    assert f["tags"] == [] and forms.fill_field(page, f, "SQL, Python, SQL", None) is None
    assert fields(page)[0]["value"] in ("SQL, Python", "SQL, Python, SQL")
    page = site(box.format(tags="<span class=react-tagsinput-tag>SQL</span>"))
    f = fields(page)[0]
    assert f["value"] == "SQL" and answers._deterministic(f, config.profile(), None).value == ""


def test_the_companys_own_name_is_not_a_division():
    """An employer (Dayforce): the site's reading of the resume put the company into "Division / Dept."."""
    w = DATA["experience"][0]
    f = {"kind": "text", "label": "Division / Dept.", "options": []}
    assert resume_fill._work_value({**f, "value": w["company"]}, "division dept", w) == ""
    assert resume_fill._work_value(f, "division dept", {**w, "title": "Intern, Digital Finance Department"}) == "Digital Finance Department"
    assert resume_fill._work_value(f, "division dept", w) is None  # the notes may say
    # the other boxes of the entry are settled already: the page still tells which entry this is
    F = [{"id": i, "kind": "text", "label": f"Work Experience 1 — {l}", "value": v, "options": []} for i, l, v in
         (("t", "Position Title", w["title"]), ("c", "Employer Name", w["company"]), ("d", "Division / Dept.", w["company"]))]
    home = {"id": "h", "kind": "text", "label": "City", "value": "", "options": []}  # the applicant's own, not a job's
    assert resume_fill.resolve([home, F[2]], DATA, [home, *F]) == {"d": ""}
    F[0]["value"] = "Intern, Digital Finance Department"  # Essence: the resume's file says it, the parsed title is only "Intern"
    assert resume_fill.resolve([F[2]], DATA, F) == {"d": "Digital Finance Department"}


def test_a_box_that_turns_into_a_date_box_gets_the_date(site):  # noqa: F811
    """An employer (Paylocity): a text box until the cursor is in it, then the browser's own date box."""
    page = site("<form><label>Available to Start<input id=a></label></form><script>a.onfocus = () => { a.type = 'date'; }</script>")
    assert forms.fill_field(page, fields(page)[0], "05/17/2027", None) is None and page.input_value("#a") == "2027-05-17"


def test_the_apartment_is_written_once():
    """An employer (Paylocity): line 1 suggests addresses, and is asked again after the apartment's own box was filled."""
    from jobagent.apply.answers import _own_address
    p = {"contact": {"address": {"street": "310 Main St", "line2": "Apt 2"}}}
    one = {"id": "1", "kind": "text", "label": "Address Line 1"}
    two = {"id": "2", "kind": "text", "label": "Address Line 2(optional)"}
    assert _own_address([one], p, [one, two])["1"].value == "310 Main St"
    assert _own_address([one], p, [one])["1"].value == "310 Main St, Apt 2"


def test_a_choice_that_turns_into_a_text_box_is_not_waited_for(site):  # noqa: F811
    """Several employers (Paylocity): "Other" is replaced by a text box as soon as it is picked."""
    page = site("<form><fieldset><legend>How did you hear about us?</legend><label><input type=radio name=h value=a>Job Board</label>"
                "<label><input type=radio name=h value=o onclick=\"setTimeout(() => this.closest('fieldset').innerHTML = '<input name=x>')\">Other</label></fieldset></form>")
    start = time.time()
    assert forms.fill_field(page, fields(page)[0], "Other", None) is None and time.time() - start < 8


def test_an_uploaded_file_named_inside_its_box_counts(site):  # noqa: F811
    """An employer: the box is drawn anew after the upload and its input is empty, the name stays."""
    box = "<form><label for=r>Upload Resume*</label><label class=file-wrapper><input type=file id=r required><span>{}</span></label></form>"
    assert fields(site(box.format("Resume_Alex_Rivera.pdf")))[0]["value"] == "Resume_Alex_Rivera.pdf"
    assert fields(site(box.format("Choose a file (.pdf)")))[0]["value"] == ""


def test_a_source_list_without_an_allowed_one_says_what_it_offers(monkeypatch):
    """Qube (Greenhouse): the message said the list was empty; it had seven sources, none of them allowed."""
    monkeypatch.setattr(forms, "close_list", lambda page: None)
    f = {"label": "How did you learn about this internship?", "options": ["Hackathon", "QRT Careers Page"]}
    err = forms._fill_first(SimpleNamespace(wait_for_timeout=lambda ms: None), f, [("Internet", None)], lambda v, pick: "（看到的选项：无）")
    assert "没有允许选的来源" in err and "Hackathon、QRT Careers Page" in err


@pytest.mark.parametrize("label, value, options, want", [
    ("Education 1 — State", "MO", ["--", "Mississippi", "Missouri", "Montana"], "Missouri"),
    ("State", "Missouri", ["MI", "MN", "MO"], "MO"), ("State/Province", "Virginia", ["Virginia", "West Virginia"], "Virginia")])
def test_a_state_is_found_by_its_code_or_its_name(site, label, value, options, want):  # noqa: F811
    """An employer (Paylocity): codes for the home address, full names for the school."""
    page = site(f"<form><label for=v>{label}</label><button type=button id=v aria-haspopup=listbox onclick=\"l.hidden=false\">--</button></form>"
                "<div role=listbox id=l hidden>" + "".join(f"<div role=option onclick=\"v.textContent='{o}';l.hidden=true\">{o}</div>" for o in options) + "</div>")
    assert forms.fill_field(page, fields(page)[0], value, None) is None and page.inner_text("#v") == want
    page = site(f"<form><label>{label}<select>" + "".join(f"<option>{o}</option>" for o in options) + "</select></label></form>")
    assert forms.fill_field(page, fields(page)[0], value, None) is None and page.eval_on_selector("select", "e => e.selectedOptions[0].text") == want
    assert forms._other_state_name({"label": "Work model"}, "OR") is None


def test_a_box_the_site_switched_off_is_not_recorded_as_filled(site):  # noqa: F811
    """An employer (Ashby): "Still Student?" greys the end date out and empties it."""
    page = site("<form><label>End Date<select id=e><option></option><option>December</option></select></label><label>City<input id=c></label>"
                "<label><input type=checkbox id=s onclick=\"e.value='';e.disabled=true\">Still Student?</label></form>")
    typed, qa = {}, []
    for f in fields(page)[:2]:
        typed[f["id"]] = (SimpleNamespace(field=f, value="December" if f["kind"] == "select" else "Ann Arbor"), len(qa))
        qa.append({"label": f["label"], "value": typed[f["id"]][0].value, "basis": "fact", "error": None})
    page.select_option("#e", "December")
    page.fill("#c", "Ann Arbor")
    runner._note_switched_off(page, typed, qa)
    assert [q["value"] for q in qa] == ["December", "Ann Arbor"]
    page.check("#s")
    runner._note_switched_off(page, typed, qa)
    assert [(q["value"], q["basis"]) for q in qa] == [("", "网页变灰，不用填"), ("Ann Arbor", "fact")]



# A box that suggests addresses: it swallows the "B" typed by hand; "keeps" says whether it keeps text nobody picked.
SUGGESTS = """<form><label for=a>%s</label><input id=a role=combobox aria-autocomplete=list aria-controls=l required><ul id=l role=listbox></ul>
<label>City<input id=c></label></form><script>
const known = ['310 Main St, De Soto, MO', '310 Main Blvd, Apt 2, Saint Louis, MO'], keeps = %s; let picked = '';
a.onkeypress = e => e.key !== 'B';
a.oninput = () => { l.innerHTML = ''; known.filter(k => k.startsWith(a.value.slice(0, 8))).forEach(k => {
  const o = document.createElement('li'); o.setAttribute('role', 'option'); o.textContent = k;
  o.onmousedown = () => { picked = a.value = '310 Main Blvd'; l.innerHTML = ''; }; l.append(o); }); };
a.onblur = () => { l.innerHTML = ''; if (!keeps && a.value !== picked) setTimeout(() => a.value = '', 1200); };
</script>"""


@pytest.mark.parametrize("label", ["Address Line 1", "Work Experience 2 — Address Line 1", "Street Address (required)"])
@pytest.mark.parametrize("keeps", ["true", "false"])
def test_a_street_is_put_whole_into_a_box_that_suggests_addresses(site, label, keeps):  # noqa: F811
    page = site(SUGGESTS % (label, keeps))
    f = fields(page)[0]
    assert f["kind"] == "combobox" and f["editable"]
    assert forms.fill_field(page, f, "310 Main Blvd", None) is None
    assert page.input_value("#a") == "310 Main Blvd"
    if keeps == "false":  # nothing in its list begins with this street: said so, not a neighbour's address
        assert forms.fill_field(page, fields(page)[0], "77 Oak Ave", None) and "De Soto" not in page.input_value("#a")


def test_the_apartment_is_written_once_where_line_1_suggests_addresses():
    from jobagent.apply.answers import _own_address
    p = {"contact": {"address": {"street": "310 Main Blvd", "line2": "Apt 2"}}}
    one, two = {"id": "1", "kind": "combobox", "editable": True, "label": "Address Line 1"}, {"id": "2", "kind": "text", "label": "Address Line 2(optional)"}
    assert {k: v.value for k, v in _own_address([one, two], p).items()} == {"1": "310 Main Blvd", "2": "Apt 2"}
    assert _own_address([{**one, "editable": False}], p) == {}  # a list to choose from is not a place to type


def test_a_former_employers_country_is_tried_twice(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    page = site("<form><label for=public-candidate-work-history-address-0-country>Country</label><input id=public-candidate-work-history-address-0-country value='United States'></form>")
    said = ["Timeout 15000ms exceeded", None]
    monkeypatch.setattr(forms, "fill_field", lambda *a: said.pop(0))
    assert Adapter()._employer_countries(page, job(row={"company": "Acme", "resume": "SDE"})) and said == []
    monkeypatch.setattr(forms, "fill_field", lambda *a: "Timeout")
    with pytest.raises(Failed, match="没选上 China"):
        Adapter()._employer_countries(page, job(row={"company": "Acme", "resume": "SDE"}))


def test_a_degree_still_being_studied_for_is_not_a_finished_one():
    """An employer: "Masters Degree (Complete)" was picked for a master's that ends in a year; the final check stopped it."""
    now, done = ({"level": level, "degree": "", "start": "2022-09", "end": end} for level, end in (("master", "2099-05"), ("bachelor", "2026-02")))
    both = ["Bachelors Degree (Complete)", "Bachelors Degree (Incomplete)", "Masters Degree (Complete)", "Masters Degree (Incomplete)"]
    f = {"kind": "combobox", "options": both}
    assert [resume_fill._edu_value(f, "degree", s) for s in (now, done)] == ["Masters Degree (Incomplete)", "Bachelors Degree (Complete)"]
    assert resume_fill._edu_value({**f, "options": ["Bachelor - in progress", "Master - completed", "Master - currently enrolled"]}, "degree", now) == "Master - currently enrolled"
    assert resume_fill._edu_value({**f, "options": ["Bachelors Degree (Complete)", "Masters Degree (Complete)"]}, "degree", now) is None
    assert resume_fill._edu_value({**f, "options": ["Bachelor's Degree", "Master's Degree"]}, "degree", now) == "Master's Degree"


def test_a_minor_on_the_resume_goes_only_beside_its_own_degree():
    school = {"level": "bachelor", "degree": "B.S. in Mathematics", "minor": "Computer Science"}
    box = {"kind": "text", "options": []}
    assert resume_fill._edu_value(box, "minor", school) == "Computer Science"
    assert resume_fill._edu_value(box, "second major", school) == ""  # a minor isn't a second major
    assert resume_fill._edu_value(box, "minor", {"level": "master", "degree": "M.S. in Business Analytics"}) == ""


@pytest.mark.parametrize("shown, change", [("Computer Science, Micro-", "Computer Science"), ("computer science", None), ("Biology", "Computer Science")])
def test_a_minor_cut_off_by_the_site_is_written_again(monkeypatch, shown, change):
    """An employer and ArchWell: "Computer Science, Micro-" was taken for right, and the final check stopped both."""
    from jobagent.apply import answers
    f = {"id": "m", "label": "Education 1 — Minor", "kind": "text", "value": shown, "options": []}
    monkeypatch.setattr(answers.resume_fill, "resolve", lambda fields, data, *a, **k: {"m": "Computer Science"})
    monkeypatch.setattr(answers, "structured_resume", lambda kind: {"education": [], "experience": []})
    monkeypatch.setattr(answers.config, "settings", lambda: {"applying": {"structured_resume": True}})
    out = answers.plan([f], None, answers.config.profile(), {"id": "1", "company": "Acme", "title": "Intern", "resume": "X"}, None, page=[f])
    assert [i.value for i in out.items] == ([change] if change else []) and [i.value for i in out.kept] == ([] if change else [shown])
