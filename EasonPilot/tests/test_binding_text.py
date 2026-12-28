"""What the applicant signs with a name, though the box doesn't say so."""
import pytest

from jobagent.apply import answers

INITECH = ("I certify that all of the information I have provided on this application is true and complete. I expressly authorize, without reservation, the employer "
       "to contact and obtain information from all references.I hereby waive any and all rights and claims I may have regarding the employer, its agents, employees "
       "or representatives for seeking, gathering and using information, in a lawful manner, in the employment process.\nFirst & Last Name")
HF = ("I understand that overtime may be necessary.\nFrom the date of my employment, I agree that any invention, discovery or the equivalent that I may make are the "
      "sole property of the Company and I agree to assign any and all rights to any such invention or discovery to the Company.")
CHIESI = "I give my consent to any former employer to provide information about me and will hold the Company and my former employer harmless from any claim made on that basis."

NETAPP = ("I hereby release NetApp, my former employers and all other persons, corporations, partnerships and associations from any and all claims, demands or "
          "liabilities arising out of or in any way related to such investigation or disclosure.")


@pytest.mark.parametrize("text, words", [(INITECH, "waive any and all rights"), (NETAPP, "release NetApp"), (HF, "invention"), (CHIESI, "harmless"),
                                         ("You and the Company agree that any dispute shall be submitted to binding arbitration.", "arbitration"),
                                         ("I release from all liability all persons supplying such information.", "liability")])
def test_a_sentence_that_binds_is_found_in_the_page(text, words):
    (found,) = answers.binding_sentences(text)
    assert words in found


@pytest.mark.parametrize("text", [
    "Are you subject to any non-compete, non-solicitation or confidentiality agreement with a former employer?*",
    "Do you have any contractual or legal restrictions (e.g., non-compete agreements) that may limit your work with us? (required)",
    "Non-compete/Notice period comments*", "If yes, please describe the non-compete agreement you signed",
    "I certify that the answers given herein are true. I authorize the Company to contact my references. I understand employment is at will.",
    "If you served on active duty and were discharged or released from service, you may be a protected veteran and have the right to reemployment.",
    "We do not accept unsolicited resumes. Read our privacy policy to learn what rights you have.", ""])
def test_other_words_are_not_an_agreement(text):
    assert answers.binding_sentences(text) == []


def test_a_yes_counts_for_the_employer_it_was_given_to(monkeypatch, tmp_path):
    (tmp_path / "answers.yaml").write_text(
        '- {match: "^I hereby authorize Acme[\\\\s\\\\S]*release from liability", company: Acme, answer: "Yes (Acme only)"}\n'
        '- {match: "acknowledgement", terms: "WEG Electric Corp\\\\\\\\..*I release from all liability", answer: "Yes (WEG only)"}\n'
        '- {match: "recorded", company: Globex, answer: "Yes"}\n', encoding="utf-8")
    monkeypatch.setattr(answers.config, "CONFIG_DIR", tmp_path)
    assert [answers.agreed_with(c) for c in ("Acme, Inc.", "WEG", "Globex", "Initech Industrial", "")] == [True, True, False, False, False]



def test_a_long_sentence_is_agreed_to_as_far_as_it_was_read(monkeypatch):
    """A third of the binding sentences in the texts on file are longer than 300 characters, where they were cut: the one agreed to stopped
    again when the cut fell inside a word, and one that goes on differently after it passed when the cut fell between two."""
    for more in range(6):
        said = ("I hereby release Acme, my former employers and all other persons from any and all claims, demands and liabilities arising out of such inquiries, " + "x" * more
                + " and I authorize Acme to ask about my work record, education and other matters related to my suitability for employment and to talk to the references I have "
                  "listed about all of the letters, reports and other papers that they have on file about me")
        monkeypatch.setattr(answers, "_entries", lambda said=said: [{"match": "statement", "answer": "Yes", "terms": r"^\W*" + r"[\W\d]+".join(answers.re.findall(r"\w+", said)) + r"\W*$"}])
        left = lambda text: [b for b in answers.binding_sentences(text) if not answers.in_agreed_terms(b)]  # noqa: E731
        assert answers.binding_sentences(said + ".") and not left(said + ".")
        assert left(said + ", and I agree that every dispute shall be decided by binding arbitration.")


def test_a_text_agreed_to_in_full_is_ticked_and_signed_without_asking(monkeypatch, tmp_path):
    """Cooper Steel: the applicant had agreed to the whole text, and the planner, reading "non-competition" in it, left both boxes to them again."""
    text = "I hereby certify that my employment will not violate any non-competition covenant I have with a prior employer. I release my references from any and all liability."
    whole = r"^\W*" + r"[\W\d]+".join(answers.re.findall(r"[a-zA-Z]+", text)) + r"\W*$"
    (tmp_path / "answers.yaml").write_text(answers.yaml.safe_dump([{"match": r"^(I have read and agree\b.*|Signature)$", "terms": whole, "answer": "Yes (Acme)"}]), encoding="utf-8")
    monkeypatch.setattr(answers.config, "CONFIG_DIR", tmp_path)
    profile = {"name": {"first": "Alex", "last": "Rivera"}}
    monkeypatch.setattr(answers.config, "profile", lambda: profile)  # else it stands only after a test that has read the profile
    def got(label="I have read and agree to this statement", kind="checkbox_single", **more):
        item = answers._agreed_already({"id": "x", "kind": kind, "label": label, "terms": text, "value": "", "options": [], **more}, profile)
        return item and (item.value, item.basis)
    assert answers._deterministic({"id": "x", "kind": "text", "label": "Signature", "terms": text, "value": "", "options": []}, profile, None).value == "Alex Rivera"
    assert got() == (True, "consent") and got("Signature", "text") == ("Alex Rivera", "consent")
    assert got(kind="radio", options=["I agree", "I do not agree"]) == ("I agree", "consent") and got(kind="checkbox", options=["Yes"]) == (["Yes"], "consent")
    assert got(kind="radio", options=["Yes", "Yes, and keep me informed", "No"]) is None      # which yes: not for the program to say
    assert got(kind="radio", options=["I agree, also to binding arbitration of any claim", "I do not agree"]) is None  # the yes itself says more
    assert got(terms=text + " I agree to binding arbitration.") is None and got(terms="") is None   # one sentence more is another text
    assert got("I agree to receive offers by text message") is None and got("Signature date", "text") is None
    box = {"id": "x", "kind": "checkbox_single", "label": "I have read and agree to this statement", "terms": text}  # the site shows the text as the box's help too
    assert not answers.binds({**box, "note": text}, True) and not answers.binds({**box, "note": text[:90]}, True)
    assert answers.binds({**box, "note": "By ticking this I agree to binding arbitration."}, True) and answers.binds({**box, "label": "I accept", "note": text}, True)
    name = {"id": "y", "kind": "text", "label": "Signature", "note": text}  # over the signature it is only the box's help
    assert answers._agreed_already({**name, "value": ""}, profile).value == "Alex Rivera" and not answers.binds(name, "Alex Rivera")
    assert answers.binds({**name, "note": text + " I agree to binding arbitration."}, "Alex Rivera") and answers.binds({**name, "terms": text + " I agree to binding arbitration."}, "Alex Rivera")


def test_a_kept_sentence_says_nothing_of_the_rest(monkeypatch, tmp_path):
    """An employer, Magna, several employers are kept as one sentence of a longer text. A clause that stands beside it was never agreed to:
    not for the program to tick, and in the box's help it stops the form as it did before."""
    text = "I authorize Acme to contact any person or school. I release all persons from any liability or damages for giving information."
    more = text + " Any dispute goes to binding arbitration, and I waive my right to a jury trial."
    (tmp_path / "answers.yaml").write_text(answers.yaml.safe_dump([{"match": "I have read and consent to the above terms", "answer": "Yes",
        "terms": r"I authorize Acme to contact any person.*I release all persons from any liability or damages"}]), encoding="utf-8")
    monkeypatch.setattr(answers.config, "CONFIG_DIR", tmp_path)
    profile = {"name": {"first": "Alex", "last": "Rivera"}}
    monkeypatch.setattr(answers.config, "profile", lambda: profile)
    box = {"id": "x", "kind": "checkbox_single", "label": "I have read and consent to the above terms", "value": "", "options": []}
    ask = {**box, "kind": "radio", "options": ["Yes", "No"]}
    assert not answers.binds({**box, "terms": text}, True)  # the yes counts where it did
    assert answers._agreed_already({**box, "terms": more}, profile) is None and answers._agreed_already({**ask, "note": more}, profile) is None
    assert answers.binds({**box, "terms": more, "note": more}, True) and answers.binds({**ask, "note": more}, "Yes") and answers.binds({**box, "note": more}, True)


NOTIFY = "Please understand it is your responsibility to notify Acme’s hiring authority of any non-competition, non-solicitation or other post-employment restrictive covenants that may apply to you."
OFTEN = "These restrictions (for example, non-competition or non-solicitation clauses) are often found in offer letters, employment agreements, employee handbooks, policies or other documents you may have signed or acknowledged."

FAILS = "Failure to advise Acme Atleos of your non-competition, non-solicitation or other post-employment restrictive covenants may result in the revocation of an offer or disciplinary action up to and including termination."


def test_a_line_about_ties_to_a_former_employer_promises_nothing():
    """ICF and NCR Atleos say what a non-compete is, then ask whether there is one."""
    assert answers.binding_sentences(f"{NOTIFY} {OFTEN}\nAre you subject to any such restrictions?") == []
    assert answers.binding_sentences(f"{NOTIFY} {FAILS}") == []


@pytest.mark.parametrize("text", [
    NOTIFY[:-1] + ", and you agree to hold Acme harmless.", NOTIFY[:-1] + "; you accept Acme's own non-competition agreement.",
    "These restrictions are often found in the non-competition agreement you accept by applying, by which you waive any claim.",
    "You agree to these restrictions (for example, non-competition or non-solicitation clauses).",
    "It is your responsibility to notify Acme of any non-competition agreement, and to sign the Company's.",
    "It is your responsibility to notify Acme of your acceptance of, and you hereby agree to be bound by, the non-competition covenants that may apply to you.",
    "It is your responsibility to inform Acme that you will comply with any non-competition covenants of the Company that may apply to you.",
    "It is your responsibility to advise us of, and to honor after you leave Acme, the non-solicitation covenants that may apply to you.",
    "These restrictions (non-solicitation of Acme customers for one year) are commonly contained in our employment agreement, which you accept by signing below.",
    "Such restrictions are usually found in the non-competition agreement, and by applying you consent to them.",
    "Please understand that these restrictions (non-competition, non-solicitation) are commonly included in our handbook, and you must sign it on your first day.",
    FAILS[:-1] + ", and you agree to repay Acme.", FAILS[:-1] + " and by applying you waive any claim.",
    "Failure to advise Acme of your breach of the non-competition covenants you accept by applying may result in termination.",
    "Failure to comply with the Company's non-competition covenants, which you accept, may result in disciplinary action.",
    "Failure to advise Acme of your non-competition covenants may result in termination of your right to sue, which you agree to.",
    # told to somebody else, or later, or under a contract: then the covenants are this employer's own
    "Failure to advise your new employer of your non-competition covenants may result in disciplinary action.",
    "Failure to notify every future employer of your Non-Competition Agreement will result in disciplinary action.",
    "Failure to notify Acme's competitors of your non-compete agreement and non-solicitation covenants may result in termination.",
    "Failure to inform Acme under this Agreement of your non-solicitation covenants will result in disciplinary action.",
    "Failure to advise Acme for 24 months after termination of your non-competition covenants may result in disciplinary action.",
    "Failure to notify Acme before accepting any employment of your non-solicitation and non-competition obligations may result in termination.",
    "It is your responsibility to notify any subsequent employer of the non-competition covenants and employment agreement that may apply to you."])
def test_one_that_also_promises_something_still_stops(text):
    assert answers.binding_sentences(text)
