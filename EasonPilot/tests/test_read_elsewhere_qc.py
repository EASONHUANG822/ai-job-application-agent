"""An arbitration agreement that is only named or linked, its text not on the page."""
import pytest

from jobagent import config
from jobagent.apply import answers


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}})


def _stops(text):
    said = bool(answers.binding_sentences(text))
    assert said == bool(answers.binds({"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}, True, "Acme"))
    return said


@pytest.mark.parametrize("text", [
    'By continuing, you agree to the terms & conditions of Target’s Mutual Arbitration Agreement.',
    'By continuing, you agree to the terms and conditions of the Acme Mutual Arbitration Agreement.',
    "I agree to Acme's Mutual Arbitration Agreement.",
    'I have read and agree to the Mutual Arbitration Agreement.',
    'I agree to the Arbitration Agreement (click here to review).',
    "I agree to be bound by the Company's Arbitration Policy.",
    'By submitting this application, you accept our Dispute Resolution and Arbitration Agreement.',
    'I acknowledge that I have reviewed the Arbitration Agreement linked above and agree to its terms.',
    'I agree to the terms of the Mutual Agreement to Arbitrate Claims.',
    'I agree to the terms of the attached Arbitration Agreement.',
    'I agree to the Arbitration Agreement available at www.acme.com/arbitration.',
    'Please read the Arbitration Agreement here. I agree to it.',
    'I consent to the Acme Arbitration Program.',
    "I understand that my application is subject to the Company's Arbitration Agreement.",
    'My application is governed by the terms of the Alternative Dispute Resolution Program, which requires arbitration.',
])
def test_named_only_stops(text):
    assert _stops(text)


@pytest.mark.parametrize("text", [
    'This Arbitration Agreement is governed by the Federal Arbitration Act.',
    'By signing below, I agree to the terms of this Arbitration Agreement.',
    'I have read and agree to the terms of this Mutual Arbitration Agreement.',
    'I agree to the terms and conditions of this Arbitration Provision.',
    'The Company and I agree that any dispute shall be resolved by binding arbitration. I accept the terms of the foregoing Arbitration Agreement.',
    'I agree that any dispute with the Company will be decided by binding arbitration under the rules of the American Arbitration Association.',
    'I agree that any dispute with the Company will be decided by binding arbitration. I agree to the terms of the above Arbitration Agreement.',
])
def test_text_on_the_page_goes_through(text):
    assert not _stops(text)
