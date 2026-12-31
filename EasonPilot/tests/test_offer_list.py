"""A list under "any offer of employment is contingent upon:" names what is signed once there is an offer."""
import pytest

from jobagent import config
from jobagent.apply import answers

ALL = {"arbitration": True, "sign_later_if_hired": True, "release_for_background_checks": True, "inventions_belong_to_employer": True}
HEAD = "I understand that any offer of employment is contingent upon: My ability to submit proof of my authorization to work lawfully in the country for which i am applying for employment. "
ITEM = "My agreement with, and signature on, Acme Pharmaceutical’s Non-Disclosure, Non-Competition and Inventions Agreement or Non-Discloseure, Inventions and Non-Solitation Agreement, as applicable."
REST = " A signed offer letter. Clearance following a complete standard background check."


def _agreed(monkeypatch, agreements):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": agreements})


def _stops(text):
    box = {"id": "a", "label": "Yes, I have read, understand and consent to the terms and conditions.", "kind": "checkbox_single", "terms": text}
    assert bool(answers.binding_part(box)) == bool(answers.binding_sentences(text)), "the box and the page are read alike"
    return bool(answers.binding_part(box))


def test_what_is_signed_after_an_offer_is_let_through(monkeypatch):
    _agreed(monkeypatch, ALL)
    assert not _stops(HEAD + ITEM + REST)
    assert not _stops("Any offer of employment is conditional on: " + ITEM + REST)
    assert not _stops(HEAD + "My agreement with, and signature on, the Company's Confidentiality and Non-Solicitation Agreement." + REST)


def test_only_with_his_yes(monkeypatch):
    _agreed(monkeypatch, {k: v for k, v in ALL.items() if k != "sign_later_if_hired"})
    assert _stops(HEAD + ITEM + REST)


@pytest.mark.parametrize("text", [
    ITEM,  # no heading: nothing says when
    "Checking the box below signifies: " + ITEM,
    "By submitting this application I confirm: " + ITEM,
    "Any offer of employment is contingent upon: My background check. I agree to the following. " + ITEM,  # something promised in between
    "Any offer of employment is contingent upon: My references. I acknowledge receipt of the policy below. " + ITEM,
    HEAD + ITEM.replace(", as applicable.", ", which I accept by checking this box."),
    HEAD + ITEM.replace(", as applicable.", ", as applicable, effective today."),
    HEAD + ITEM.replace("Acme Pharmaceutical’s", "the attached"),
    HEAD + ITEM + " I agree not to disclose confidential information and to sign the non-disclosure agreement now.",  # the next sentence is judged by itself
    HEAD + ITEM + " I waive my right to a trial by jury.",
    HEAD + "My agreement with, and signature on, the Class Action Waiver and Non-Competition Agreement." + REST,
    HEAD + "My agreement with, and signature on, Acme’s Class Action Waiver and Non-Competition Agreement." + REST,
    HEAD + "My agreement with, and signature on, Acme’s Non-Competition and Training Repayment Agreement." + REST,
    HEAD + "My agreement with, and signature on, Acme’s Non-Competition Agreement for twelve months." + REST,
    HEAD + "My agreement with Acme’s Non-Competition Agreement." + REST,  # nothing left to sign later
    HEAD + "My agreement not to compete with Acme and to hold Acme harmless." + REST,
])
def test_anything_more_still_stops(monkeypatch, text):
    _agreed(monkeypatch, ALL)
    assert _stops(text)
