"""Boxes that take nothing but an amount of pay: the pay the posting itself states.
The middle of its range; before that the lowest."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import adapters, answers, forms
from jobagent.apply.answers import UNKNOWN


@pytest.mark.parametrize("posting, pay", [
    ("$23.00 per hour, with potential additional compensation based on academic level.", ("23", "hour")),
    ("Pay: $23 - $25/hour. We also pay $18.50 an hour for travel.", ("22", "hour")),
    ("The hourly rate for this internship is $21.50 to $30.", ("26", "hour")),
    ("Salary range: $90,000 – $110,000 annually", ("100000", "year")),
    ("The annual base salary is $95k - $120k.", ("107500", "year")),
    ("Between $90 - $121k per year", ("105500", "year")),
    ("the salary range for this role is USD $75,000 to USD $102,000 annually.", ("88500", "year")),  # The upper end was typed
    ("Pay: $27.65 USD - $33.65 USD per hour", ("31", "hour")),
    ("Salary range: US $90,000 - US $110,000 a year", ("100000", "year")),
    ("Pay Range: $20.00 USD - $30.00 USD", ("25", "hour")),
    ("Interns earn $30 per hour ($62,400 per year).", ("30", "hour")),
    ("$27.50 per hour", ("27.50", "hour")),
    ("$30 per hour with a $250 monthly housing stipend", ("30", "hour")),
    ("$25 - $35 an hour; overtime over 40 hours at $52.50", ("30", "hour")),
    ("A $5,000 stipend, $2,500 a year in tuition help, a $401(k) match and $3 billion in sales.", None),
    ("Competitive compensation.", None), ("", None)])
def test_the_middle_of_the_pay_a_posting_states(posting, pay):
    """The middle of the range, rounded up."""
    assert answers.posted_pay(posting) == ({"amount": pay[0], "per": pay[1]} if pay else {})


def test_what_the_planner_and_the_checks_are_told_about_pay():
    p = config.profile()
    own = {**p, "defaults": {**p["defaults"], "salary_expectation": "Negotiable", "salary_if_number": {"hour": 25, "year": 52000}, "small_questions": "the answer that\nhelps most"}}
    assert "Negotiable. Where only a number or a range is accepted: 25 per hour or 52000 per year" in answers.facts_text(own)
    assert "- Small practical questions that no fact here answers: the answer that helps most" in answers.facts_text(own) and "Small practical" not in answers.facts_text(p)
    here = {**own, "posted_pay": {"amount": "24", "per": "hour"}}  # told with the job: the facts are the same text for every one of them
    assert answers.facts_text(here) == answers.facts_text(own) and "$24 per hour, the middle of what this posting states" in answers.pay_here(here)
    assert "it replaces the one in the facts" in answers.pay_here(here) and answers.pay_here(own) == ""
    assert answers.expected_pay(own) == {"amount": "25", "per": "hour"} and answers.expected_pay(p) == {}


class Asked:
    """Keeps what it was asked; finds nothing wrong."""
    def __init__(self):
        self.said = []

    def json_chat(self, system, user, max_tokens):
        self.said.append((system, user))
        return {"ok": True, "problems": [], "answers": {"p": {"value": "$20 - $25", "basis": "fact"}}}


def test_a_kept_pick_of_a_pay_range_is_for_that_pay():
    p = config.profile()
    def kept(amount, label, options, note=""):
        here = {**p, "posted_pay": {"amount": amount, "per": "hour"}}
        return answers._shared_version({"id": "a", "kind": "radio", "label": label, "options": options, "note": note}, here, str(config.ROOT / p["resumes"]["SDE"]["pdf"]), "SDE")
    money = ["$18 - $22", "$22 - $30", "More than $30"]
    for label, options in (("What are your pay expectations?", ["Low", "High"]), ("Which range are you comfortable with?", money), ("Expected earnings", ["18-22", "22-30"]), ("Desired rate", ["18-22", "22-30"])):
        assert kept("20", label, options) != kept("31", label, options), label
    assert kept("20", "Which range suits you?", ["18-22", "22-30"], "Hourly") != kept("31", "Which range suits you?", ["18-22", "22-30"], "Hourly")
    assert kept("20", "How would you rate your Python skills?", ["1", "5"]) == kept("31", "How would you rate your Python skills?", ["1", "5"])  # nothing to ask again


def test_the_instructions_are_the_same_text_for_every_job(tmp_path, monkeypatch):
    """Claude keeps them for an hour by their exact text. A job's own pay (and, in the check, one of five resumes) in
    them had 61,000 characters read in full again, at 40 times the price, for three jobs in ten."""
    from jobagent.apply import audit
    monkeypatch.setattr(audit, "_resume_summary", lambda row: f"- Experience: {row['resume']} work")
    llm, p = Asked(), config.profile()
    jobs = [({"company": "Acme", "title": "Data Intern", "resume": "SDE"}, {**p, "posted_pay": {"amount": "24", "per": "hour"}}),
            ({"company": "Globex", "title": "IT Intern", "resume": "DS"}, {**p, "posted_pay": {"amount": "31", "per": "hour"}}),
            ({"company": "Initech", "title": "BI Intern", "resume": "SDE"}, p)]
    field = {"id": "f", "kind": "text", "label": "City", "value": "Springfield", "options": [], "required": True}
    for row, profile in jobs:
        audit.judge(llm, profile, row, [field], "", [])
    assert len({system for system, _ in llm.said}) == 1 and "Acme" not in llm.said[0][0]
    first, second, third = (user for _, user in llm.said)
    assert "$24 per hour" in first and "SDE work" in first and "$31 per hour" in second and "DS work" in second and "per hour" not in third

    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json"), monkeypatch.setattr(answers, "_shared", None)
    llm, ask = Asked(), {"id": "p", "kind": "select", "label": "Which hourly range would suit you?", "options": ["$20 - $25", "$26 - $35"], "value": "", "nth": 0, "required": True}
    for row, profile in jobs[:2]:
        answers.plan([dict(ask)], llm, profile, {**row, "resume": "SDE"}, config.ROOT / p["resumes"]["SDE"]["pdf"], {})
    (s1, u1), (s2, u2) = llm.said  # the second job has the same ranges to pick from and other pay: asked again
    assert s1 == s2 and "Job: Acme — Data Intern\nSalary" in u1 and "$24 per hour" in u1 and "$31 per hour" in u2


PAGE = """<div class="form-group form-required"><label>Desired Salary Type<span><em> (required)</em></span></label>
<select id="type"><option>--</option><option>Hourly</option><option>Annual</option></select></div>
<div class="col"><div class="form-group %s"><label>Salary Range<span><em> %s</em></span></label>
<input data-automation-id="infoMinimumDesiredSalary" id="info.minimumDesiredSalary" type="text"></div></div>
<div class="col"><label>&nbsp;to&nbsp;</label></div>
<div class="col"><div class="form-group %s"><input data-automation-id="infoMaximumDesiredSalary" id="info.maximumDesiredSalary" type="text"></div></div>"""


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def boxes(page, required=True):
    page.set_content(PAGE % (("form-required", "(required)", "form-required") if required else ("", "", "")))
    return {f["label"]: f for f in forms.snapshot(page, "body").fields}


def test_both_required_boxes_get_the_posted_amount(page):
    got = boxes(page)
    assert got["Salary Range"]["required"] and got["to"]["required"]
    profile = {**config.profile(), "posted_pay": {"amount": "90000", "per": "year"}}
    value = lambda label, p=profile: answers._deterministic(got[label], p, None).value  # noqa: E731
    assert value("Salary Range") == value("to") == "90000" and value("Desired Salary Type") == "Annual"
    assert value("Salary Range", config.profile()) == value("to", config.profile()) == UNKNOWN   # never "Negotiable", never a guess
    p = config.profile()
    own = {**p, "defaults": {**p["defaults"], "salary_if_number": {"hour": 25, "year": 52000}}}  # the applicant's own figure
    assert value("Salary Range", own) == value("to", own) == "25" and value("Desired Salary Type", own) == "Hourly"


def test_optional_ones_stay_empty(page):
    got, profile = boxes(page, required=False), {**config.profile(), "posted_pay": {"amount": "23", "per": "hour"}}
    assert answers._deterministic(got["Salary Range"], profile, None).value == answers._deterministic(got["to"], profile, None).value == ""


def test_the_pay_is_kept_with_the_posting(page):
    page.set_content("<p>Product intern. $23.00 per hour.</p>")
    ctx = SimpleNamespace(posting="", profile={"name": "x"})
    adapters.keep_posting(page, ctx)
    assert "$23.00" in ctx.posting and ctx.profile == {"name": "x", "posted_pay": {"amount": "23", "per": "hour"}}


def test_annual_alone_after_the_figure_and_other_money():
    """An employer: "$41,600.00-$52,600.00 Annual"; the box got the applicant's own 25."""
    assert answers.posted_pay("*Pay Range*\n$41,600.00-$52,600.00 Annual\nThis is the base salary") == {"amount": "47100", "per": "year"}
    assert not answers.posted_pay("You manage a $50,000 annual budget.") and not answers.posted_pay("A $30,000 annual scholarship.")


def test_two_figures_in_a_box_for_one_period_become_one():
    """An employer's box keeps digits only: "$33 per hour (about $68,640 annualized)" showed 3368640."""
    profile = {**config.profile(), "posted_pay": {"amount": "33", "per": "hour"}}
    profile["defaults"] = {**profile.get("defaults", {}), "salary_expectation": "Negotiable"}
    f = {"kind": "text", "label": "What is your desired annual salary in the local currency of the job's location?"}
    assert answers._one_figure(f, "$33 per hour (about $68,640 annualized)", profile) == "68640"
    assert answers._one_figure({**f, "label": "Desired hourly rate"}, "$33 per hour ($68,640 a year)", profile) == "33"
    assert answers._one_figure(f, "68640", profile) == "" and answers._one_figure({**f, "label": "Desired annual salary range"}, "60000 - 70000", profile) == ""
    assert answers._one_figure({**f, "label": "Desired compensation"}, "$33 per hour ($68,640 a year)", profile) == ""
    gaf = {"kind": "text", "label": "What are your salary expectations (yearly gross)"}
    assert answers._one_figure(gaf, "$33 per hour", profile) == answers._one_figure(gaf, "33", profile) == "68640"
    assert answers._one_figure(gaf, "68,640", profile) == answers._one_figure(gaf, "Negotiable", profile) == ""
    assert answers._one_figure({**gaf, "label": "Expected hourly pay"}, "68640", profile) == "33"
    either = {**gaf, "label": "What is your annual or hourly base salary expectation for this position?"}  # An employer: digits only, 22.50 became 2250
    assert answers._one_figure(either, "$22.50 per hour", profile) == "$23 per hour" and answers._one_figure(either, "$33 per hour", profile) == ""
    assert answers._one_figure({**gaf, "label": "What was your hourly rate at your last job?"}, "$20 per hour ($41,600 a year)", profile) == ""
    for other in ("Most recent annual salary", "Annual bonus or other compensation you would forfeit", "Starting pay (hourly)", "Desired annual salary and earliest start date"):
        assert answers._one_figure({**gaf, "label": other}, "$20 per hour, 2025", profile) == ""


def test_a_pay_range_without_its_period():
    """An employer: the box got the applicant's own 25, below the posting's range."""
    assert answers.posted_pay("Grade: Technical 401\nPay Range: $29.32 - $43.99\n*Job Description*") == {"amount": "37", "per": "hour"}
    assert answers.posted_pay("The salary range for this role is $90,000 to $110,000.") == {"amount": "100000", "per": "year"}
    assert not answers.posted_pay("Pay range: $900 - $1,200 per week.") and not answers.posted_pay("Pay range: $200 - $250 a day") and not answers.posted_pay("Pay grade range 5 to 7")


def test_a_range_for_another_period_or_another_payment_is_no_pay():
    for said in ("$100.00 - $120.00 per day", "$200.00 - $250.00/day", "$150.00 - $200.00 a week", "$20 - $250 per day", "$25,000.00 - $30,000.00 per month",
                 "$250 - $300 USD per day", "$250 - $280 (daily)", "$40 - $60 per shift", "$40 - $60 per credit hour"):
        assert not answers.posted_pay(f"Pay Range: {said}"), said
    for said in ("Daily pay range: $80 - $95", "Weekly pay range: $80 - $99", "Compensation range for the sign-on bonus: $20,000 - $30,000",
                 "Compensation range: housing stipend $20 - $30"):
        assert not answers.posted_pay(said), said
    assert answers.posted_pay("Paid monthly.\nPay Range: $29.32 - $43.99\nBonus: none") == {"amount": "37", "per": "hour"}


def test_a_phone_number_turned_down_for_its_format_is_typed_as_digits(page):
    from jobagent.apply import forms, runner
    html = """<label for=p>Phone number *</label><input id=p type=text value="(314) 555-0100">
      <label for=x>Phone extension</label><input id=x type=text value="12"><div role=alert>%s</div><button>Next</button>"""
    page.set_content(html % "Please enter all required fields")
    assert not runner._plain_phone(page, forms.snapshot(page)) and page.input_value("#p") == "(314) 555-0100"
    page.set_content(html % "Invalid phone number format.")
    snap = forms.snapshot(page)
    assert snap.errors and runner._plain_phone(page, snap)
    assert page.input_value("#p") == "3145550100" and page.input_value("#x") == "12"


def test_a_box_the_page_calls_empty_is_typed_in_again(page):
    """An employer: the address stood in its box, "is required and must have a value" stopped Next, twice."""
    from jobagent.apply import forms, runner
    html = """<div role=alert>%s</div><label for=a>Address Line 1 *</label><input id=a value="1 Main St" aria-invalid=true oninput="heard = this.value; this.setAttribute('aria-invalid', !this.value.trim())">
      <label for=b>City *</label><input id=b value="Springfield" oninput="heard = 'b'"><label for=c>Middle name</label><input id=c aria-invalid=true><button>Next</button><script>var heard = ''</script>"""
    page.set_content(html % "Address Line 1 must not contain a street number")
    assert not runner._type_again(page, forms.snapshot(page)) and page.evaluate("heard") == ""
    page.set_content(html % "Error: The field Address Line 1 is required and must have a value.")
    assert runner._type_again(page, forms.snapshot(page))
    assert page.evaluate("[heard, a.value, b.value, c.value, a.getAttribute('aria-invalid')]") == ["1 Main St", "1 Main St", "Springfield", "", "false"]
    policy = "Bank policy: " + "every applicant is screened. " * 20  # one of the "questions" is a whole policy: the list of errors is too long to be read as one
    page.set_content(html.replace(" aria-invalid=true oninput", " oninput", 1) % "".join(f"<p>The field {x} is required and must have a value.</p>" for x in ("Address Line 1", policy)))
    snap = forms.snapshot(page)
    assert not snap.errors and runner._type_again(page, snap) and page.evaluate("[heard, a.value, b.value]") == ["1 Main St", "1 Main St", "Springfield"]
    page.set_content(html % "Address Line 1 is required")  # typing brings up a list of addresses, and Tab takes its first
    page.evaluate("a.addEventListener('keydown', (e) => { if (e.key === 'Tab' && heard) a.value = '1 Main St, Another Town'; })")
    assert runner._type_again(page, forms.snapshot(page)) and page.input_value("#a") == "1 Main St"


WORKDAY_UPLOAD = """<label>Upload a file (5MB max)*</label><div data-automation-id="attachments-FileUpload"><div data-automation-id="file-upload-drop-zone">
<button type=button>Select files</button><input type=file data-automation-id="file-upload-input-ref" onchange="sent++; const n = this.files[0].name; const i = document.createElement('div');
i.dataset.automationId = 'file-upload-item'; i.textContent = n; uploads.append(i); setTimeout(() => { if (sent <= LOST) i.remove(); else { const d = document.createElement('b');
d.dataset.automationId = 'file-upload-successful'; d.textContent = 'Successfully Uploaded!'; i.append(d) } }, 700)"></div><div id=uploads></div></div><script>var sent = 0, LOST = %d</script>"""


@pytest.mark.parametrize("lost, times", [(0, 1), (1, 2)])
def test_next_waits_until_workday_has_the_file(page, tmp_path, lost, times):
    from jobagent.apply import forms
    (tmp_path / "Resume.pdf").write_bytes(b"x")
    page.set_content(WORKDAY_UPLOAD % lost)
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "file")
    assert forms.fill_field(page, f, "resume", lambda v: tmp_path / "Resume.pdf") is None
    assert page.locator('[data-automation-id="file-upload-successful"]').count() == 1 and page.evaluate("sent") == times


@pytest.mark.parametrize("script, sent", [
    ("setTimeout(() => { const i = uploads.firstChild; i.remove(); setTimeout(() => uploads.append(i), 900) }, 400)", 1),  # drawn anew
    ("setTimeout(() => { uploads.firstChild.firstChild.textContent = 'Resume_Fi….pdf' }, 0)", 1),  # shown under a shorter name
])
def test_a_file_is_not_sent_twice(page, tmp_path, script, sent):
    from jobagent.apply import forms
    (tmp_path / "Resume.pdf").write_bytes(b"x")
    page.set_content(WORKDAY_UPLOAD.replace("}, 700)", "}, 700); " + script) % 0)
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "file")
    assert forms.fill_field(page, f, "resume", lambda v: tmp_path / "Resume.pdf") is None
    assert page.evaluate("sent") == sent and page.locator('[data-automation-id="file-upload-item"]').count() == 1


def test_another_file_in_the_box_does_not_stand_for_the_new_one(page, tmp_path):
    """The cover letter was in and the resume took 6 s to be listed: 4.9 s was enough for "uploaded"."""
    from jobagent.apply import forms
    (tmp_path / "Resume.pdf").write_bytes(b"x")
    page.set_content(WORKDAY_UPLOAD.replace("uploads.append(i);", "setTimeout(() => uploads.append(i), 6000);") % 0)
    page.evaluate("""() => { uploads.innerHTML = '<div data-automation-id="file-upload-item">Cover_Letter.pdf<b data-automation-id="file-upload-successful">Successfully Uploaded!</b></div>' }""")
    f = next(f for f in forms.snapshot(page).fields if f["kind"] == "file")
    assert forms.fill_field(page, f, "resume", lambda v: tmp_path / "Resume.pdf") is None
    assert "Resume.pdf" in page.inner_text("#uploads") and page.evaluate("sent") == 1


def test_an_empty_job_page_is_opened_once_more(monkeypatch):
    """The top bar and nothing else, 20 s long."""
    from types import SimpleNamespace as NS
    from jobagent.apply import adapters
    opened, none = [], NS(count=lambda: 0)
    none.first, none.filter = none, lambda **k: none
    monkeypatch.setattr(adapters, "dismiss_cookies", lambda *a: None)
    monkeypatch.setattr(adapters, "keep_posting", lambda *a: None)
    text = ["Search for Jobs"]
    body = NS(first=none, filter=lambda **k: none, inner_text=lambda timeout: text[0])
    page = NS(url="u", locator=lambda s: body, wait_for_timeout=lambda ms: None, goto=lambda u, **k: opened.append(u))
    snap = NS(text="", errors=[], buttons=[], captcha=False, fields=[], url="u")
    for text[0], times in (("Search for Jobs", 1), ("A whole job description. " * 40, 1)):
        with pytest.raises(adapters.Failed, match="找不到 Apply"):
            adapters.Workday()._go_in(page, NS(), snap, lambda *a: snap, "https://acme.wd1.myworkdayjobs.com/x")
        assert opened == ["https://acme.wd1.myworkdayjobs.com/x"] * times


def test_maintenance_rests_workday_and_not_the_page_it_was_sent_to(monkeypatch):
    from types import SimpleNamespace as NS
    from jobagent.apply import adapters
    rested, none = [], NS(count=lambda: 0)
    none.first = none.filter = none
    none.filter = lambda **k: none
    monkeypatch.setattr(adapters.site_pace, "rest", lambda url, *a: rested.append(url))
    monkeypatch.setattr(adapters, "dismiss_cookies", lambda *a: None)
    monkeypatch.setattr(adapters, "keep_posting", lambda *a: None)
    body = NS(first=none, filter=lambda **k: none, inner_text=lambda timeout: "Workday is currently unavailable.")
    page = NS(url="https://community.workday.com/maintenance-page", locator=lambda s: body, wait_for_timeout=lambda ms: None, goto=lambda *a, **k: None)
    snap = NS(text="", errors=[], buttons=[], captcha=False, fields=[], url=page.url)
    with pytest.raises(adapters.Failed, match="维护"):
        adapters.Workday()._go_in(page, NS(), snap, lambda *a: snap, "https://acme.wd1.myworkdayjobs.com/x")
    assert rested == ["https://acme.wd1.myworkdayjobs.com/x"]


def test_workdays_maintenance_page_says_when_it_is_back():
    from datetime import datetime, timedelta, timezone
    from jobagent.apply.adapters import workday_down
    said = ("Workday is currently unavailable. Workday is performing planned maintenance during the following period:\n"
            "December 26, 2026 at 1:00 AM CST - December 26, 2026 at 4:00 AM CST\nWe apologize for the inconvenience.")
    now = datetime(2026, 12, 26, 1, 10, tzinfo=timezone(timedelta(hours=-6)))
    assert workday_down(said, now) == 170 * 60 + 180
    assert workday_down(said.replace("CST", "XYZ"), now) == 1800, "a time zone it doesn't know"
    assert workday_down("Workday is currently unavailable. Please check back later.", now) == 1800
    assert workday_down("Finance Intern. Apply. We use Workday to manage planned maintenance interns.", now) is None


def test_a_check_that_comes_after_the_page_ends_the_visit(monkeypatch):
    """A job page with only the top bar turned into the check after 8 s and was opened again at 20 s."""
    from types import SimpleNamespace as NS
    from jobagent.apply import adapters
    opened, looks, none = [], [], NS(count=lambda: 0)
    none.first, none.filter = none, lambda **k: none
    monkeypatch.setattr(adapters, "dismiss_cookies", lambda *a: None)
    body = NS(first=none, filter=lambda **k: none, inner_text=lambda timeout: "Search for Jobs")
    page = NS(url="u", locator=lambda s: body, wait_for_timeout=lambda ms: None, goto=lambda u, **k: opened.append(u))
    def look(*a):
        looks.append(1)
        return NS(text="", errors=[], buttons=[], captcha=len(looks) > 4, captcha_box="", fields=[], url="u")
    with pytest.raises(adapters.Walled):
        adapters.Workday()._go_in(page, NS(headed=False), look(), look, "https://acme.wd1.myworkdayjobs.com/x")
    assert not opened and len(looks) == 5


def test_employment_details_over_plain_questions_is_not_the_work_history(page):
    from types import SimpleNamespace as NS
    from jobagent.apply import adapters
    page.set_content("<h3>Employment Details</h3><label>Earliest start date <input></label>")
    assert page.evaluate(adapters._ENTRIES_JS, None) == {}
    monkey = adapters.Workday()
    monkey._targets = lambda ctx: {"work": 3}
    assert not monkey.check_before_submit(page, NS(resume_pdf=None))
    page.set_content("<h3>Employment Detail</h3><h4>Employment Detail 1</h4><button>Delete</button><button>Add Another</button>")
    assert page.evaluate(adapters._ENTRIES_JS, None) == {"work": 1}
    assert monkey.check_before_submit(page, NS(resume_pdf=None)) == ["Review 页上Work Experience只有 1 段（简历上有 3 段）"]
    page.set_content("<h3>Employment Detail</h3><button>Add</button>")
    assert page.evaluate(adapters._ENTRIES_JS, None) == {"work": 0}


def test_a_check_that_flashes_by_after_the_person_passed_it_is_waited_out(monkeypatch):
    """"Just a moment..." once more for 3 s, and the person's click was wasted."""
    from types import SimpleNamespace as NS
    from jobagent.apply import adapters
    looks, clicked = [], []
    here = NS(count=lambda: int(len(looks) > 5), click=lambda **k: clicked.append(1), is_visible=lambda: False)
    here.first, here.filter = here, lambda **k: here
    monkeypatch.setattr(adapters, "dismiss_cookies", lambda *a: None)
    monkeypatch.setattr(adapters, "keep_posting", lambda *a: None)
    monkeypatch.setattr(adapters, "until_visible", lambda *a: None)
    page = NS(url="u", locator=lambda s: here, wait_for_timeout=lambda ms: None, goto=lambda u, **k: None)
    page.locator = lambda s: here if "adventure" in s or "a:visible" in s else NS(first=NS(count=lambda: 0))
    def look(*a):
        looks.append(1)
        return NS(text="", errors=[], buttons=[], captcha=2 < len(looks) < 5, captcha_box="", fields=[], url="u")
    adapters.Workday()._go_in(page, NS(headed=True, person_checks=1), look(), look, "https://acme.wd1.myworkdayjobs.com/x")
    assert clicked


def test_a_work_history_seen_while_filling_must_be_on_the_review_page(page):
    from types import SimpleNamespace as NS
    from jobagent.apply import adapters
    wd, ctx = adapters.Workday(), NS(resume_pdf=None, sections={"work"})
    wd._targets = lambda ctx: {"work": 3}
    page.set_content("<h3>Employment Detail</h3><p>nothing</p>")
    assert wd.check_before_submit(page, ctx) == ["Review 页上Work Experience只有 0 段（简历上有 3 段）"]
    assert not wd.check_before_submit(page, NS(resume_pdf=None))  # the next job, filled by the same adapter, never had that section


def test_the_planner_hears_where_the_job_is(monkeypatch, tmp_path):
    """"Location Preference 1" got the applicant's own state for a job in Seattle."""
    from jobagent.apply import runner
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json"), monkeypatch.setattr(answers, "_shared", None)
    row = {"id": "1", "company": "Acme", "title": "Marketing Intern", "resume": "SDE", "locations": '["Austin, TX", "Remote"]'}
    assert runner._place(row, SimpleNamespace(places={"1": "Seattle, WA"})) == "Seattle, WA"
    assert runner._place(row, SimpleNamespace(places={"1": "<details><summary>**2 locations**</summary>Houston, TX<br>Austin, TX</details>"})) == "Houston, TX; Austin, TX"
    assert runner._place(row, SimpleNamespace(places={"1": ""})) == "Austin, TX; Remote" and runner._place({"id": "1"}, SimpleNamespace()) == ""
    told, profile = [], {**config.profile(), "job_place": "Seattle, WA"}

    class Model:
        def json_chat(self, system, user, **kw):
            told.append((system, user))
            return {"answers": {"a": {"value": "Washington", "basis": "fact"}}}
    field = {"id": "a", "kind": "select", "label": "Location Preference 1", "options": ["Washington", "Missouri"], "value": "", "required": True, "nth": 0}
    answers.plan([field], Model(), profile, row, "/x/r.pdf")
    assert "Where this job is: Seattle, WA" in told[0][1] and "Seattle" not in told[0][0]


@pytest.mark.parametrize("label, own", [
    ("Location Preference 1", True), ("Do you live within 50 miles of our office?", True), ("What state do you live in?", True), ("Are you able to commute to this job?", True),
    ("Are you legally authorized to work in the United States?", False), ("Are you at least 18 years old?", False), ("Will you now or in the future require sponsorship?", False)])
def test_answers_about_a_place_are_not_shared_between_places(label, own, monkeypatch):
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    p, f = config.profile(), {"id": "a", "kind": "select", "label": label, "options": ["Yes", "No"], "nth": 0}
    seattle, austin = (answers._shared_version(f, {**p, "job_place": x}, "/x/r.pdf", "SDE") for x in ("Seattle, WA", "Austin, TX"))
    assert (seattle != austin) == own


@pytest.mark.parametrize("posting, pay", [
    ("Pay range: $20 - 40 hours", ("20", "hour")),
    ("Pay Range: $20 - 40 hours per week", ("20", "hour")),
    ("Pay range: $20.50 – 40 hrs/week", ("20.50", "hour")),
    ("Hourly pay: $20 - 40+ hours a week", ("20", "hour")),
    ("Hourly rate: $20 - 30-40 hours per week", ("20", "hour")),
    ("Pay range: $20 - 40-hour work week", ("20", "hour")),
    ("Salary: $60,000 - 40 hours per week", ("60000", "year")),
    ("Pay: $20 per hour - 40 hours per week", ("20", "hour")),
    # a second dollar sign, or "an hour" right behind the figure: that is money
    ("Pay Ranges: $20 - $27hr", ("24", "hour")), ("Pay Range: $25- $27 hr", ("26", "hour")), ("Pay range: $20 - $40 hours", ("30", "hour")),
    ("Pay range: $20 - 27 hr", ("24", "hour")), ("Pay: $20 - 27/hr, 40 hours per week", ("24", "hour")), ("$20 to 27 an hour", ("24", "hour")),
    ("Weekly pay range: $800 - 40 hours", None)])
def test_the_hours_of_a_week_are_no_dollars(posting, pay):
    """"Pay range: $20 - 40 hours" came out as $30 an hour."""
    assert answers.posted_pay(posting) == (dict(zip(("amount", "per"), pay)) if pay else {})
