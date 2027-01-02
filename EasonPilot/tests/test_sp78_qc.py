"""QC of batch 72 (Phenom's contact boxes, second phones, calendars): made-up pages, fictional applicant."""
import pytest
from test_site_forms import browser, job, site  # noqa: F401

from jobagent import config
from jobagent.apply import forms, reuse
from jobagent.apply.ats_phenom import Phenom

ROW = {"url": "https://careers.example.test/us/en/job/EXAUS80863EXTERNALENUS?ats=phenom", "company": "Example Glass", "title": "Intern"}
OWN, SCHOOL = "alex.rivera@example.com", "alex@example.edu"


def me():
    mine = config.profile()
    return {**mine, "contact": {**mine["contact"], "email": OWN, "school_email": SCHOOL}}


def box(i, label, value="", star=False, says="", cls="note"):
    return (f'<div class="field field-string"><label class="control-label" for="{i}">{label}{"<span class=required>*</span>" if star else ""}</label>'
            f'<input type="text" id="{i}" {"required" if star else ""} value="{value}"><span class="{cls}">{says}</span></div>')


def look(site, *boxes, **kw):  # noqa: F811
    page, a = site('<div class="phenom-form-container"><form class="rjsf">' + "".join(boxes) + '<button type="button">Next</button></form></div>'), Phenom()
    a.tidy(page)
    return page, a.check(page, forms.snapshot(page, a.root), job(row=ROW, **{"profile": me()} | kw))


def said(label, value, basis="fact"):
    return {"label": label, "kind": "text", "value": value, "basis": basis, "error": None, "nth": 0}


@pytest.mark.parametrize("basis, value, want", [
    (reuse.BASIS, OWN, OWN), (reuse.BASIS + "（页面上已填好）", OWN, OWN), ("fact", OWN, OWN),
    (reuse.BASIS, "someone@example.org", SCHOOL), ("llm", OWN, SCHOOL)])  # only what is known to be his own
def test_a_mail_address_known_from_the_trial_run_is_put_back_too(site, basis, value, want):  # noqa: F811
    """Viega's "E-Mail" is answered "as in the trial" when it is really sent: the site's own address stayed there and went out."""
    page, out = look(site, box("m", "E-Mail", SCHOOL, True), qa=[said("E-Mail", value, basis)])
    assert not out and page.input_value("#m") == want


@pytest.mark.parametrize("left, stops", [(SCHOOL, 1), (OWN, 0), ("", 0)])
def test_the_last_look_knows_it_as_well(site, left, stops):  # noqa: F811
    page = site('<div class="phenom-form-container"><form class="rjsf"><h2>Review</h2><button type="submit">Submit</button></form></div>')
    seen = [{"label": "E-Mail", "nth": 0, "value": OWN}, {"label": "E-Mail", "nth": 0, "value": left}]
    assert len(Phenom().check_before_submit(page, job(row=ROW, profile=me(), qa=[said("E-Mail", OWN, reuse.BASIS)], seen=seen))) == stops


def test_the_same_words_on_a_later_page_stay_empty(site):  # noqa: F811
    """A referee's box: no star, left empty."""
    page, out = look(site, box("m", "Email Address"), box("c", "City", "Austin"), qa=[said("Email Address", OWN), said("City", "Ann Arbor")])
    assert not out and page.input_value("#m") == "" and page.input_value("#c") == "Ann Arbor"


@pytest.mark.parametrize("name, stops", [("Alex", 0), ("Mary Ann", 0), ("", 0), ("O'Neil", 1)])
def test_a_standing_hint_for_letters_stops_no_name_of_letters(site, name, stops):  # noqa: F811
    page, out = look(site, box("f", "First Name", name, True, "Only alphabets and space are allowed."))
    assert len(out) == stops and page.input_value("#f") == name


@pytest.mark.parametrize("label, left_empty", [
    ("Secondary Phone", True), ("Alternate Phone Number", True), ("Other Phone (optional)", True), ("Contact — Additional Mobile", True), ("Secondary Number", True),
    ("Home / Other Phone", False), ("Mobile or other phone", False), ("Phone (primary or secondary phone)", False), ("Please describe any additional telephone sales experience", False), ("Primary Phone", False)])
def test_which_box_is_for_a_second_phone(label, left_empty):
    f = {"id": "x", "kind": "text", "label": label, "required": False}
    assert Phenom().filled(f) is left_empty and not Phenom().filled({**f, "required": True})


@pytest.mark.parametrize("words, left_empty", [
    ("I agree to receive text messages about jobs", True), ("Would you like to opt-in to receiving text messages from the recruiter for this role in relation to the hiring process?", True),
    ("I have read the Privacy Notice, agree that my data are processed for this application, and agree to receive emails about it.", False),
    ("I certify that my answers are true. I understand that I will receive an email.", False), ("I consent to a background check and to receiving its results by e-mail.", False)])
def test_a_yes_to_more_than_messages_is_asked(words, left_empty):
    assert Phenom().filled({"id": "x", "kind": "checkbox_single", "label": words, "required": False}) is left_empty


@pytest.mark.parametrize("label, want", [("Current salary", "Negotiable"), ("Pay at your last job", "Negotiable"), ("Desired salary", "25")])
def test_what_he_asks_for_is_not_what_he_earns(site, label, want):  # noqa: F811
    mine = {**me(), "defaults": {**config.profile()["defaults"], "salary_expectation": "Negotiable", "salary_if_number": {"hour": 25}}}
    page, _ = look(site, box("x", label, "Negotiable", True, "Please enter numbers only", "error-detail"), profile=mine)
    assert page.input_value("#x") == want


@pytest.mark.parametrize("token", ['Loyal<button class="close rbt-close"><span>×</span></button>', '<div class="rbt-token-label">Loyal</div><button class="close rbt-close"><span>×</span><span class="sr-only">Remove</span></button>'])
@pytest.mark.parametrize("many", [0, 1, 2])
def test_the_picks_of_a_list_in_either_build(site, token, many):  # noqa: F811
    page = site('<label for="h">How</label><div class="rbt"><div class="rbt-input-multi"><div>' + f'<div class="rbt-token">{token}</div>' * many
                + '<input type="text" id="h" role="combobox" aria-autocomplete="list" aria-haspopup="listbox" value=""></div></div></div>')
    assert [f["value"] for f in forms.snapshot(page, None).fields] == [", ".join(["Loyal"] * many)]


CALENDAR = """<div class="react-datepicker-wrapper"><input data-ja-id="d" id="d" value="OLD" data-held="OLD"></div><div style="height:30px"><button id="next" onclick="this.textContent='pressed'">Next</button></div>
<script>d.onclick = () => { if (document.querySelector('.react-datepicker-popper')) return; const p = document.createElement('div'); p.className = 'react-datepicker-popper';
  p.style = 'position:absolute;top:30px;left:0;z-index:9;background:#fff;width:600px;height:400px'; d.parentElement.after(p); p.innerHTML = `<div class="react-datepicker"><div class="react-datepicker__header">HEAD</div>
  <div class="react-datepicker__day react-datepicker__day--017" aria-label="Choose Friday, January 17th, 2026">17</div></div>`; };
document.addEventListener('mousedown', (e) => { const p = document.querySelector('.react-datepicker-popper'); if (p && !e.target.closest('.react-datepicker-popper, .react-datepicker-wrapper')) { p.remove(); d.value = d.dataset.held; } });</script>"""


@pytest.mark.parametrize("head", ["January 2026", "<select><option>2025</option><option>2026</option></select>"])
@pytest.mark.parametrize("old", ["", "01/01/2026"])
def test_a_calendar_without_the_month_is_shut_again(site, head, old):  # noqa: F811
    """Every site with this calendar: it lay open over the next boxes and the button."""
    page = site(CALENDAR.replace("HEAD", head).replace("OLD", old))
    assert forms.fill_field(page, {"id": "d", "kind": "text", "label": "Available from", "required": False}, "05/17/2027", lambda v: None)
    assert page.input_value("#d") == old and not page.locator(".react-datepicker-popper").count()
    page.click("#next", timeout=2000)
    assert page.inner_text("#next") == "pressed"
