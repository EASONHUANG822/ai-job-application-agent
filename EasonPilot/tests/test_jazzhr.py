"""JazzHR (applytojob.com): the same posting in two drawings, what counts as sent, and a form the site gives back. Fictional employer, no network."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import form_questions, rules
from jobagent.apply import adapters, answers, forms, runner
from jobagent.apply.ats_jazzhr import JazzHR

BASE = "https://acme.applytojob.com/apply/"


def test_the_new_drawing_is_opened_and_the_job_keeps_its_id():
    assert rules.jazzhr_page(BASE + "jobs/details/AbC123xYz9") == BASE + "AbC123xYz9"
    assert rules.jazzhr_page(BASE + "jobs/details/AbC123xYz9?source=x") == BASE + "AbC123xYz9?source=x"
    for same in (BASE + "AbC123xYz9/Data-Intern", BASE + "jobs/details/", "https://acme.example.com/apply/jobs/details/AbC123xYz9"):
        assert rules.jazzhr_page(same) == same
    adapter = adapters.adapter_for("jazzhr", BASE + "jobs/details/AbC123xYz9")
    assert isinstance(adapter, JazzHR) and adapter.start_url({"url": BASE + "jobs/details/AbC123xYz9"}) == BASE + "AbC123xYz9"
    assert isinstance(adapters.adapter_for("other", BASE + "AbC123xYz9"), JazzHR)  # runner.apply_job asks once more by the page's own address
    assert rules.job_id(BASE + "jobs/details/AbC123xYz9") != rules.job_id(BASE + "AbC123xYz9")  # ids on file don't move


def test_the_questions_are_read_from_the_new_drawing(monkeypatch):
    asked = []
    page = '<label id="resumator-gpa-label" for="gpa">GPA<i>*</i></label><input id="gpa" name="gpa">'
    monkeypatch.setattr(form_questions, "_get", lambda url: asked.append(url) or SimpleNamespace(text=page))
    assert [f["label"] for f in form_questions.jazzhr(BASE + "jobs/details/AbC123xYz9", "Acme")]
    assert asked == [BASE + "AbC123xYz9"]


FORM = [{"id": str(i), "label": label, "kind": "text", "value": "x"} for i, label in enumerate(("First Name", "Last Name", "Email Address", "Phone"))]


def snap(text="", url=BASE + "AbC123xYz9", fields=(), buttons=()):
    return forms.Snapshot(fields=list(fields), buttons=list(buttons), errors=[], captcha=False, captcha_box="", url=url, title="", text=text, form_step=False, frames=[])


def test_what_counts_as_sent():
    a, thanks = JazzHR(), "Your application has been received. Thank you for your interest in this position."
    assert a.is_success(snap(thanks, BASE + "confirm/AbC123xYz9"))
    assert a.is_success(snap("Merci", BASE + "confirm/AbC123xYz9"))  # an employer's own words
    assert a.is_success(snap(thanks))
    assert not a.is_success(snap(thanks, BASE + "confirm/AbC123xYz9?c=s1"))
    # "Submitting...please wait..." took the button away; the posting above thanks everybody
    assert not a.is_success(snap("Thank you for your interest in Acme! ... Submitting...please wait...", fields=FORM))


def test_a_posting_that_is_gone_and_a_form_still_folded_away():
    a, submit = JazzHR(), [{"id": "b", "text": "Submit Application", "tag": "input", "overlay": False, "href": ""}]
    assert a.is_closed(snap("Search » Advanced...", BASE + "jobs")) and a.is_closed(snap("", BASE)) and not a.is_closed(snap("Intern"))
    assert not a.is_closed(snap("Intern", BASE + "jobs/details/AbC123xYz9"))
    held = "We're hiring! ... Hiring for this position has been put on hold at this time. Click here to view more opportunities at Acme."
    assert a.is_closed(snap(held)) and not a.is_closed(snap(held, fields=FORM))
    assert a.has_form(snap(fields=FORM, buttons=submit)) and not a.has_form(snap(fields=FORM))


def test_the_file_is_there_to_be_seen_before_his_turn(browser_):
    page = browser_.new_page()
    page.set_content("""<a href="#" id=resumator-choose-upload onclick="up.style.display='';return false">Attach resume</a><div id=up style="display:none"><input type=file id=resumator-resume-value></div>""")
    JazzHR().before_his_turn(page)
    assert not page.locator("#resumator-resume-value").is_visible()  # nothing in it: left as it is
    page.locator("#resumator-resume-value").set_input_files({"name": "cv.pdf", "mimeType": "application/pdf", "buffer": b"x"})
    JazzHR().before_his_turn(page)
    assert page.locator("#resumator-resume-value").is_visible()
    page.close()


PAGE = """<body><h1>Intern</h1><form method=post action="/apply/AbC123xYz9" enctype="multipart/form-data" id=form_submit_new_resume>
<div class=form-group><label for=a>First Name*</label><input id=a name=resumator-firstname-value value="{first}"></div>
<div class=form-group><label for=b>Last Name*</label><input id=b name=resumator-lastname-value value=Rivera></div>
<div class=form-group><label for=c>GPA*</label><input id=c name=resumator-gpa-value value="3.5"></div>
<div id=resumator-resume class=form-group><label id=resumator-resume-label for=resumator-resume-value>Resume*</label>{red}
<div id=up>Attach resume as .pdf, .doc or .docx (limit 5MB) or <a id=resumator-resume-switch-paste href="#" onclick="show();return false">Paste resume</a><input type=file id=resumator-resume-value name=resumator-resume-value></div>
<div id=text style="display:none"><textarea id=resumator-resumetext-value name=resumator-resumetext-value></textarea></div></div>
<div class="resumator-field-wrapper"><div class=resumator-label id=resumator-q7-label>Which sectors interest you?*</div><div class=resumator-input><input type=hidden name="resumator-questionnaire[7]" class=resumator-questionnaire-checkbox-answer>
<label><input type=checkbox name=q7-1 class=resumator-questionnaire-checkbox value=Health {one}>Health</label>
<label><input type=checkbox name=q7-2 class=resumator-questionnaire-checkbox value="State & Local" {two}>State &amp; Local</label>
<label><input type=checkbox name=q7-3 class=resumator-questionnaire-checkbox value=Other>Other</label></div></div>
<iframe src="https://www.google.com/recaptcha/api2/anchor?k=1" width=304 height=78></iframe><textarea name="g-recaptcha-response" style="display:none"></textarea>
<a href="#" id=resumator-submit-resume style="text-transform:uppercase" onclick="if (document.querySelector('[name=g-recaptcha-response]').value) document.querySelector('form').submit(); return false">Submit Application</a></form>
<script>function show(){{document.querySelector('#resumator-resume-value').value='';up.style.display='none';text.style.display=''}}</script></body>"""
RED = '<b class="rz-1">{}</b>'  # nothing but its colour says that it is an error


@pytest.fixture(scope="module")
def browser_():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def test_a_form_given_back_gets_its_answers_again_and_the_text_after_two_refusals(browser_, tmp_path, monkeypatch):
    """No error class around the red words, one of three ticks gone. He also forgets the box once: that is no refusal."""
    cv = tmp_path / "Resume_Alex_Rivera.pdf"
    cv.write_bytes(b"%PDF-1.4 fictional")
    monkeypatch.setattr(runner, "resolve_file", lambda profile, row, what, accept: cv if what == "resume" else None)
    monkeypatch.setattr(answers, "resume_text", lambda path: "Alex Rivera\nIntern at Example Co")
    monkeypatch.setattr(runner, "SEEN", 50)
    monkeypatch.setattr(runner, "PERSON_WAIT", 5)
    monkeypatch.setattr(runner, "BACK_AFTER", 1)
    monkeypatch.setattr(runner.person, "put_away", lambda: None)
    back = [PAGE.format(first="Alexander", red=RED.format(words), one="checked", two="") for words in ("Attach or paste a resume", "Invalid file type, please select a .pdf")]
    replies, posts, shown, said = [*back, "<script>location.replace('/apply/confirm/AbC123xYz9')</script>"], [], [], []
    page = browser_.new_page()

    def serve(route):
        r = route.request
        if "applytojob.com" not in r.url:
            return route.fulfill(content_type="text/html", body="<body></body>")
        if r.method == "POST":
            posts.append(r.post_data_buffer or b"")
            return route.fulfill(content_type="text/html", body=replies.pop(0))
        route.fulfill(content_type="text/html", body="<h2>Danke</h2>" if "/confirm/" in r.url else PAGE.format(first="Alex", red="", one="checked", two="checked"))
    page.route("**/*", serve)
    ticks = [True, False, True, True]

    def call(p, what, button=None):
        said.append(what)
        shown.append((p.locator("#a").input_value(), p.locator(".resumator-questionnaire-checkbox:checked").count(),
                      p.evaluate("document.querySelector('#resumator-resume-value').files.length"), len(p.locator("#resumator-resumetext-value").input_value())))
        if ticks.pop(0):
            p.evaluate("document.querySelector('[name=g-recaptcha-response]').value = 'ok'")
        p.locator("#resumator-submit-resume").click()
    monkeypatch.setattr(runner, "_call_person", call)
    adapter = JazzHR()
    page.goto(BASE + "AbC123xYz9")
    page.locator("#resumator-resume-value").set_input_files(str(cv))
    ctx = SimpleNamespace(headed=True, he_submits=True, started=0, row={"id": "x", "company": "Acme"}, db_path=None, submit_clicked=False, part_sent=False,
                          code_active=False, profile={}, mode="submit")
    qa = [{"label": "Resume", "kind": "file", "value": "resume", "error": None}]
    button = adapter.submit_button(forms.snapshot(page, None))
    assert button["text"] == "SUBMIT APPLICATION"
    out = runner._submit(page, adapter, button, ctx, qa, [], lambda tag: None)
    page.close()
    assert out.status == "submitted" and len(posts) == 3
    text = len("Alex Rivera\nIntern at Example Co")
    # the lost tick is back each time; the name the site answers with stays; the file until it is refused a second time, then the text
    assert shown == [("Alex", 2, 1, 0), ("Alexander", 2, 1, 0), ("Alexander", 2, 1, 0), ("Alexander", 2, 0, text)]
    assert "改成贴文字" in said[3] and "改成贴文字" not in said[2]
    assert b"Resume_Alex_Rivera.pdf" in posts[1] and b"Intern at Example Co" in posts[2]
