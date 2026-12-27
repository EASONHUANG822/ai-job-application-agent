"""Ashby marks a required question only on its title (a class; the star is drawn by CSS). The page is a local copy of
the shapes on Teza's form, where a required choice and a required attachment were left blank and passed for finished."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import answers, forms
from jobagent.apply.adapters import Ashby

TITLE = '<label class="_heading_1 %s ashby-application-form-question-title" %s>%s</label>'
ENTRY = '<div class="_fieldEntry_1 ashby-application-form-field-entry">%s</div>'
GROUP = '<fieldset class="_fieldEntry_1 ashby-application-form-input-radio-group">%s</fieldset>'
BOXES = GROUP.replace("radio-group", "checkbox-group")
REQ = "_required_f7cvd_91"


def _choices(kind, name, options):
    """Ashby gives the radios of a question one name, but names each checkbox after its own option."""
    return "".join(f'<div><input type="{kind}" id="{name}{i}" name="{name if kind == "radio" else o}">'
                   f'<label for="{name}{i}">{o}</label></div>' for i, o in enumerate(options))


PAGE = "<form>" + "".join([
    '<div><h2>Application</h2><input type="file" id="autofill"></div>',  # the "autofill from resume" drop zone
    ENTRY % (TITLE % (REQ, 'for="_systemfield_name"', "Name") + '<input type="text" id="_systemfield_name">'),
    ENTRY % (TITLE % ("", 'for="pref"', "Preferred Name") + '<input type="text" id="pref">'),
    ENTRY % (TITLE % (REQ, 'for="_systemfield_resume"', "Resume") + '<input type="file" id="_systemfield_resume">'),
    ENTRY % (TITLE % (REQ, 'for="proposal"', "Your Research (project) proposal") + '<input type="file" id="proposal">'),
    ENTRY % (TITLE % ("", 'for="extra"', "Additional attachments") + '<input type="file" id="extra">'),
    GROUP % (TITLE % (REQ, "", "Which stream are you applying for?") + _choices("radio", "stream", ["Trading", "Data"])),
    GROUP % (TITLE % ("", "", "Which office do you prefer?") + _choices("radio", "office", ["Austin", "Chicago"])),
    BOXES % (TITLE % (REQ, "", "Which tools do you use?") + _choices("checkbox", "tools", ["Python", "R"])),
    BOXES % (TITLE % ("", "", "Please check one of the boxes below:*") + _choices("checkbox", "dis", ["Yes", "No", "I do not want to answer"])),
    BOXES % (TITLE % (REQ, "", "Privacy notice") + _choices("checkbox", "ack", ["I acknowledge the notice"])),
    ENTRY % (TITLE % (REQ, "", "Education History") + '<input type="text" id="school" aria-label="School">'
             + _choices("checkbox", "still", ["Still Student?"])),
    ENTRY % (TITLE % (REQ, "", "Declaration") + _choices("checkbox", "decl", ["I certify this is true"])),
    ENTRY % (TITLE % ("", 'for="sign"', "Self Identify") + '<div><p>Voluntary Self-Identification of Disability</p>'
             '<p><strong>Name</strong>*</p></div><input type="text" id="sign">'),
    ENTRY % (TITLE % (REQ, "", "Will you require sponsorship?") + '<div><input role="combobox" placeholder="Start typing..."><button type="button">v</button></div>'),
    ENTRY % (TITLE % (REQ, "", "Earliest start") + '<input type="text" placeholder="Pick date...">'),
    ENTRY % (TITLE % ("", "", "Preferred team") + '<div><input role="combobox"></div>'),
    BOXES % (TITLE % ("", "", "Newsletter") + _choices("checkbox", "news", ["Send me news"])),
]) + '<button type="submit">Submit Application</button></form>'


@pytest.fixture(scope="module")
def fields():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(PAGE)
        got = forms.snapshot(page, Ashby.root).fields
        browser.close()
    return [f for f in got if Ashby().relevant(f)]


def _required(fields, start):
    hits = [f for f in fields if start in f["label"]]
    assert len(hits) == 1, [f["label"] for f in fields]
    return hits[0]["required"]


@pytest.mark.parametrize("label", ["Which stream", "Which tools", "acknowledge", "I certify", "Self Identify — Name",
                                   "Will you require sponsorship", "Earliest start"])
def test_required_choices_are_seen_from_their_title(fields, label):  # An employer: its sponsorship list was left blank and Submit was clicked
    assert _required(fields, label) is True


@pytest.mark.parametrize("label", ["Preferred Name", "Which office", "Send me news", "Still Student?", "Preferred team"])
def test_optional_questions_stay_optional(fields, label):
    assert _required(fields, label) is False


def test_boxes_under_one_question_are_one_field(fields):
    """An employer's "Please check one of the boxes below" was read as three required boxes, so it could never be answered."""
    boxes = [f for f in fields if f["label"].startswith("Please check one")]
    assert len(boxes) == 1 and boxes[0]["kind"] == "checkbox" and boxes[0]["required"] is True
    assert boxes[0]["options"] == ["Yes", "No", "I do not want to answer"]
    assert forms.missing_required([{**boxes[0], "value": ["I do not want to answer"]}]) == []


def test_blank_required_choices_stop_the_submission(fields):
    missing = " / ".join(forms.missing_required(fields))
    for label in ("Which stream", "Which tools", "acknowledge", "Your Research (project) proposal"):
        assert label in missing
    for label in ("Preferred Name", "Which office", "news", "Additional attachments"):
        assert label not in missing


def test_only_required_or_known_attachments_are_form_questions(fields):
    files = [f["label"] for f in fields if f["kind"] == "file"]
    assert len(files) == 2 and files[0].startswith("Resume") and files[1].startswith("Your Research (project) proposal")


@pytest.mark.parametrize("reply", ["", "resume", answers.UNKNOWN])
def test_a_required_attachment_you_have_not_given_goes_to_you(fields, reply):
    """Whatever the LLM says: the resume is never uploaded in place of another required document."""
    class FakeLLM:
        def json_chat(self, system, user, max_tokens=0):
            return {"answers": {f["id"]: {"value": reply, "basis": ""} for f in fields if f["kind"] == "file"}}

    profile = config.profile()
    row = {"company": "Acme", "title": "Data Intern", "resume": "SDE"}
    plan = answers.plan([f for f in fields if f["kind"] == "file"], FakeLLM(), profile, row,
                        config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    assert [it.field["label"] for it in plan.items if it.value == "resume"] == \
        [f["label"] for f in fields if f["label"].startswith("Resume")]
    assert len(plan.unknown) == 1 and plan.unknown[0].startswith("Your Research (project) proposal")


def test_a_list_that_opens_on_a_key_is_read():
    """An employer: clicking the box shows nothing, the arrow key opens ten answers."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content('''<form><label for=s>Will you require sponsorship?</label><input id=s role=combobox aria-haspopup=listbox>
            <div role=listbox id=l hidden><div role=option>I am a U.S. citizen</div><div role=option>I will work under CPT</div></div></form>
            <script>s.onkeydown = (e) => { if (e.key === "ArrowDown") l.hidden = false; if (e.key === "Escape") l.hidden = true; }</script>''')
        f = forms.snapshot(page, None).fields[0]
        forms.load_dropdown_options(page, [f])
        assert f["options"] == ["I am a U.S. citizen", "I will work under CPT"] and page.locator("#l").is_hidden()
        browser.close()

