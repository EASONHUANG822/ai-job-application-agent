"""Eightfold, as small local pages with its own markup. No network."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import rules
from jobagent.apply import adapters, answers, forms
from jobagent.apply.adapters import Blocked, Failed, adapter_for
from jobagent.apply.ats_eightfold import Eightfold

FORM = "https://acme.eightfold.ai/careers/apply?pid=446721365698"


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.route("**/*", lambda r: r.fulfill(content_type="text/html", body="<body></body>"))
        yield pg
        b.close()


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(adapters.Adapter, "resume_read", lambda self, page, first=0: None)


def row(inner):
    return f'<div class="grid-module_col__Z6 grid-module_col-12__1n field-3Ez-x"><div>{inner}</div></div>'


def told(*paragraphs):
    return row('<div class="readMoreWrapper-394" style="height:20px;overflow:hidden"><div class="instruction-29us">' + "".join(f"<p>{p}</p>" for p in paragraphs) + '</div></div><button type="button">Read more</button>')


def box(name, label, kind="text"):
    return row(f'<label class="label-385LH required-3up" for="{name}" id="{name}_label"><span>{label}</span></label><input id="{name}" data-test-id="{name}" aria-required="true" {"" if kind == "text" else f"type={kind}"}>')


def tick(name, label, option):
    return row(f'<legend class="required-3up" id="{name}_legend"><span>{label}</span></legend><div aria-labelledby="{name}_legend" id="{name}"><div><input type="checkbox" aria-label="{option}" aria-required="true" id="{name}-0" '
               f'name="{name}" value="{option}"><label for="{name}-0"><span>{option}</span></label></div></div>')


def form(*rows, held=""):
    file = f'<span>{held}<button type="button" aria-label="Delete file {held}">x</button></span>' if held else '<button type="button" aria-label="Select file - Upload resume">Select file</button>'
    return f"""<div>Required fields are marked with <span>*</span></div><form><div><span id="accepted">Accepted file format: .pdf, .docx</span><div><input type="file" style="display:none" accept=".pdf">{file}</div></div>
      {''.join(rows)}<div><div><input type="checkbox" checked id="s1" aria-labelledby="s1-label"><span id="s1-label">Save my answers for future applications</span></div>
      <button type="button" data-test-id="cancelApplicationButton">Cancel</button><button type="submit" data-test-id="submitApplicationButton">Submit application</button></div></form>"""


def at(page, body, url=FORM):
    page.goto(url)
    page.set_content(body)
    a = Eightfold()
    a._company = "Acme"
    a.tidy(page)
    return a, forms.snapshot(page, a.root)


@pytest.mark.parametrize("url", ["https://acme.eightfold.ai/careers/job/446721365698", "https://www.careers.acme/careers/job/563602813890155?ats=eightfold"])
def test_the_address_picks_it(url):
    assert rules.detect_ats(url) == "eightfold" and type(adapter_for("eightfold", url)) is Eightfold


def test_a_statement_goes_with_the_box_under_it(page):
    """Symetra prints what is signed in rows of their own above "I accept"; the box alone says nothing."""
    a, snap = at(page, form(box("city", "City"), told("By checking the box you agree to do business electronically."), told("You may withdraw this at any time."), tick("esign", "I agree to the above", "Agree"),
                            told("I certify that the information is true.", "I hereby waive any and all claims against Acme."), box("sig", "I accept"), box("day", "Date")))
    fields = {f["label"].split(" —")[0]: f for f in snap.fields}
    assert fields["I agree to the above"]["terms"].splitlines() == ["By checking the box you agree to do business electronically.", "You may withdraw this at any time."]
    assert "waive any and all claims" in fields["I accept"]["note"]
    assert not fields["City"]["note"] and not fields["Date"]["note"]


def test_the_upload_box_is_the_resumes_and_the_sites_own_offer_is_no_question(page):
    a, snap = at(page, form(box("city", "City")))
    assert any(f["kind"] == "file" and "Upload resume" in f["label"] for f in snap.fields)
    asked = [f for f in snap.fields if a.relevant(f)]
    assert len(snap.fields) - len(asked) == 1 and not any("Save my answers" in f["label"] for f in asked)


def test_no_submission_without_the_file(page):
    ctx = SimpleNamespace(seen=[{"label": "City"}], qa=[])
    for held, wrong in (("", True), ("Resume_Alex_Rivera.pdf", False)):
        a, _ = at(page, form(box("city", "City"), held=held))
        assert bool(a.check_before_submit(page, ctx)) is wrong


PRIVACY = """<div role="dialog" id="win" style="position:fixed"><div>Acme Privacy Policy</div><p>{}</p><button data-test-id="cancel-upload-resume">Cancel</button>
  <button data-test-id="confirm-upload-resume" onclick="{}">Agree</button></div>"""


def test_the_file_goes_in_after_the_privacy_notice(page, monkeypatch, tmp_path):
    monkeypatch.setattr(answers.config, "DATA_DIR", tmp_path)
    close = "document.getElementById('win').remove(); window.agreed = true"
    a, _ = at(page, form(box("city", "City")) + PRIVACY.format("You consent to your personal information being processed as the policy says.", close))
    a.resume_read(page)
    assert page.evaluate("window.agreed") is True
    page.evaluate("window.agreed = false")
    a, _ = at(page, form(box("city", "City")) + PRIVACY.format("I agree that any dispute with Acme shall be decided by binding arbitration and I waive my right to a jury trial.", close))
    with pytest.raises(Blocked, match="约束条款"):
        a.resume_read(page)
    assert not page.evaluate("window.agreed")


def test_a_window_that_stays_open_is_no_upload(page, monkeypatch):
    a, _ = at(page, form(box("city", "City")) + PRIVACY.format("Your data is processed as the policy says.", ""))
    from jobagent.apply import ats_eightfold
    monkeypatch.setattr(ats_eightfold, "CLOSES_IN", 600)
    with pytest.raises(Failed, match="窗口没有关掉"):
        a.resume_read(page)


def test_sent_is_what_the_window_over_the_form_says(page):
    a, before = at(page, form(box("city", "City"), held="Resume.pdf"))
    assert not a.is_success(before)
    _, after = at(page, form(box("city", "City"), held="Resume.pdf") + '<div role="dialog"><h1>Congratulations! Your application is submitted</h1><button>Continue</button></div>')
    assert a.is_success(after)
    for said, sent in (("Thank You For Applying!", True), ("Application Submitted", True), ("Error submitting application", False)):
        _, snap = at(page, f'<div role="dialog"><h2>{said}</h2><button data-test-id="modal-submit">Continue</button></div>')
        assert a.is_success(snap) is sent


@pytest.mark.parametrize("filler", ["", "We are an equal opportunity employer. " * 260])
def test_what_the_form_says_about_sending_is_no_proof(page, filler):
    """A form sent back for a missing answer, whose own text says "once your application is submitted", passed for an application."""
    rows = box("city", "City"), told(f"{filler}Once your application is submitted, you will not be able to change it.")
    a, before = at(page, form(*rows, held="Resume.pdf"))
    assert a.check_before_submit(page, SimpleNamespace(seen=[{"label": "City"}], qa=[])) == [] and not a.is_success(before)
    red = '<p role="alert">City is required</p>'
    for body, sent in ((form(*rows, held="Resume.pdf") + red, False), (form(*rows, held="Resume.pdf") + '<div role="dialog"><h1>Congratulations! Your application is submitted</h1></div>', True)):
        page.set_content(body)
        a.tidy(page)
        assert a.is_success(forms.snapshot(page, None)) is sent


def test_the_address_after_sending_is_proof(page):
    """The site's own script goes to <form>/success, where the form is gone."""
    a, snap = at(page, "<p>Alex, we have what we need.</p><button>Browse Jobs</button>", "https://acme.eightfold.ai/careers/apply/success?domain=acme.com&pid=446721365698")
    assert a.is_success(snap)


def test_a_code_sent_by_mail_is_asked_for_in_a_window_of_its_own(page):
    digits = "".join(f'<input type="text" aria-label="Digit {i} of 6" maxlength="1">' for i in range(1, 7))
    a, snap = at(page, form(box("city", "City")) + f'<div role="dialog"><h1>Check your email</h1><p>We just sent an email to a***@example.com.</p><p>Enter 6-digit code to enable verification</p>{digits}<button>Verify</button></div>')
    assert a.email_code_needed(page, snap) and a.can_fill_email_code(page, snap)
    assert [f["label"] for f in snap.fields if f.get("codeField")] == [f"Digit {i} of 6" for i in range(1, 7)]
    asked = []
    ctx = SimpleNamespace(profile={"contact": {"email": "alex@example.com"}}, mailbox=SimpleNamespace(wait_for=lambda sender, pattern, since, timeout: asked.append(sender) or pattern.search("Your code is 004213.")[1]))
    assert a.email_code(ctx, datetime.now(timezone.utc)) == "004213" and asked == ["eightfold"]
    a, snap = at(page, form(box("city", "City")))
    assert not a.email_code_needed(page, snap)


def test_the_form_has_the_postings_number(page):
    a = Eightfold()
    for posting, want in (("https://acme.eightfold.ai/careers/job/446721365698", FORM),
                          ("https://www.careers.acme/careers/job/563602813890155-data-intern--ann-arbor?domain=acme.com", "https://www.careers.acme/careers/apply?pid=563602813890155&domain=acme.com")):
        page.goto(posting)
        assert a.form_url(page, {"company": "Acme"}) == want
    page.goto("https://acme.eightfold.ai/careers?query=intern")
    with pytest.raises(Blocked, match="没有打开"):
        a.form_url(page, {"company": "Acme"})


def test_closed_and_sign_in_first(page, monkeypatch):
    a, snap = at(page, "<h1>Jobs</h1><p>We didn't find any relevant jobs. Create a job alert.</p>", "https://acme.eightfold.ai/careers/job/43598282")
    assert a.is_closed(snap)
    for says, gone in (("This position has been filled.", True), ("This job is no longer available.", True), ("This posting will remain open until the position is filled.", False),
                       ("Applications are accepted until the role is filled.", False)):
        a, snap = at(page, f"<h1>Data Intern</h1><p>{says}</p><button>Apply now</button>", "https://acme.eightfold.ai/careers/job/43598282")
        assert a.is_closed(snap) is gone, says
    monkeypatch.setattr(page, "wait_for_timeout", lambda ms: None, raising=False)
    a, snap = at(page, '<h1>Sign in</h1><label for="m">Email</label><input id="m" type="email"><button>Continue</button><button>Sign in using Google</button><button>Create an account</button>')
    with pytest.raises(Blocked, match="登录或注册"):
        a.handle_auth(page, snap, SimpleNamespace(guest_tried=True))


GUARD = """<title>www.careers.acme</title><h1>We'll be right back... Sorry for the inconvenience!</h1><p>www.careers.acme Additional security check is required</p>
  <form><textarea name="h-captcha-response" style="display:none"></textarea><iframe title="widget" width="302" height="76"></iframe></form>"""


def test_a_check_in_place_of_the_form_is_for_the_person(page, monkeypatch):
    """It went down as "no form on the page" and would have been tried again."""
    from jobagent.apply import runner
    url, passed = "https://www.careers.acme/careers/job/446721365698", []
    bodies = {"/careers/job/": "<h1>Data Intern</h1><p>Every hire passes a security check.</p><button>Apply now</button>", "/careers/apply": form(box("city", "City"))}
    ctx = SimpleNamespace(qa=[], posting="", headed=False, person_checks=0, row={"url": f"{url}?ats=eightfold", "company": "Acme", "title": "Data Intern", "ats": "eightfold"})
    page = page.context.browser.new_page()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=next(b for k, b in bodies.items() if k in r.request.url) if passed or "/job/" in r.request.url else GUARD))
    a = Eightfold()
    a.open(page, ctx.row, ctx, forms.snapshot)
    snap = forms.snapshot(page, None)
    assert snap.captcha and not snap.captcha_box
    with pytest.raises(adapters.Walled, match="本人"):  # nobody is watching: stop, and leave the job to the person
        runner._person_passes_check(page, a, ctx, lambda tag: None)
    ctx.headed = True
    monkeypatch.setattr(runner, "_call_person", lambda page, what: (passed.append(1), page.goto(f"{url}?back")))
    runner._person_passes_check(page, a, ctx, lambda tag: None)
    assert [f["label"] for f in forms.snapshot(page, a.root).fields if f["kind"] == "text"] == ["City"] and "/careers/apply?pid=446721365698" in page.url
    page.close()


def answer(status, body):
    return SimpleNamespace(status=status, ok=200 <= status < 300, json=lambda: body)


@pytest.mark.parametrize("status, body, says", [
    (200, {"data": {"success": True}}, ""), (200, {"success": True}, ""), (200, {"data": {}}, ""),  # neither yes nor no
    (200, {"error": {"message": "You have already applied"}}, "already applied"), (400, {"message": "City is required"}, "City is required"),
    (400, {}, "HTTP 400"), (502, {"message": "Bad gateway"}, ""),  # it may have been kept all the same
    (400, {"error": {"code": 400, "errorMessagesWithFieldIds": [{"message": "Please try again later"}]}}, "try again later"),  # Lockheed Martin
    (403, {"error": {"message": "Recaptcha verification failed"}}, "请手动投")])
def test_the_servers_own_answer_says_that_it_was_not_taken(status, body, says):
    """A minute after the click its page looked as before, without a word, and nobody knew whether it was sent."""
    a = Eightfold()
    assert a.turned_away() == ""
    a._answers = [answer(200, {"error": {"message": "an earlier one"}}), answer(status, body)]
    assert says in a.turned_away() and bool(says) == bool(a.turned_away())


def test_the_answer_is_picked_up_from_the_page(page):
    ctx = SimpleNamespace(qa=[], posting="", headed=False, row={"url": "https://acme.eightfold.ai/careers/job/446721365698", "company": "Acme", "title": "Data Intern", "ats": "eightfold"})
    page = page.context.browser.new_page()

    def serve(r):
        if "/submit" in r.request.url:
            return r.fulfill(status=400, content_type="application/json", body='{"error": {"message": "City is required"}}')
        r.fulfill(content_type="text/html", body="<h1>Data Intern</h1><button>Apply now</button>" if "/job/" in r.request.url else form(box("city", "City")))
    page.route("**/*", serve)
    a = Eightfold()
    a.open(page, ctx.row, ctx, forms.snapshot)
    assert not a.turned_away()
    page.evaluate("fetch('/api/application/v2/submit?domain=acme.com', {method: 'POST', body: 'x'}).then((r) => r.text())")
    assert a.turned_away() == "City is required"
    page.close()


def test_no_verdict_while_the_site_sends_the_form_again_after_the_code():
    """Its first answer only asks for the emailed code. Once that is right the site sends the form again by itself: until then "not taken" would be wrong."""
    a = Eightfold()
    a._answers = [answer(400, {"error": {"emailVerificationRequired": True, "message": "Email verification required"}})]
    assert a.turned_away() == ""
    a._answers, a._asked = [answer(400, {"message": "City is required"})], 2
    assert a.turned_away() == ""  # the second one is still on its way
    a._answers.append(answer(400, {"message": "City is required"}))
    assert a.turned_away() == "City is required"
