"""Oracle: applications the site holds back after Submit, as seen at Tradeweb, SCOR and an employer.
A fictional applicant; nothing goes online and no mailbox is read."""
import json
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import code_access
from jobagent.apply import ats_oracle, forms, runner
from jobagent.apply.adapters import Blocked, Skip
from jobagent.apply.ats_oracle import Oracle
from jobagent.apply.mail import Mailbox
from jobagent.db import DB
from jobagent.models import Posting
from jobagent.rules import job_id

ME = "alex@example.com"
JOB = "https://abcd.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/7"
PROFILE = {"contact": {"email": ME, "phone": "(555) 010-0199", "address": {
    "street": "1 Oak St", "line2": "Apt 3", "city": "St. Louis", "county": "St. Louis City", "state": "Missouri", "zip": "63101", "country": "United States"}}}
CHECKED = [{"label": "First Name", "kind": "text", "value": "Alex", "basis": "profile", "error": None, "nth": 0},
           {"label": runner.REVIEW_LABEL, "kind": "text", "value": "通过", "basis": "", "error": None, "nth": 0}]
TODAY = date.today()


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


@pytest.fixture
def job(tmp_path):
    db = DB(tmp_path / "jobs.db")
    db.upsert(Posting("Simplify", "Acme", "Intern", JOB, ["Ann Arbor, MI"], "Software", int(time.time())))
    db.commit()
    yield db, db.get(job_id(JOB))
    db.close()


def context(job, tmp_path, monkeypatch, code="123456", mode="submit", reviewer=lambda *a: []):
    db, row = job
    monkeypatch.setattr(code_access, "mailbox", lambda a: Mailbox(ME, "x"))
    asked = []
    monkeypatch.setattr(ats_oracle, "wait_for_code", lambda box, site, company, since, timeout=0: asked.append(since) or code)
    ctx = runner.ApplyContext(llm=None, profile=PROFILE, mode=mode, mailbox=None, credentials=None, shots_dir=tmp_path, db_path=tmp_path / "jobs.db")
    ctx.row, ctx.reviewer = row, reviewer
    return ctx, asked


def sent_before(job, day, answers=CHECKED):
    db, row = job
    db.add_attempt(row["id"], "submit", runner.SUBMITTING, "", answers, [], JOB)
    db.conn.execute("UPDATE attempts SET at = ?", (f"{day}T08:39:00",))
    db.add_attempt(row["id"], "submit", "failed", "提交后页面报错", answers, [], JOB)
    db.commit()


HELD = """<body><h1>You already applied for this job.</h1><p>You previously applied for job requisition Summer 2027 Internship, New York, NY,
  United States on {day}. Do you want to confirm your job application?</p>
  <button onclick="window.gone = 1">REMOVE</button> <button onclick="{after}">CONFIRM</button></body>"""
THANKS = "document.body.innerHTML = '<h1>Thank you for your job application.</h1>'"
ONLY_SAID = "document.body.innerHTML = '<h1>You already applied for this job.</h1><p>You may also view other jobs.</p>'"


def held(page, day=None, after=THANKS):
    html = HELD.format(day=f"{day or TODAY:%m/%d/%Y}", after=after)
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
    page.goto(JOB)


def confirm(page, ctx):
    a, qa, shots = Oracle(), [], []
    ctx.qa = qa
    return runner._confirm_earlier(page, a, *a.waits_for_yes(page), ctx, qa, shots, shots.append), qa


@pytest.mark.parametrize("after", [THANKS, ONLY_SAID])
def test_our_own_application_is_confirmed(page, job, tmp_path, monkeypatch, after):
    held(page, after=after)
    sent_before(job, TODAY)
    out, qa = confirm(page, context(job, tmp_path, monkeypatch)[0])
    assert out.status == "submitted" and qa == CHECKED  # the record says what went in
    assert page.evaluate("window.gone") is None
    marks = [a["status"] for a in job[0].conn.execute("SELECT status FROM attempts ORDER BY id")]
    assert marks == ["submitting", "failed", "submitting"]


def test_the_day_may_differ_by_the_time_zone_only(page, job, tmp_path, monkeypatch):
    held(page, TODAY - timedelta(days=1))
    sent_before(job, TODAY)
    assert confirm(page, context(job, tmp_path, monkeypatch)[0])[0].status == "submitted"


def test_an_application_we_know_nothing_about_is_left_to_the_person(page, job, tmp_path, monkeypatch):
    held(page, after="window.pressed = 1")
    ctx = context(job, tmp_path, monkeypatch)[0]
    with pytest.raises(Blocked, match="对不上"):  # no record at all
        confirm(page, ctx)
    sent_before(job, TODAY - timedelta(days=9))
    with pytest.raises(Blocked, match="对不上"):  # ours is of another day
        confirm(page, ctx)
    job[0].conn.execute("UPDATE attempts SET at = ?, answers = ?", (f"{TODAY}T08:39:00", json.dumps(CHECKED[:1])))
    job[0].commit()
    with pytest.raises(Blocked, match="总核对"):  # it never passed the last check
        confirm(page, ctx)
    ctx.mode = "dry_run"
    with pytest.raises(Blocked, match="试填"):
        confirm(page, ctx)
    assert page.evaluate("[window.pressed, window.gone]") == [None, None] and not ctx.submit_clicked


def test_a_yes_that_changes_nothing_is_not_a_success(page, job, tmp_path, monkeypatch):
    held(page, after="")
    sent_before(job, TODAY)
    a = Oracle()
    a.say_yes()
    assert not a.is_success(forms.snapshot(page, None))
    page.set_content("<h1>You already applied for this job.</h1><button>Confirm</button>")  # its words changed
    assert not a.is_success(forms.snapshot(page, None))
    monkeypatch.setattr(ats_oracle, "QUIET", 0)
    page.set_content("<h1>You already applied for this job.</h1>")
    assert a.is_success(forms.snapshot(page, None)) and not Oracle().is_success(forms.snapshot(page, None))


CODE = f"""<h1>You're almost done</h1><p>The verification code was sent to this email address: {ME}. When you get the code, type the code into the
  field to confirm your identity and complete your job application.</p>
  <div class="pin-code-input">{'<input maxlength=1>' * 6}</div><button onclick="done()">Verify</button><button onclick="window.again = 1">Send New Code</button>"""


def submit_page(page, after=THANKS):
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=f"""<body><div class=input-row><input value=Alex></div><button onclick="ask()">Submit</button><script>
      function ask() {{ document.body.innerHTML = {json.dumps(CODE)} }}
      function done() {{ window.typed = [...document.querySelectorAll('.pin-code-input input')].map((i) => i.value).join(''); {after} }}</script></body>"""))
    page.goto(JOB + "/apply/section/1")


def press(page, ctx):
    a, qa, shots = Oracle(), [], []
    ctx.qa = qa
    return runner._press_submit(page, a, a.submit_button(forms.snapshot(page, None)), ctx, qa, shots, shots.append)


@pytest.mark.parametrize("after", [THANKS, ONLY_SAID])
def test_a_code_asked_for_after_submit_is_given(page, job, tmp_path, monkeypatch, after):
    submit_page(page, after)
    ctx, asked = context(job, tmp_path, monkeypatch)
    out = press(page, ctx)
    assert out.status == "submitted" and page.evaluate("[window.typed, window.again]") == ["123456", None]
    assert len(asked) == 1 and not ctx.code_active


def test_without_the_code_the_application_waits_on_the_site(page, job, tmp_path, monkeypatch):
    submit_page(page)
    ctx, asked = context(job, tmp_path, monkeypatch, code=None)
    with pytest.raises(Blocked, match="点了提交.*申请没有交上"):
        press(page, ctx)
    assert page.evaluate("window.typed") is None and len(asked) == 1


APPLY = """<button onclick="history.pushState({}, '', '/hcmUI/CandidateExperience/en/sites/CX_1/job/7/apply/section/1');
  setTimeout(() => { document.body.innerHTML = window.next }, 300)">Apply Now</button>"""
CHAT = "<div class=chat><label>Ask me anything <input name=chat></label><button>Send</button></div>"


def opened(page, html):
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=f"<body><h1>Intern</h1>{APPLY}<script>window.next = {json.dumps(html)}</script></body>"))
    ctx = SimpleNamespace(profile=PROFILE, qa=[], row={"url": JOB, "company": "Acme"}, mailbox=None, code_active=False, posting="")
    a = Oracle()
    a.open(page, ctx.row, ctx, forms.snapshot)
    return a


def test_already_applied_beside_a_chat_window(page):
    # 某公司: the chat's box was taken for the form, "找不到「下一步」"
    with pytest.raises(Skip, match="已经申请过"):
        opened(page, "<h1>You already applied for this job.</h1><p>You may also view other jobs .</p>" + CHAT)


def test_a_held_application_is_opened_not_skipped(page):
    a = opened(page, HELD.format(day="12/25/2026", after="") + CHAT)
    assert a.waits_for_yes(page)[1] == "12/25/2026"


def test_a_form_that_speaks_of_applying_twice_is_a_form(page):
    a = opened(page, "<p>You already applied for this job. Changed your mind?</p><div class=input-row><input name=lastName></div>")
    assert a.waits_for_yes(page) is None and page.locator("[name=lastName]").count() == 1


# the pick of a ZIP code puts new boxes in the place of city, state and county
REDRAWN = """<div class="address-form-element"><input name="country" value="United States"><label>Address Line 1<input name="addressLine1"></label>
<label>Zip Code<input name="postalCode"></label><span id="rest"></span></div><div id="list" role="listbox"></div><script>
  const draw = (v) => { rest.innerHTML = ['City', 'State', 'County'].map((l, i) => `<label>${l}<input name="${['city', 'region2', 'region1'][i]}" value="${v[i] || ''}"></label>`).join(''); };
  draw([]);
  document.querySelector('[name=postalCode]').addEventListener('input', () => { list.innerHTML = '<div role="option">63101, Saint Louis, St Louis, MO</div>';
    list.firstChild.onclick = () => { document.querySelector('[name=postalCode]').value = '63101'; list.innerHTML = ''; draw(['Saint Louis', 'MO', 'St Louis']); }; });
</script>"""


def test_boxes_drawn_anew_by_the_zip_code_are_still_ours(page):
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=REDRAWN))
    page.goto(JOB)
    forms.snapshot(page, None)
    a = Oracle()
    assert a._fill_address(page, SimpleNamespace(profile=PROFILE, qa=[], row={"url": JOB}))
    rest = {f["label"]: a.filled(f) for f in forms.snapshot(page, None).fields if f["label"] in ("City", "State", "County", "Zip Code")}
    assert rest == {"City": True, "State": True, "County": True, "Zip Code": True}
