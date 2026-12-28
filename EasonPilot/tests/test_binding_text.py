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


NOTIFY = "Please understand it is your responsibility to notify Acme’s hiring authority of any non-competition, non-solicitation or other post-employment restrictive covenants that may apply to you."
OFTEN = "These restrictions (for example, non-competition or non-solicitation clauses) are often found in offer letters, employment agreements, employee handbooks, policies or other documents you may have signed or acknowledged."


def test_a_line_about_ties_to_a_former_employer_promises_nothing():
    """ICF and NCR Atleos say what a non-compete is, then ask whether there is one."""
    assert answers.binding_sentences(f"{NOTIFY} {OFTEN}\nAre you subject to any such restrictions?") == []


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
    "Please understand that these restrictions (non-competition, non-solicitation) are commonly included in our handbook, and you must sign it on your first day."])
def test_one_that_also_promises_something_still_stops(text):
    assert answers.binding_sentences(text)
