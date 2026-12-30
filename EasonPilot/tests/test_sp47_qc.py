"""QC of batch 47. Local pages, fictional applicant, no network."""
import html
import json
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import answers, ats_phenom, forms
from jobagent.apply.adapters import Blocked
from jobagent.apply.ats_phenom import Phenom
from jobagent.apply.ats_taleo import Taleo

L = "I understand that if I am employed I will be required to sign a nondisclosure/nonsolicitation agreement"


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b.new_page()
        b.close()


@pytest.fixture
def yes(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"sign_later_if_hired": True, "arbitration": True}})


@pytest.mark.parametrize("text", [
    L + " and to abide by all rules and regulations of Lockton Companies, Inc.", L + " and abide by the policies of the Company.",
    "If I am hired I agree to sign a noncompete agreement if required to sign.", "If employed, I may be required to agree to and sign a noncompete agreement.",
    "I agree to notify the Company of any noncompete agreements that I may have already signed with former employers."])
def test_what_comes_later_goes_on(yes, text):
    assert not answers.binding_sentences(text)


@pytest.mark.parametrize("text", [
    *(L + " and to abide by the rules of " + x + "." for x in ("Lockton Noncompete Agreement", "Class Action Waiver", "Jury Waiver", "Training Repayment", "Drug Testing", "Two Year Noncompete")),
    "I agree to notify the Company of any noncompete agreements that I may have already signed with former employers and to abide by all rules and policies of the Company.",
    *(t.replace("NC", w) for w in ("noncompete", "non-compete") for t in (
        "As a condition of employment I agree to a NC covenant and am required to sign the agreement.", "I agree to the company's NC agreement and if hired I am required to sign it.",
        "I understand that during the pre-employment process I am required to sign a NC agreement and if hired another agreement.",
        "I understand that I am required to sign a NC agreement if hired or not."))])
def test_what_binds_now_stops(yes, text):
    assert answers.binding_sentences(text)


@pytest.mark.parametrize("label, right", [
    ("Are you legally qualified to work in the United States? (If hired, you will be required to submit proof of U.S. citizenship or visa status.)", "Yes"),
    ("Are you a citizen? (If hired, you will be required to submit proof of U.S. citizenship or visa status.)", "No"),
    ("Are you a citizen of the U.S.? Proof of U.S. citizenship or visa status is needed.", "No"),
    ("This position requires U.S. citizenship. Are you legally qualified to work in this role? Proof of U.S. citizenship or visa status will be requested.", "No"),
    ("Are you legally qualified to work as a nurse in Missouri?", None)])
def test_citizen_or_allowed_to_work(label, right):
    p = {"name": {"first": "Alex", "last": "Rivera"}, "eeo": {}, "work_authorization": {"authorized_to_work_in_us": True, "us_citizen_or_permanent_resident": False, "requires_sponsorship_now_or_future": False,
                                                                                       "requires_sponsorship_now": False, "authorized_for_any_employer": False, "holds_work_permit": False}}
    f = {"id": "a", "label": label, "kind": "radio", "options": ["Yes", "No"], "required": True}
    turned_down = {v for v in ("Yes", "No") if answers._sensitive_conflict(f, v, p)}
    assert turned_down == ({"Yes", "No"} - {right} if right else set())


A, SAY = "(314) 555-0100", "Please enter a valid phone number"


def box(i, label, value=A, more="", after="", cls="field field-string"):
    return f'<div class="{cls}"><label for="{i}">{label}</label><input id="{i}" value="{value}" {more}>{after}</div>'


def live(takes, wait=100, blink=False):
    return """<script>(() => { const c = document.getElementById('a'), s = document.createElement('div'); s.className = 'errors'; c.parentElement.append(s);
      const look = () => { s.textContent = new RegExp(%s).test(c.value) ? '' : '%s'; }; if (%s) c.addEventListener('input', () => { s.textContent = ''; });
      c.addEventListener('blur', () => setTimeout(look, %d)); look(); })()</script>""" % (json.dumps(takes), SAY, json.dumps(blink), wait)


@pytest.mark.parametrize("body, now, stops", [
    (box("a", "Mobile Phone") + live(r"^\+1\d{10}$", 700, True), "+13145550100", False),  # the words go while it is typed and come back
    (box("a", "Mobile Phone", more='maxlength="11"') + live(r"^\+1\d{9,10}$"), "3145550100", True),  # "+1314555010" is another number
    (box("a", "Mobile Phone", after=f'<p class="help-block">{SAY} with area code.</p>'), A, False),
    (box("a", "Mobile Phone", more='aria-invalid="false"', after=f"<p>{SAY} with area code.</p>"), A, False),
    (box("a", f"Mobile Phone ({SAY})"), A, False),
    (box("a", "Mobile Phone", after="<p>This is a valid phone number</p>"), A, False),
    ('<div class="field field-object">' + box("a", "Mobile Phone", cls="row") + box("b", "Reference phone", "555", cls="row", after=f'<div class="errors">{SAY}</div>') + "</div>", A, False),
    (box("a", "Telephone") + live(r"^\d{10}$"), "3145550100", False),
    (box("a", "Mobile Phone") + live("^never$"), "+1 3145550100", True)])
def test_the_phone_at_phenom(page, monkeypatch, body, now, stops):
    monkeypatch.setattr(ats_phenom.TidyAdapter, "check", lambda self, *a: [])
    page.set_content(f'<div class="phenom-form-container"><form class="rjsf">{body}<button type="button">Next</button></form></div>')
    a = Phenom()
    said = a.check(page, forms.snapshot(page, a.root), SimpleNamespace(row={}))
    assert page.input_value("#a") == now and bool(said) is stops


def pick(n, on, q):
    return f"<fieldset><legend>{q}</legend>" + "".join(f'<span><input type="radio" id="{n}{v}" name="{n}" value="{v}"{" checked" if v == on else ""}><label for="{n}{v}">{v}</label></span>' for v in ("Yes", "No")) + "</fieldset>"


def area(label="Please provide additional details"):
    return f'<label for="x">{label}</label><textarea id="x"></textarea>'


HIDDEN = '<div style="display:none"><label for="s">State</label><select id="s"><option>Texas</option></select></div>'


@pytest.mark.parametrize("body, marked", [
    (pick("a", "Yes", "Relatives?") + area(), True), (pick("a", "Yes", "Relatives?") + HIDDEN + area(), True), (pick("a", "Yes", "Relatives?") + '<textarea id="x"></textarea>', True),
    (pick("a", "Yes", "Are you 18?") + pick("b", "", "Relatives?") + area(), False),
    (pick("a", "Yes", "Are you 18?") + '<label for="n">School</label><input id="n">' + area(), False),
    (pick("a", "Yes", "Are you 18?") + area("Additional comments"), False), (pick("a", "Yes", "Are you 18?") + area("Why do you want to work here? Please explain"), False)])
def test_the_box_under_that_answer_and_no_other(page, body, marked):
    page.unroute_all()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
    page.goto("https://acme.taleo.net/careersection/2/jobapply.ftl")
    page.set_content('<div role="alert">You must provide an explanation for the answer "Yes".</div>' + body)
    a = Taleo()
    a.tidy(page)
    f = next(f for f in forms.snapshot(page, a.root).fields if f["kind"] == "textarea")
    assert (f["label"] == "If Yes, please explain" and f["required"]) is marked and (marked or not f["required"])


TICKS = ["Yes, I have a disability, or have had one in the past", "No, I do not have a disability and have not had one in the past", "I do not want to answer"]
CC305 = """Voluntary Self-Identification of Disability Form CC-305 OMB Control Number 1250-0005. We are a federal contractor or subcontractor. The law requires us to provide equal employment opportunity to qualified
 people with disabilities. Completing this form is voluntary, and we hope that you will choose to do so. Your answer is confidential. No one who makes hiring decisions will see it. Your decision to complete the form and your
 answer will not harm you in any way. PUBLIC BURDEN STATEMENT: According to the Paperwork Reduction Act of 1995 no persons are required to respond to a collection of information unless such collection displays a valid OMB control number."""
ARB = "Mutual Arbitration Agreement. By signing below I agree that every dispute goes to binding arbitration and I waive my right to a jury trial and to any class action."


def paper(ids=(6, 7, 8, 9, 10), other=(106, 107, 108, 109, 110)):
    kinds = [("textbox", "Name"), ("textbox", "Date"), *(("checkbox", t) for t in TICKS)]
    return {"pages": [{"fields": [{"fieldId": i, "htmlFieldId": h, "fieldType": k, "value": "", "required": True, "editable": True, "dateField": t == "Date", "accessibilityText": t}
                                  for i, h, (k, t) in zip(ids, other, kinds)]}], "dateFormat": "M/d/yy", "accessibilityText": "<h1>Voluntary Self-Identification of Disability</h1> Form CC-305 OMB Control Number 1250-0005"}


def sheet(p, words):
    """As on the site: the tick's id ends in "-shadow", and the page around it reads the tick's value."""
    row = lambda f: f'<input type="checkbox" id="{f["fieldId"]}-shadow" value="" onclick="this.value = this.checked ? \'Yes\' : \'\'">' if f["fieldType"] == "checkbox" else f'<input type="text" id="{f["fieldId"]}">'  # noqa: E731
    return f"<body><div>{words}</div>" + "".join(f'<p>{row(f)}{f["accessibilityText"]}</p>' for f in p["pages"][0]["fields"]) + "</body>"


def viewer(p, src, style=""):
    return f'<div style="{style}"><input type="text" class="pdf-data" style="display:none" value="{html.escape(json.dumps(p))}"><iframe id="document-html-viewer" src="/{src}" style="height:300px;width:600px"></iframe></div>'


def fill_sheet(page, monkeypatch, body, frames):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "eeo": {"disability": "Decline to answer"}})
    page.unroute_all()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=frames.get(r.request.url.rsplit("/", 1)[1], "<body></body>")))
    page.goto("https://acme.taleo.net/careersection/2/x")
    page.set_content(body)
    page.wait_for_timeout(200)
    try:
        return Taleo()._paper(page, SimpleNamespace(qa=[], resume_pdf=None, job=None))
    except Blocked:
        return "stops"


def holds(page):
    return [f.evaluate("[...document.querySelectorAll('input:not([type=hidden])')].map((e) => e.type === 'checkbox' ? (e.checked ? e.parentElement.innerText.trim() : '') : e.value).filter(Boolean)") for f in page.frames[1:]]


@pytest.mark.parametrize("body, frames", [
    (viewer(paper(), "a", "display:none") + viewer(paper(), "b"), {"a": sheet(paper(), CC305), "b": sheet(paper(), ARB)}),  # the data of one sheet, the frame of another
    (viewer(paper(), "a") + viewer(paper(), "b"), {"a": sheet(paper(), CC305), "b": sheet(paper(), ARB)}),
    (viewer(paper(), "a"), {"a": sheet(paper(), CC305 + "<h2>" + ARB)}),
    (viewer(paper(), "a"), {"a": sheet(paper(), ARB)})])
def test_nothing_is_signed_beside_an_agreement(page, monkeypatch, body, frames):
    assert fill_sheet(page, monkeypatch, body, frames) == "stops"
    assert not any(holds(page))


@pytest.mark.parametrize("ids, other", [((6, 7, 8, 9, 10), (106, 107, 108, 109, 110)), ((50, 51, 8, 9, 10), (150, 151, 7, 8, 9))])
def test_the_tick_is_the_one_in_the_profile(page, monkeypatch, ids, other):
    """Also where the second numbers of one list are the first numbers of the other."""
    p = paper(ids, other)
    assert fill_sheet(page, monkeypatch, viewer(p, "a"), {"a": sheet(p, CC305)}) is True
    assert holds(page)[0][2:] == [TICKS[2]]


def test_a_sheet_that_comes_late_is_waited_for(page, monkeypatch):
    late = f"<body><script>setTimeout(() => {{ document.body.innerHTML = {json.dumps(sheet(paper(), CC305)[6:-7])}; }}, 1500)</script></body>"
    assert fill_sheet(page, monkeypatch, viewer(paper(), "a"), {"a": late}) is True
