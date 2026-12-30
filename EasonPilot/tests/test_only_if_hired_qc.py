"""Signed only after hiring, or promised now in the other half of the sentence."""
import pytest

from jobagent import config
from jobagent.apply import answers


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}})


def _box(text):
    return {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}


@pytest.mark.parametrize("text", [
    "If hired, and as an applicant I accept the Arbitration Policy, I will be required to sign the Company's Arbitration Agreement.",
    "If hired, I will be required to sign the Company's Arbitration Agreement: I agree to the Mutual Arbitration Agreement.",
    'If hired, I will be required to accept the Mutual Arbitration Agreement I agree to with this form.',
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, which I accept.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, to which I agree.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, and agree to the terms of the Mutual Arbitration Agreement.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, and consent to the Company's Arbitration Policy as an applicant.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement; I also agree to the Mutual Arbitration Agreement.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, but as an applicant I agree to the Company's Arbitration Policy.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, and my application is subject to the Company's Arbitration Policy.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, and this application is governed by the terms of the Arbitration Agreement.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, the terms of which apply to this application.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, and by submitting this application I accept the Arbitration Agreement.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, and I hereby agree to the Mutual Arbitration Agreement.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement and as an applicant to accept the Mutual Arbitration Agreement today.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, whether or not I am hired.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement, which also covers my application.",
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement. I agree to the Mutual Arbitration Agreement.",
    'I agree to the Mutual Arbitration Agreement and, if hired, I will be required to sign it again.',
    "I agree to the terms of the Company's Arbitration Agreement if hired or not hired.",
    "By applying, and if hired, I agree to be bound by the Company's Arbitration Policy.",
    "If hired, I agree to the terms of the Company's Mutual Arbitration Agreement.",
    'If hired, I will be bound by the terms of the Mutual Arbitration Agreement, a copy of which I have read and accept.',
    'If I am hired, I will be required to consent to the Handbook, and the Arbitration Agreement which I have reviewed and accept.',
    "As an applicant, or if hired, I am required to consent to the terms of the Company's arbitration agreement.",
])
def test_a_promise_made_now_stops(text):
    assert answers.binding_sentences(text) and answers.binds(_box(text), True, "Acme")


@pytest.mark.parametrize("text", [
    "I understand that, if hired, I will be required to consent to the terms of the Company's arbitration agreement.",
    'I understand that, if hired, I will be required to consent to the terms of the Greystar Management Services, LLC mandatory arbitration agreement for the resolution of all employment related claims.',
    "If hired, I will be required to read and sign the terms and conditions of the Company's Arbitration Agreement.",
    "If hired, I will be required to sign the Company's Mutual Arbitration Agreement.",
    "I understand that if hired, I will be required to consent to the terms of the Company's mutual arbitration agreement as a condition of employment.",
])
def test_only_after_hiring_goes_through(text):
    assert not answers.binding_sentences(text) and not answers.binds(_box(text), True, "Acme")
