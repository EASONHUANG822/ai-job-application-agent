"""Oracle Recruiting Cloud: pages and emails as seen with a fictional applicant. Nothing goes online."""
import json
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import default
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import ats_oracle, forms
from jobagent.apply.adapters import Adapter, Blocked, Skip, adapter_for
from jobagent.apply.ats_oracle import Oracle, _spellings, best_place, best_zip, identity_code, pod
from jobagent.apply.mail import Mailbox

ME, POD = "alex@example.com", "abcd.fa"
JOB = "https://abcd.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/7"
CLICK = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=20)
PROFILE = {"contact": {"email": ME, "phone": "(555) 010-0199", "address": {
    "street": "1 Oak St", "line2": "Apt 3", "city": "St. Louis", "county": "St. Louis City", "state": "Missouri", "zip": "63101",
    "country": "United States"}}}


def mail(sender="abcd.fa.sender@workflow.email.us-phoenix-1.ocs.oraclecloud.com", body="pass code : 123456\nSincerely,\nAcme Recruiting Team",
         to=ME, sent=None, auth="mx.google.com; dmarc=pass", subject="Confirm your identity"):
    m = EmailMessage(policy=default)
    m["From"], m["To"], m["Date"], m["Subject"], m["Authentication-Results"] = sender, to, sent or CLICK + timedelta(seconds=5), subject, auth
    m.set_content(body)
    return m


def code(m, company="Acme"):
    return identity_code(m, ME, POD, company, CLICK)


def test_code_only_from_this_employer():
    assert pod(JOB) == POD
    assert code(mail()) == "123456"
    # Several employers send it from their own address; they are known by the name they sign with
    assert code(mail(sender="jobs@acme.com")) == "123456"
    assert code(mail(sender="jobs@acme.com", body="entering the following one-time passcode:\n654321\nWarm regards,\nAcme Talent Acquisition Team")) == "654321"
    assert code(mail(sender="jobs@acme.com", subject="Acme - Career Site Verification Code", body="Thank you for applying. Your one-time verification code "
                     "is: 654321.\nThank you,\nAcme Talent Acquisition Team")) == "654321"  # An employer
    assert code(mail(sender="jobs@acme.com", body="one-time pass code : 654321\nBest Regards, Acme Global Talent Acquisition."), company="Acme Technologies") == "654321"  # An employer
    assert code(mail(sender="jobs@acme.com", body="one-time pass code : 654321\nBest Regards, Acme Global Talent Acquisition."), company="Globex") is None
    assert code(mail(sender="jobs@acme.com"), company="Globex") is None
    for signed, company in (("American Global Talent", "American Express"), ("First Global Talent", "First Solar"), ("Global Talent Acquisition", "Global Payments")):
        assert code(mail(sender="jobs@acme.com", body=f"pass code : 654321\nBest Regards, {signed}."), company=company) is None
    assert code(mail(sender="zzzz.fa.sender@workflow.email.ocs.oraclecloud.com", body="pass code : 123456")) is None  # another employer
    assert code(mail(auth="mx.google.com; dmarc=fail")) is None
    assert code(mail(to="someone@else.com")) is None
    assert code(mail(sent=CLICK - timedelta(minutes=5))) is None                                # an older code
    assert code(mail(subject="Your receipt")) is None
    assert code(mail(body="pass code : 123456, code : 999999\nSincerely,\nAcme Recruiting")) is None
    assert code(mail(body="code https://acme.com/123456\nSincerely,\nAcme Recruiting")) is None  # never out of a link


def test_code_signed_by_a_daughter_company():
    """An employer's Princess signs as "Holland America Group", from the address Oracle uses for everybody."""
    signed = {"sender": "no-reply@oracle.com", "body": "pass code : 654321\nSincerely,\nHolland America Group Recruiting Team."}
    assert code(mail(**signed), company="Carnival Corporation") == "654321"
    assert code(mail(**signed, sent=CLICK + timedelta(seconds=40)), company="Carnival Corporation") is None  # too late to be known by its time
    assert code(mail(**signed, auth="dmarc=fail"), company="Carnival Corporation") is None
    assert code(mail(**{**signed, "sender": "no-reply@oracle.com.example"}), company="Carnival Corporation") is None
    # Blue Cross Blue Shield of Michigan signs as "BCBSM Career Section", from its own place on Oracle's older servers
    assert code(mail(sender="abcd.fa.sender.3@workflow.mail.us2.cloud.oracle.com", body="pass code : 654321\nSincerely,\nBCBSM Career Section Recruiting Team."), company="Blue Cross") == "654321"
    assert code(mail(sender="wxyz.fa.sender.3@workflow.mail.us2.cloud.oracle.com", body="pass code : 654321\nSincerely,\nBCBSM Career Section Recruiting Team."), company="Blue Cross") is None


def test_a_code_known_by_its_time_waits_for_a_better_one(monkeypatch):
    """Another employer's late mail from Oracle's one address may come first."""
    other = mail(sender="no-reply@oracle.com", body="pass code : 111111\nSincerely,\nMarriott Recruiting Team.")
    daughter = mail(sender="no-reply@oracle.com", body="pass code : 654321\nSincerely,\nHolland America Group Recruiting Team.")
    clock = {"t": 0.0}

    def ask(polls):
        box, looks = {}, iter(polls)

        class Inbox:
            __init__ = login = __exit__ = lambda self, *a, **kw: None
            __enter__ = lambda self: self
            select = lambda self, *a, **kw: ("OK", [b""])

            def uid(self, *a):
                box.update(next(looks, {}))
                return "OK", [b" ".join(box)]
        monkeypatch.setattr(ats_oracle.imaplib, "IMAP4_SSL", Inbox)
        monkeypatch.setattr(ats_oracle, "_peek", lambda m, uid, part: box[uid])
        monkeypatch.setattr(ats_oracle, "_arrived", lambda m, uids, since: list(uids))
        monkeypatch.setattr(ats_oracle, "time", SimpleNamespace(monotonic=lambda: clock["t"], sleep=lambda s: clock.update(t=clock["t"] + s)))
        return ats_oracle.wait_for_code(Mailbox(ME, "x"), POD, "Acme", CLICK, timeout=60)
    assert ask([{b"1": daughter}]) == "654321"
    assert ask([{b"1": other}, {b"2": daughter}]) is None
    assert ask([{b"1": other}, {b"2": mail()}]) == "123456"


def test_two_different_codes_are_never_guessed(monkeypatch):
    box = {b"1": mail(), b"2": mail(body="pass code : 222222\nSincerely,\nAcme Recruiting Team")}

    class IMAP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, *a): pass
        def select(self, folder, readonly):
            assert readonly
            return "OK", []
        def uid(self, what, *a): return "OK", [b" ".join(box)] if what == "search" else []

    monkeypatch.setattr(ats_oracle.imaplib, "IMAP4_SSL", IMAP)
    monkeypatch.setattr(ats_oracle, "_peek", lambda m, uid, part: box[uid])
    monkeypatch.setattr(ats_oracle.time, "sleep", lambda s: None)
    inbox = Mailbox(ME, "fictional")
    assert ats_oracle.wait_for_code(inbox, POD, "Acme", CLICK, timeout=1) is None
    del box[b"2"]
    assert ats_oracle.wait_for_code(inbox, POD, "Acme", CLICK, timeout=1) == "123456"


def test_the_applicants_own_city_and_county():
    a = PROFILE["contact"]["address"]
    rows = ["63101, University City, St Louis, MO", "63101, Saint Louis, St Louis, MO", "63101, St. Louis, Saint Louis (Ind City), MO"]
    assert best_zip(rows, a) == rows[2]
    assert best_zip(rows[:1], a) is None


def test_a_list_of_plain_zip_codes_and_of_cities():
    a = PROFILE["contact"]["address"]
    assert best_zip(["63129", "63101"], a) == "63101" and best_zip(["63101-1234, University City"], a) is None
    assert best_place(["Saint Louis Park, MN", "Saint Louis, MO"], "St. Louis", a) == "Saint Louis, MO"
    assert best_place(["Saint Louis Park", "Saint Louis"], "St. Louis", a) == "Saint Louis" and best_place(["St Louis, MI"], "St. Louis", a) is None
    assert best_place(["Saint Louis, Michigan", "Saint Louis, Missouri"], "St. Louis", a) == "Saint Louis, Missouri"
    assert _spellings("St. Louis") == ["St. Louis", "Saint Louis", "St Louis"] and _spellings("Boston") == ["Boston"]


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    p = browser.new_page()
    yield p
    p.close()


APPLY = """<button onclick="document.body.innerHTML = `<label>Email Address <input name='primary-email'></label>
  <input id='honey' name='website' style='position:absolute;left:-999px'>
  <input type='checkbox' id='legal-disclaimer-checkbox' required><label for='legal-disclaimer-checkbox'>I agree with the terms</label>
  <button onclick='next()'>Next</button>`">Apply Now</button>"""


def visit(page, after, status=200, late="", apply=APPLY):
    page.route("**/*", lambda r: r.fulfill(status=status, body="Error 403--Forbidden") if "recruitingCE" in r.request.url else
               r.fulfill(content_type="text/html", body=f"<body><h1>Intern</h1>{apply}<script>function next() {{ {after} }}</script></body>"))
    ctx = SimpleNamespace(profile=PROFILE, qa=[], row={"url": JOB, "company": "Acme"}, mailbox=None, code_active=False, posting="")
    reads = []

    def read(p, root):
        snap = forms.snapshot(p, root)
        if late and not reads:
            p.evaluate("h => document.body.insertAdjacentHTML('beforeend', h)", late)
        reads.append(1)
        return snap

    Oracle().open(page, ctx.row, ctx, read)
    return ctx


FORM = "history.pushState({}, '', '/hcmUI/CandidateExperience/en/sites/CX_1/job/7/apply/section/1'); document.body.innerHTML = '<div class=input-row><input name=lastName></div>'"


def test_a_new_address_goes_straight_to_the_form(page):
    # the cookie banner is drawn just after the page was read, over the button
    late = """<div id="onetrust-consent-sdk" style="position:fixed;inset:0;background:#fff">
      <button onclick="this.parentElement.remove()">Accept All Cookies</button></div>"""
    ctx = visit(page, f"window.typed = [document.querySelector('[name=primary-email]').value, honey.value]; {FORM}", late=late)
    assert page.evaluate("window.typed") == [ME, ""]
    assert [q["label"] for q in ctx.qa] == ["I agree with the terms"]


def test_messages_one_can_do_without_are_not_agreed_to(page):
    # The same box says "I agree to receive recruiting related messages"; there it is required
    after = "window.ticked = document.querySelector('#legal-disclaimer-checkbox').checked; " + FORM
    assert not visit(page, after, apply=APPLY.replace(" required>", ">")).qa and page.evaluate("window.ticked") is False
    assert [q["label"] for q in visit(page, after).qa] == ["I agree with the terms"] and page.evaluate("window.ticked") is True


def test_a_consent_link_over_the_page_is_clicked(page):
    # An employer: "Agree and Proceed" is a link, not a button
    visit(page, FORM, late="""<div style="position:fixed;inset:0;background:#fff" id="w"><a id="consent_prompt_submit" href="#"
      onclick="document.getElementById('w').remove(); return false">Agree and Proceed</a></div>""")


def test_a_refusal_stops_the_job(page):
    with pytest.raises(Blocked, match="403"):
        visit(page, "fetch('/hcmRestApi/resources/latest/recruitingCEVerificationTokens')", status=403)


def test_a_picture_check_stops_the_job(page):
    # JP Morgan: pictures to pick, right after the email address
    with pytest.raises(Blocked, match="人机验证"):
        visit(page, """document.body.insertAdjacentHTML('beforeend',
          '<iframe src="https://newassets.hcaptcha.com/captcha/v1/x/static/hcaptcha.html#frame=challenge" width=400 height=600></iframe>')""")


def test_an_earlier_application_is_not_sent_again(page):
    with pytest.raises(Skip):
        visit(page, "document.body.innerHTML = '<h1>You have already applied for this job.</h1>'")


# The list of the first letters stands there and goes when the search has answered; "St. Louis" finds nothing,
# the ZIP codes are listed once the city is known
YANFENG = """<div class="address-form-element"><input name="country" value="United States"><input name="addressLine1"><input name="city"><input name="region2"><input name="postalCode"></div>
<div id="list" role="listbox"></div><script>
  const has = {city: ['Saint Louis Park, MN', 'Saint Louis, MO'], region2: ['Missouri', 'Mississippi'], postalCode: ['63129', '63101']}, box = (n) => document.querySelector(`[name=${n}]`);
  const show = (n, texts) => { list.innerHTML = texts.map((t) => `<div role="option">${t}</div>`).join('');
    for (const o of list.children) o.onclick = () => { box(n).value = o.textContent; list.innerHTML = ''; }; };
  let wait;
  for (const n in has) box(n).addEventListener('input', () => { clearTimeout(wait); if (n === 'postalCode' && !box('city').value) return;
    if (n === 'city') { show(n, ['Saint Louis, MO']); list.style.pointerEvents = 'none'; }
    wait = setTimeout(() => { list.style.pointerEvents = ''; show(n, has[n].filter((t) => t.toLowerCase().startsWith(box(n).value.toLowerCase()))); }, 900); });
</script>"""


def test_a_city_spelled_another_way_and_a_zip_that_comes_last(page):
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=YANFENG))
    page.goto(JOB)
    ctx = SimpleNamespace(profile=PROFILE, qa=[], row={"url": JOB})
    assert Oracle()._fill_address(page, ctx)
    assert [page.locator(f"[name={n}]").input_value() for n in ("addressLine1", "city", "region2", "postalCode")] == ["1 Oak St", "Saint Louis, MO", "Missouri", "63101"]


ROW = '<div class="input-row"><input type="checkbox" class="input-row__hidden-control" id="{0}"><label for="{0}">{1}</label></div>'
QUESTIONS = """<h2>More About You</h2><div class="input-row"><label class="input-row__label">Do you need sponsorship? *</label>
  <div class="cx-select-pills-container" aria-label="Do you need sponsorship? *" aria-required="true">
  <button role="radio" aria-checked="false">Yes</button><button role="radio" aria-checked="true">No</button></div></div>
  <div class="input-row"><label>Select the races you identify with.</label>
  <input type="checkbox" class="input-row__hidden-control" id="r1"><label for="r1">Asian</label>
  <input type="checkbox" class="input-row__hidden-control" id="r2"><label for="r2">White</label></div>""" + \
  ROW.format("v", "Disabled Veteran") + ROW.format("m", "I agree to receive marketing emails") + \
  '<div id="onetrust-consent-sdk"><input type="checkbox" id="c1" style="display:none"></div>'


def test_every_question_is_read_on_its_own(page):
    page.set_content(QUESTIONS)
    got = {f["label"]: f for f in forms.snapshot(page, None).fields}
    assert list(got) == ["Do you need sponsorship?", "Select the races you identify with.",
                         "More About You — Disabled Veteran", "More About You — I agree to receive marketing emails"]
    ask = got["Do you need sponsorship?"]
    assert (ask["kind"], ask["options"], ask["value"], ask["required"]) == ("buttons", ["Yes", "No"], ["No"], True)
    assert got["Select the races you identify with."]["options"] == ["Asian", "White"]


SELECT = """<label for="g">Gender</label><input id="g" class="cx-select-input" role="combobox" autocomplete="off">
<div class="cx-select__list" id="list" style="display:none"><div role="row"><div role="gridcell">Male</div></div><div role="row"><div role="gridcell">Prefer not to say</div></div></div>
<script>const g = document.getElementById('g'), l = document.getElementById('list');
 g.onclick = () => l.style.display = 'block';
 for (const c of l.querySelectorAll('[role=gridcell]')) c.onclick = () => { g.value = c.innerText; l.style.display = 'none'; g.focus(); };
 g.onkeydown = (e) => { if (e.key === 'Escape') g.value = ''; };</script>"""


def test_a_pick_survives_the_escape_that_follows(page):
    # An employer: gender and veteran status were recorded as filled and stood empty on the page
    page.set_content(SELECT)
    box = next(f for f in forms.snapshot(page, None).fields if f["label"] == "Gender")
    assert forms.fill_field(page, box, "Prefer not to say", lambda v: None) is None
    page.keyboard.press("Escape")
    assert page.locator("#g").input_value() == "Prefer not to say"


def test_a_lost_or_rejected_answer_is_reported(page):
    page.set_content('<label for="a">Gender</label><input id="a"><div class="input-row input-row--invalid">Phone Enter a valid number.</div>')
    ctx = SimpleNamespace(qa=[{"label": "Gender", "kind": "text", "value": "Prefer not to say", "error": None, "nth": 0}])
    said = Oracle().check(page, forms.snapshot(page, None), ctx)
    assert any("Gender" in s and "空" in s for s in said) and any("Enter a valid number" in s for s in said)
    assert Oracle().check_before_submit(page, ctx) == ["页面标红：Phone Enter a valid number."]


PLUS = """<div class="input-row"><label class="input-row__label input-row__label--required">Which range do you expect?</label>
<ul class="cx-select-pills-container" aria-label="Which range do you expect?">
<li><button type="button" class="cx-select-pill-section">20,000 - 49,000</button></li>
<li><button type="button" class="cx-select-pill-section">Prefer not to say</button></li></ul></div>
<script>for (const b of document.querySelectorAll('button')) b.onclick = () => b.setAttribute('aria-pressed', b.getAttribute('aria-pressed') !== 'true');</script>"""


def test_a_required_question_with_plus_buttons(page):
    # The program did not see this question and passed the application with it empty
    page.set_content(PLUS)
    assert Oracle().page_says_empty(page) == ["Which range do you expect?"]
    ask, = forms.snapshot(page, None).fields
    assert (ask["kind"], ask["required"], ask["options"], ask["value"]) == ("checkbox", True, ["20,000 - 49,000", "Prefer not to say"], [])
    assert forms.fill_field(page, ask, ["20,000 - 49,000"], lambda v: None) is None
    ask, = forms.snapshot(page, None).fields
    assert forms.fill_field(page, ask, ["Prefer not to say"], lambda v: None) is None
    assert forms.snapshot(page, None).fields[0]["value"] == ["Prefer not to say"]
    assert Oracle().page_says_empty(page) == []


def test_a_required_box_of_an_unknown_kind_is_reported(page):
    row = '<div class="input-row{}"><span class="input-row__label input-row__label--required">{} *</span><div class="new-widget"></div></div>'
    page.set_content(row.format("", "Shift") + row.format(" input-row--filled", "Site"))
    assert Oracle().page_says_empty(page) == ["Shift"]


# the section as several employers draw it: entries as tiles, one small form at a time, a second to delete
HISTORY = """<div class="profile-item-container"><div id="tiles"></div>
<div class="profile-item-content--form" id="small" style="display:none">
 <label>Employer Name *<input id="who"></label><label>Job Title<input id="what"></label>
 <label>Start Date Month<input id="sm"></label><label>Start Date Year<input id="sy"></label>
 <label>End Date Month<input id="em"></label><label>End Date Year<input id="ey"></label>EXTRA</div>
<div id="act" style="display:none"><button onclick="shut()">Cancel</button><button onclick="add()">Add experience</button></div>
<button class="apply-flow-profile-item-tile__new-tile" id="new" onclick="show(true)">Add experience</button></div>
<script>
const months = ['January','February','March','April','May','June','July','August','September','October','November','December'];
const el = (id) => document.getElementById(id), mm = (m) => String(months.indexOf(m) + 1).padStart(2, '0');
function show(on) { small.style.display = act.style.display = on ? '' : 'none'; el('new').style.display = tiles.style.display = on ? 'none' : ''; }
function tile(title, rest, bad) { const t = document.createElement('article');
  t.className = 'apply-flow-profile-item-tile' + (bad ? ' apply-flow-profile-item-tile--invalid' : '');
  t.innerHTML = `<div>${title}</div><div>${rest}</div><button aria-label="Delete" class="apply-flow-profile-item-tile__delete-icon">x</button>`;
  t.querySelector('button').onclick = () => setTimeout(() => t.remove(), 600); tiles.append(t); }
function shut() { small.querySelectorAll('input').forEach((i) => i.value = ''); show(false); }
function add() { window.added = (window.added || 0) + 1;
  const t = [what.value, `${who.value} ${mm(sm.value)}/${sy.value} - ${mm(em.value)}/${ey.value}`]; setTimeout(() => tile(...t), 400); shut(); }
</script>"""
JOBS = {"experience": [{"company": "Globex", "title": "Data Intern", "start": "2026-04", "end": "2026-07", "location": "Nanjing, China", "bullets": ["Built reports"]},
                       {"company": "Initech", "title": "Intern", "start": "2024-06", "end": "2024-09", "location": "Nanjing, China", "bullets": []}]}


def history(page, monkeypatch, extra="", before="", data=JOBS, html=HISTORY, fresh=True):
    """One visit to the form. `fresh`: nothing is known of an earlier one."""
    monkeypatch.setattr(ats_oracle, "structured", lambda kind: data)
    if fresh:
        (config.DATA_DIR / "oracle_history.json").unlink(missing_ok=True)
    page.set_content(html.replace("EXTRA", extra))
    page.evaluate(before or "() => 0")
    ctx, a = SimpleNamespace(qa=[], row={"resume": "DS"}), Oracle()
    changed = a._add_history(page, ctx)
    assert a._too_many(page) == []
    return changed, page.locator(".apply-flow-profile-item-tile").all_inner_texts(), ctx.qa


def again(page):
    """JS that draws the entries now on the page, for the next visit."""
    kept = page.locator(".apply-flow-profile-item-tile").evaluate_all("ts => ts.map((t) => [...t.querySelectorAll('div')].map((d) => d.innerText))")
    return f"() => {json.dumps(kept)}.forEach((t) => tile(...t))"


def test_past_jobs_are_added_from_the_resume(page, monkeypatch):
    changed, tiles, qa = history(page, monkeypatch)
    assert changed and ["Globex 04/2026 - 07/2026" in tiles[0], "Initech 06/2024 - 09/2024" in tiles[1], len(tiles)] == [True, True, 2]
    assert [q["label"] for q in qa] == ["Work Experience 1", "Work Experience 2"]
    changed, once_more, qa = history(page, monkeypatch, before=again(page), fresh=False)
    assert not changed and once_more == tiles and page.evaluate("window.added") == 2  # nothing was added again
    assert [q["basis"] for q in qa] == ["resume-data（页面上已填好）"] * 2


def test_what_an_earlier_visit_left_is_cleared(page, monkeypatch):
    # A small form left open came back as "Unnamed Job Title, Fields to fix: 1", and both checks passed it
    left = """() => { tile('Unnamed Job Title', 'Fields to fix: 1', true); tile('Data Intern', 'Globex 07/2026'); tile('Cook', 'Diner 06/2020 - 09/2020') }"""
    page.set_content(HISTORY.replace("EXTRA", ""))
    page.evaluate(left)
    assert Oracle().page_says_empty(page) == ["没填完的一条经历（Unnamed Job Title Fields to fix: 1 x）"]
    changed, tiles, qa = history(page, monkeypatch, before=left)
    assert changed and len(tiles) == 2 and page.evaluate("window.added") == 2 and not any("Diner" in t for t in tiles)
    assert any("Globex 04/2026 - 07/2026" in t for t in tiles) and Oracle().page_says_empty(page) == []
    assert [q["label"] for q in qa] == ["Work Experience 1", "Work Experience 2"]


def test_a_section_on_a_later_page_waits_for_its_page(page, monkeypatch):
    """Four pages, all drawn, the later ones hidden. Each entry's button was pressed for 5 s in vain on the
    first page, and what an earlier visit had left could not be deleted there: the application broke off."""
    monkeypatch.setattr(ats_oracle, "structured", lambda kind: JOBS)
    (config.DATA_DIR / "oracle_history.json").unlink(missing_ok=True)
    page.set_content('<div id="second" style="display:none">' + HISTORY.replace("EXTRA", "") + "</div>")
    page.evaluate("() => tile('Cook', 'Diner 06/2020 - 09/2020')")
    ctx, a, tiles = SimpleNamespace(qa=[], row={"resume": "DS"}), Oracle(), page.locator(".apply-flow-profile-item-tile")
    assert not a._add_history(page, ctx) and not ctx.qa and tiles.count() == 1 and a._too_many(page) == []
    page.evaluate("() => { second.style.display = '' }")
    assert a._add_history(page, ctx) and tiles.count() == 2 and not any("Diner" in t for t in tiles.all_inner_texts())
    page.evaluate("() => { second.style.display = 'none' }")  # on to the third page
    assert not a._add_history(page, ctx) and a._too_many(page) == []


# Its small form has no dates, and its lists have neither the school nor the major
SCHOOLS = {"education": [{"school": "Lincoln University", "degree": "M.S.", "level": "master", "field": "Business Analytics", "start": "2026-09", "end": "2028-05"},
                         {"school": "Nanjing University", "degree": "B.S.", "level": "bachelor", "field": "Mathematics and Applied Mathematics", "start": "2021-09", "end": "2025-06"}]}
SCHOOL_FORM = HISTORY.replace("Add experience", "Add education").replace("Employer Name *", "School *").replace("Job Title", "Major")
SCHOOL_FORM = SCHOOL_FORM.replace("Start Date Month", "x1").replace("Start Date Year", "x2").replace("End Date Month", "x3").replace("End Date Year", "x4").replace(
    "const t = [what.value,", "if (/^Nanj/.test(who.value)) { who.value = 'Other - Not Listed'; what.value = 'Applied Mathematics'; }\n  const t = [what.value,").replace(
    " ${mm(sm.value)}/${sy.value} - ${mm(em.value)}/${ey.value}", "")


def test_a_school_the_employers_lists_lack_is_not_added_twice(page, monkeypatch):
    changed, tiles, qa = history(page, monkeypatch, data=SCHOOLS, html=SCHOOL_FORM)
    assert changed and len(tiles) == 2 and len(qa) == 2 and "Lincoln University" in tiles[0] and "Other - Not Listed" in tiles[1]
    for _ in range(2):
        changed, once_more, qa = history(page, monkeypatch, data=SCHOOLS, html=SCHOOL_FORM, before=again(page), fresh=False)
        assert not changed and once_more == tiles and len(qa) == 2
    # another resume, or entries nobody noted down: all of it is done again
    other = {"education": [{**SCHOOLS["education"][0], "field": "Statistics"}, SCHOOLS["education"][1]]}
    assert len(history(page, monkeypatch, data=other, html=SCHOOL_FORM, before=again(page), fresh=False)[1]) == 2
    assert len(history(page, monkeypatch, data=SCHOOLS, html=SCHOOL_FORM, before=again(page), fresh=True)[1]) == 2


def test_the_record_of_a_school_says_what_the_list_had_instead(page, monkeypatch):
    """The record said "Lincoln University", the entry on the page "George Lincoln University"."""
    def fill(page_, f, value, given, real=ats_oracle.fill_field):
        err = real(page_, f, value, given)
        if value == "Nanjing University":
            f["picked"] = "Other (Not Listed)"
        return err
    monkeypatch.setattr(ats_oracle, "fill_field", fill)
    qa = history(page, monkeypatch, data=SCHOOLS, html=SCHOOL_FORM)[2]
    assert "页面上选的" not in qa[0]["value"] and qa[1]["value"].endswith("页面上选的：School = Other (Not Listed)")


def test_a_certificate_is_not_the_degree(page, monkeypatch):
    # the list an employer has: "Masters" also matched "Masters Certificate"
    names = ["", "Associates", "BA/BS", "Masters Certificate", "MBA", "MA/MS", "PhD"]
    box = "<label>Degree *<select id='deg' required>" + "".join(f"<option>{n}</option>" for n in names) + "</select></label>"
    html = SCHOOL_FORM.replace("window.added = ", "(window.got = window.got || []).push(deg.value); deg.value = ''; window.added = ")
    history(page, monkeypatch, extra=box, data=SCHOOLS, html=html)
    assert page.evaluate("window.got") == ["MA/MS", "BA/BS"]


def test_a_degree_that_is_typed_in_is_the_plain_name_of_it(page, monkeypatch):
    # A plain box, not a list; both schools were left out, and it takes no application without one
    monkeypatch.setattr(ats_oracle.resume_fill.config, "bachelor_kind", lambda: "science")
    box = "<label>Degree *<input id='deg' required></label>"
    html = SCHOOL_FORM.replace("window.added = ", "(window.got = window.got || []).push(deg.value); deg.value = ''; window.added = ")
    changed, tiles, qa = history(page, monkeypatch, extra=box, data=SCHOOLS, html=html)
    assert page.evaluate("window.got") == ["Master of Science", "Bachelor of Science"] and len(tiles) == len(qa) == 2


def test_a_degree_no_list_has_is_logged_with_what_the_list_has(page, monkeypatch, caplog):
    caplog.set_level("INFO")
    box = "<label>Degree *<select id='deg' required><option></option><option>Secondary</option><option>Apprenticeship</option></select></label>"
    changed, tiles, qa = history(page, monkeypatch, extra=box, data=SCHOOLS, html=SCHOOL_FORM)
    assert tiles == [] and qa == [] and "它的选项：Secondary、Apprenticeship" in caplog.text


def test_the_same_school_twice_is_never_finished(page, monkeypatch):
    history(page, monkeypatch, data=SCHOOLS, html=SCHOOL_FORM)
    a, ctx = Oracle(), SimpleNamespace(qa=[], row={"resume": "DS"})
    a._add_history(page, ctx)
    page.evaluate("() => tile('Applied Mathematics', 'Other - Not Listed')")
    assert a.check_before_submit(page, ctx) == ["教育经历在页面上有 3 条，简历只有 2 条"]
    assert a._add_history(page, ctx) and page.locator(".apply-flow-profile-item-tile").count() == 2  # and it is put right
    page.locator(".apply-flow-profile-item-tile__delete-icon").first.click()
    page.wait_for_timeout(900)
    page.evaluate("() => tile('Applied Mathematics', 'Other - Not Listed')")
    assert a.check_before_submit(page, ctx) == ["教育经历在页面上有 2 条，有两条一模一样"]


def test_a_job_that_asks_for_more_than_the_resume_says_is_left_out(page, monkeypatch):
    changed, tiles, qa = history(page, monkeypatch, extra="<label>Supervisor Name *<input id='boss'></label>")
    assert tiles == [] and qa == [] and not page.locator("#small").is_visible()


def test_what_the_adapter_filled_is_not_filled_again():
    a = Oracle()
    code_ = {"id": "f1", "label": "Country code", "kind": "combobox", "value": "+1"}
    assert not a.filled(code_)
    a._us = True
    assert a.filled(code_) and not a.filled({**code_, "value": ""})
    assert not Adapter().filled(code_)
    # reading a resume into the form would overwrite answers; the resume's own box stays
    assert not a.relevant({"id": "x", "kind": "file", "label": "Import your profile from resume"})
    assert a.relevant({"id": "y", "kind": "file", "label": "or Upload Resume"})


def test_the_resume_of_an_earlier_visit_is_removed_once(page):
    page.set_content('<button aria-label="Remove Resume" onclick="this.remove(); window.n = (window.n || 0) + 1">Remove Resume</button>')
    a, ctx = Oracle(), SimpleNamespace(qa=[])
    assert a._drop_old_resume(page, ctx) and not a._drop_old_resume(page, ctx)
    assert page.evaluate("window.n") == 1


def test_a_saved_resume_that_shows_up_late_is_not_taken_for_this_jobs(page):
    # It was drawn after prepare() had looked, and nothing was uploaded
    page.set_content('<button>Remove Resume</button>')
    a, ctx = Oracle(), SimpleNamespace(qa=[])
    assert any("上次留下" in s for s in a.check(page, forms.snapshot(page, None), ctx))
    ctx.qa.append({"label": "or Upload Resume", "kind": "file", "value": "resume", "error": None, "nth": 0})
    assert a.check(page, forms.snapshot(page, None), ctx) == [] and not a._drop_old_resume(page, ctx)


def test_code_boxes_that_flash_up_again_are_not_a_second_question(page):
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<div class='pin-code-input'><input></div>"))
    page.goto(JOB)
    page.evaluate(f"() => {{ setTimeout(() => {{ {FORM} }}, 900) }}")
    Oracle()._wait(page, [], left=ats_oracle.PIN)
    assert ats_oracle._FORM_URL.search(page.url) and page.locator("[name=lastName]").count() == 1


def test_an_empty_page_is_not_a_finished_one(page):
    page.set_content("""<script>setTimeout(() => document.body.innerHTML = '<div class="input-row"><input></div>', 900)</script>""")
    ats_oracle._drawn(page, 2, ".input-row")
    assert page.locator("input").count() == 1


def test_adapter_for():
    assert isinstance(adapter_for("oracle", JOB), Oracle)


def test_only_the_employers_that_let_us_in(tmp_path, monkeypatch):
    # Oracle stays on the manual list, except for the sites named in allowed_sites
    import copy
    import time
    from collections import Counter
    from contextlib import nullcontext
    from jobagent import config
    from jobagent.apply import runner
    from jobagent.db import DB
    from jobagent.models import Posting
    from jobagent.rules import job_id
    cfg = copy.deepcopy(config.settings())
    cfg["applying"] |= {"unsupported": ["oracle"], "allowed_sites": ["abcd.fa.ocs.oraclecloud.com"]}
    monkeypatch.setattr(config, "settings", lambda: cfg)
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runner, "BrowserSession", lambda *a, **k: nullcontext(object()))
    monkeypatch.setattr(runner, "read_credentials", lambda path: {})
    monkeypatch.setattr(runner.Mailbox, "from_env", staticmethod(lambda email: None))
    monkeypatch.setattr(runner, "_record", lambda db, row, out, mode: None)
    monkeypatch.setattr(runner, "apply_job", lambda session, row, ctx: runner.Outcome("dry_run", "ok"))
    db = DB(tmp_path / "jobs.db")
    for name, url in (("Open", JOB), ("Shut", JOB.replace("abcd", "wxyz"))):
        db.upsert(Posting("Simplify", name, "SWE Intern", url, ["Chicago, IL"], "Software", int(time.time())))
        db.update(job_id(url), stage="eligible")
    db.commit()
    got = {r["company"]: o.status for r, o in runner._run_apply(db, "dry_run", 5, None, True, False, 1, type("LLM", (), {"usage": Counter()})(), None)}
    assert got == {"Open": "dry_run", "Shut": "blocked"}


def test_oracles_address_without_the_hyphen_goes_by_time_too():
    """"DANY Recruitment" <noreply@oracle.com> is the Manhattan District Attorney's Office: the code had come, and wasn't taken."""
    signed = {"sender": "noreply@oracle.com", "body": "pass code : 654321\nSincerely,\nDANY Recruitment"}
    assert code(mail(**signed), company="Acme County Attorney's Office") == "654321"
    assert code(mail(**signed, sent=CLICK + timedelta(seconds=40)), company="Acme County Attorney's Office") is None
    assert code(mail(**{**signed, "sender": "noreply@oracle.com.example"}), company="Acme County Attorney's Office") is None
    assert code(mail(**signed, auth="mx.google.com; dmarc=fail"), company="Acme County Attorney's Office") is None
