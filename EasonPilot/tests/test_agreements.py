"""Agreements that bind the applicant are theirs to accept; answers fit the box they go in. Fictional applicant."""
import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import answers, forms

NDA = "I acknowledge that I have read, understood, and agree to be bound by the terms set forth in the Applicant Non-Disclosure Agreement."
SIGN = "Please print your name if you agree to the terms and conditions set forth in the applicant Non-Disclosure Agreement."
PRIVACY = "I have read the privacy notice"
ROW = {"id": "j", "company": "Acme Robotics", "title": "Data Intern", "url": "https://jobs.example/1", "ats": "greenhouse", "resume": "SDE", "screen_json": "{}"}


class LLM:
    def __init__(self, said):
        self.said = said

    def json_chat(self, system, user, max_tokens):
        return {"answers": {f["id"]: {"value": self.said[f["label"]], "basis": "consent"} for f in json.loads(user.split("Form fields:\n", 1)[1])}}


def field(label, kind="combobox", **more):
    return {"id": label[:9], "label": label, "kind": kind, "required": True, "options": ["Yes", "No"] if kind == "combobox" else [], "value": "", **more}


def plan(monkeypatch, fields, said, rules=()):
    monkeypatch.setattr(answers, "extra_answers", lambda: tuple(rules))
    monkeypatch.setattr(answers, "_shareable", lambda f: False)
    monkeypatch.setattr(answers, "resume_text", lambda path: "Python, SQL")
    return answers.plan(fields, LLM(said), config.profile(), ROW, Path("resume.pdf"))


def test_the_right_degree_already_in_the_box_stays(monkeypatch):
    # The box showed "BS", the list came back in part, and the job went to the user
    label = "Education 2 — Degree"
    for shown, kept in (("BS", ["BS"]), ("MS", []), ("", [])):
        out = plan(monkeypatch, [field(label, options=["Select One", "MS"], value=shown)], {label: "Bachelor's Degree"})
        assert [it.value for it in out.kept] == kept and bool(out.unknown) is not bool(kept)


def test_the_very_answer_already_in_the_box_stays(monkeypatch):
    # "United States" stood in the box, the list opened with the eight countries that have "us" in them
    label, part = "Mobile Phone - Country", ["Australia", "Austria", "Mauritius", "Russian Federation"]
    for shown, kept in (("United States", ["United States"]), ("Austria", []), ("United States Minor Outlying Islands", []), ("", [])):
        out = plan(monkeypatch, [field(label, options=part, value=shown)], {label: "United States"})
        assert [it.value for it in out.kept] == kept and bool(out.unknown) is not bool(kept)


@pytest.mark.parametrize("label, want, shown, same", [
    ("Education 1 — Degree", "Bachelor of Science", "B.S.", True), ("Degree", "Master of Science", "MSc", True), ("Degree Type", "Master's Degree", "MS", True),
    ("Degree", "Bachelor of Science", "BA", False), ("Degree", "Bachelor's Degree", "Degree", False), ("Degree", "Master's Degree", "MBA", False), ("Degree", "Master's Degree", "", False),
    ("Expected degree completion date", "December 2027", "December 2026", False), ("Visa status", "F-1 student", "J-1 student", False)])
def test_what_counts_as_the_same_degree(label, want, shown, same):
    assert answers._shows_degree(label, want, shown) is same


def test_the_resumes_links_are_read(tmp_path):
    from pypdf import PdfWriter
    from pypdf.annotations import Link
    w, path = PdfWriter(), tmp_path / "Resume.pdf"
    w.add_blank_page(200, 200)
    for url in ("https://projects.example/", "mailto:alex@example.com", "https://projects.example/"):
        w.add_annotation(0, Link(rect=(10, 10, 50, 20), url=url))
    w.write(path)
    assert answers.resume_links(str(path)) == ("https://projects.example/",) and answers.resume_links(str(tmp_path / "no.pdf")) == ()


def test_an_nda_waits_for_the_applicant(monkeypatch):
    # Answered Yes and signed with the applicant's name, and both checks let it through
    fields = [field(NDA), field(SIGN, "text"), field(PRIVACY, "checkbox_single")]
    out = plan(monkeypatch, fields, {NDA: "Yes", SIGN: "Alex Rivera", PRIVACY: True})
    assert out.unknown == [NDA, SIGN] and [it.value for it in out.items] == [True]


def test_it_is_accepted_once_they_said_yes(monkeypatch):
    out = plan(monkeypatch, [field(NDA), field(SIGN, "text")], {NDA: "Yes", SIGN: "Alex Rivera"}, [("applicant non-disclosure agreement", "Yes (agreed on 2026-12-23)")])
    assert not out.unknown and [it.value for it in out.items] == ["Yes", "Alex Rivera"]


@pytest.mark.parametrize("label, value, stops", [
    ("I agree to binding arbitration of any dispute", True, True),
    ("Do you agree to waive your right to a jury trial?", "Yes", True),
    ("I release the company from all claims and liability", "I agree", True),
    ("Are you bound by a non-compete or non-solicitation agreement?", "No", False),
    ("I certify that the information is accurate", True, False),
    ("Do you agree to the privacy policy?", "Yes", False),
    ("Are you releasing any software this year?", "Yes", False),
])
def test_only_binding_agreements_stop(monkeypatch, label, value, stops):
    monkeypatch.setattr(answers, "extra_answers", lambda: ())
    assert answers.binds(field(label, "checkbox_single" if value is True else "combobox"), value) is stops


def test_a_long_answer_is_cut_at_a_sentence(monkeypatch):
    # 402 characters in a box for 255, and the page kept "In coursework, I used SQ"
    q, text = "Describe your experience with technical tools", "I used Python at Acme for two years. " * 5 + "In coursework, I used SQL and Tableau to build many dashboards for a class project."
    out = plan(monkeypatch, [field(q, "text", maxlength=200)], {q: text})
    assert len(out.items[0].value) <= 200 and out.items[0].value.endswith("two years.")
    assert plan(monkeypatch, [field(q, "text", maxlength=20)], {q: text}).unknown == [q]


def test_the_limit_of_a_one_line_box_is_read():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content('<form><label for="a">Tools*</label><input id="a" maxlength="255" required><label for="z">ZIP</label><input id="z" maxlength="5"></form>')
        got = {f["label"].strip("*"): f.get("maxlength") for f in forms.snapshot(page, "form").fields}
        b.close()
    assert got == {"Tools": 255, "ZIP": None}


HARMLESS = "I certify that the answers given herein are true and complete. I authorize the Company to contact my references. " * 12
HARSH = HARMLESS + ("I hereby release the Company from any liability as a result of any such contacts. Any claim or lawsuit relating to my "
                    "service must be filed no more than six (6) months after the date of the employment action. I waive any statute of limitations to the contrary.")
BOX = "I agree to the Candidate Acknowledgement"


def ack(text, extra=""):
    """Dayforce's last page: the employer's own text, then the box in a wrapper of its own."""
    return (f"<div><div><p>Please review the statement below.</p><div>{text}</div></div>{extra}"
            f"<div class=ant-form-item><label><input type=checkbox id=a>{BOX}</label></div></div>")


def terms_of(html):
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(html)
        got = next(f for f in forms.snapshot(page, None).fields if f["kind"] == "checkbox_single")
        b.close()
    return {**got, "required": True}


def test_the_text_behind_a_consent_box_is_read_before_it_is_ticked(monkeypatch, tmp_path):
    # The box only says "I agree to the Candidate Acknowledgement"; the text above it waives rights
    harmless, harsh = terms_of(ack(HARMLESS)), terms_of(ack(HARSH))
    assert [it.value for it in plan(monkeypatch, [harmless], {BOX: True}).items] == [True]
    out = plan(monkeypatch, [harsh], {BOX: True})
    assert not out.items and len(out.unknown) == 1 and "release the Company from any liability" in out.unknown[0]
    # a "yes" to one employer's text is not a yes to another's
    (tmp_path / "answers.yaml").write_text('- {match: "^I agree to the Candidate Acknowledgement$", terms: "Acme Robotics.*six .6. months", answer: "Yes (agreed)"}\n')
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    assert answers.binds(harsh, True) and not answers.binds({**harsh, "terms": f"Acme Robotics. {harsh['terms']}"}, True)
    assert answers.extra_answers.__name__ == "<lambda>" or answers.extra_answers() == ()


def test_what_a_bare_i_agree_is_about_is_shown_to_the_model(monkeypatch):
    """Barge, Kentucky, Turner: the box says "I agree" and no more. The model had nothing to say yes to, and
    the yes to one employer's statement was the same question as another's."""
    bare = lambda text, says="I agree": terms_of(ack(text).replace(BOX, says))  # noqa: E731
    one, other, harsh = bare(HARMLESS), bare("I certify that I have used no one else's login. " * 8), bare(HARSH)
    assert one["label"].startswith("I agree") and "I certify that the answers given herein are true" in answers._describe(one)["help_text"]
    assert answers._cache_key(one) != answers._cache_key(other)
    assert [it.value for it in plan(monkeypatch, [one], {one["label"]: True}).items] == [True]
    for said in (True, "__UNKNOWN__"):  # the report says what holds it up, whoever stopped it
        out = plan(monkeypatch, [harsh], {harsh["label"]: said})
        assert not out.items and "release the Company from any liability" in out.unknown[0]
    short = bare("I agree that any dispute is settled by binding arbitration.")  # too short to be seen as a statement under any other box
    assert not plan(monkeypatch, [short], {short["label"]: True}).items
    assert not bare(HARMLESS, BOX)["note"] and not bare(HARMLESS, "I agree to receive text messages")["note"], "a box that says what it is about"


def test_the_text_of_other_questions_is_not_the_consent_boxs():
    assert "terms" not in terms_of(ack("", "<label>Tell us about yourself<textarea></textarea></label>" + "<p>" + HARSH + "</p>").replace("Please review the statement below.", ""))


@pytest.mark.parametrize("text, stops", [
    ("any dispute shall be settled by arbitration", True), ("I agree to indemnify the Company", True),
    ("Any lawsuit must be filed within 180 days of the event", True),
    ("I authorize a background check and the release of my school records", False),
    ("My application stays active for no more than 60 days", False),
])
def test_which_terms_need_the_applicant(monkeypatch, text, stops):
    monkeypatch.setattr(answers, "extra_answers", lambda: ())
    assert answers.binds({**field(BOX, "checkbox_single"), "terms": text}, True) is stops


def test_a_name_under_a_release_is_a_signature(monkeypatch):
    # An employer: "... release the employer from liability ..." over a box that is only headed "Name"
    monkeypatch.setattr(answers, "extra_answers", lambda: ())
    first, last = config.profile()["name"]["first"], config.profile()["name"]["last"]
    text = "I release my former employers from all liability for giving this information. Name"
    assert answers.binds(field(text, "text"), f"{first} {last}") and answers.binds(field(text, "text"), f"{first} {last}, 12/23/2026")
    assert not answers.binds(field("Full name", "text"), f"{first} {last}") and not answers.binds(field(text, "text"), "Acme Robotics")
    assert answers.binds(field("I agree to hold the Company harmless", "checkbox_single"), True)
    assert answers.binds(field("I agree that any claim must be filed within six (6) months of the event", "checkbox_single"), True)


def test_a_status_is_not_picked_for_the_applicant(monkeypatch):
    # Ten statements under a sponsorship question; the LLM would have taken the CPT one
    q, cpt = "Will you require sponsorship for employment now or in the future?", "I am authorized to work in the U.S. under CPT"
    ten = ["I am a U.S. citizen or permanent resident", cpt, "I require initial H-1B sponsorship to work here now"]
    out = plan(monkeypatch, [field(q, options=ten)], {q: cpt})
    assert not out.items and all(o in out.unknown[0] for o in ten)
    out = plan(monkeypatch, [field(q, options=ten)], {q: cpt}, [("require sponsorship", f"Acme Robotics only: pick '{cpt}'")])
    assert [it.value for it in out.items] == [cpt]
    out = plan(monkeypatch, [field(q, options=ten)], {q: cpt}, [("require sponsorship", f"Globex only: pick '{cpt}'")])
    assert not out.items and out.unknown
    assert not answers._own_status_only(field(q), "No") and not answers._own_status_only(field("Visa status", options=ten), cpt)


def test_an_agreement_accepted_for_one_company_is_not_accepted_for_another(monkeypatch, tmp_path):
    # An employer: the question is headed "NDA", with nothing in it that names the company
    nda = {**field("NDA", "combobox"), "note": "Please read and consent to our non-disclosure agreement before you proceed", "options": ["I consent"]}
    rule = ("^NDA\\b[\\s\\S]*non-?disclosure agreement", "Yes: I consent (Acme Robotics only)")
    monkeypatch.setattr(answers, "extra_answers", lambda: (rule,))
    (tmp_path / "answers.yaml").write_text(json.dumps([{"match": rule[0], "answer": rule[1], "company": "Acme Robotics"}]))
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    assert not answers.binds(nda, "I consent", "Acme Robotics, Inc.")
    assert answers.binds(nda, "I consent", "Other Corp") and answers.binds(nda, "I consent")
    # An employer's only option is "Confirmed": as binding as "I agree"
    receipt = field("Please confirm receipt of the above linked Global Data Privacy Notice and US Arbitration Agreement.")
    assert answers.binds(receipt, "Confirmed", "Other Corp")


@pytest.mark.parametrize("says, stops", [
    ("No, I am not subject to a non-compete or non-solicitation agreement", False), ("I have not signed a non-disclosure agreement with a former employer.", False),
    ("I am not subject to any non-compete agreement and I agree to arbitration of all claims.", True), ("I have not signed a non-compete agreement, and I waive any claims.", True),
    ("I agree not to compete with the company under this non-compete agreement.", True),
    ("I am not bound by any agreement other than the Company's non-compete agreement", True), ("I am not subject to any non-compete, non-solicitation or other agreement with a current or former employer", False),
    ("I have not signed any other non-compete agreement and am bound by the Company's non-compete agreement", True),
    ("I have not signed a non-compete agreement so I will sign the Company's non-compete agreement", True),
    ("I have not entered into any agreement and give up my right to sue under the non-compete agreement", True),
    ("I am not subject to any agreement and assign all rights in my inventions to the Company under this agreement", True),
    ("I have not signed a non-compete but I agree to sign the Company's non-compete and non-solicitation agreement", True),
    ("I am not bound by any agreement with my current employer and I hereby waive my right to a jury trial", True),
    ("I have not entered into any non-compete agreement and agree to indemnify the Company for any breach of this agreement", True)])
def test_saying_that_one_is_not_bound_binds_nobody(says, stops):
    """The picked answer itself was taken for a clause to sign, and the application was not sent."""
    from jobagent.apply import answers
    assert bool(answers.binding_sentences(says)) == stops


DELL = ("As part of the candidate verification process, we may be taking screenshot(s) in between and/or at the start of the interview process. For this purpose, please "
        "confirm your acceptance to the following statement: “I agree and hereby provide my consent for the screenshot to be captured, retained and used for my verification process”.")
PHOTO = "We may take a photo or recording during certain virtual interviews. Do you consent to this?"


@pytest.mark.parametrize("label, value, stops", [
    (DELL, "I Agree", True), (DELL, "I Do Not Agree", False), (PHOTO, "Yes", True), (PHOTO, ["Yes"], True), (PHOTO, "No", False),
    ("I have reviewed the Biometric Information Notice & Consent and I authorize Acme to collect, store and use my biometric information.", "Yes, I Consent.", True),
    ("I consent to the audio and/or video recording of my future interviews.", True, True), ("I consent to the audio and/or video recording of my future interviews.", False, False),
    ("We ask to record the conversation so it can be transcribed. Do you consent to this?", "Okay, I consent to being recorded", True),
    ("Do you consent to receive automated calls and pre-recorded voice messages from Acme?", "Yes", False),
    ("Have you used Excel to record interviews with customers?", "Yes", False), ("I agree to the Privacy Policy", True, False)])
def test_being_recorded_or_photographed_is_asked_about(label, value, stops):
    """Yes was said for the applicant three times; other employers' same question was left to them."""
    assert answers.binds(field(label, "checkbox_single" if isinstance(value, bool) else "radio"), value) is stops


def test_a_privacy_notice_that_only_names_such_data_does_not_stop():
    box = field("I accept", "checkbox_single")
    assert not answers.binds({**box, "terms": "Biometric information: we do not collect it. I agree that my data is kept for two years."}, True)
    assert not answers.binds({**box, "terms": "I understand and consent that the use of recording devices during an interview is not permitted."}, True)
    assert answers.binds({**box, "terms": "Welcome. I consent to the capture of my facial images during the interview. Thank you."}, True)


def test_the_applicants_yes_to_recordings_opens_them(monkeypatch):
    yes = [{"match": "record|biometric|screenshot|photo", "answer": "Yes, the applicant consents to it"}]
    monkeypatch.setattr(answers, "_entries", lambda: yes)
    monkeypatch.setattr(answers, "extra_answers", lambda: [(e["match"], e["answer"]) for e in yes])
    assert not answers.binds(field(DELL, "radio"), "I Agree") and not answers.binds(field(PHOTO, "radio"), "Yes")


@pytest.mark.parametrize("label, value, stops", [
    ("May we record your interview?", "Yes", True), ("May we record your interview?", "No", False), ("Is it OK if we record the call?", "Sure", True),
    ("Are you comfortable with the interview being recorded?", "Yes", True), ("Interviews are recorded by BrightHire. Please select one.", "I agree", True),
    ("Interview recording", "Opt in", True), ("Do you object to being recorded during the interview?", "No", True), ("Do you object to being recorded during the interview?", "Yes", False),
    ("Would you like to opt out of interview recording?", "No", True), ("Do you consent to being filmed or videotaped?", "Yes", True),
    ("Do you consent to the collection of your fingerprints?", "Yes", True), ("I will be required to pass a background check and fingerprints. Do you agree?", "I agree", False),
    ("We will not record the interview unless you consent. Do you consent to recording the interview?", "Yes", True),
    ("Are you comfortable making 50 calls a day?", "Yes", False), ("Can we contact you about other roles?", "Yes", False), ("Are you comfortable recording inventory counts?", "Yes", False),
    ("Do you have experience recording and transcribing meetings?", "Yes", False), ("Do you consent to a check of your driving record?", "Yes", False),
    ("I acknowledge that I must use my own camera to take pictures of the store shelves", "Yes", False)])
def test_other_words_for_being_recorded(label, value, stops):
    """The yes stands in the answer, the question has no "consent" in it, or No is the yes."""
    assert answers.binds(field(label, "radio"), value) is stops


def test_typed_yes_and_a_notice_in_two_sentences():
    assert answers.binds(field("Consent to audio recording", "text"), "Yes") and not answers.binds(field("Consent to audio recording", "text"), "No")
    box = field("I have read the notice", "checkbox_single")
    assert answers.binds({**box, "terms": "We record interviews. By ticking you consent to this."}, True)
    assert not answers.binds({**box, "terms": "By submitting I acknowledge that Acme does not collect my biometric information."}, True)
    assert not answers.binds({**box, "terms": "We use cookies to record your visit. By continuing you agree to this policy."}, True)


def test_a_yes_given_to_one_employer_only(monkeypatch):
    """The an employer entry names the employer in its answer and has no `company`: his own yes was stopped."""
    only = [{"match": "consent to (being|be) recorded|record.*consent", "answer": "D. E. Shaw only: Yes, I consent to being recorded. Any other company: __UNKNOWN__"}]
    monkeypatch.setattr(answers, "_entries", lambda: only)
    monkeypatch.setattr(answers, "extra_answers", lambda: [(e["match"], e["answer"]) for e in only])
    asks = field("We may ask to record the conversation. Do you consent to this?", "radio")
    assert not answers.binds(asks, "Yes", "D. E. Shaw") and answers.binds(asks, "Yes", "Acme")
