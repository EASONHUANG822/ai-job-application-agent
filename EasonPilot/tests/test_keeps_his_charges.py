"""Greystar prints two sentences about the arbitration agreement it asks for once somebody is hired; the second only says what stays allowed."""
import pytest

from jobagent import config
from jobagent.apply import answers

FIRST = "I understand that, if hired, I will be required to consent to the terms of the Greystar Management Services, LLC mandatory arbitration agreement for the resolution of all employment related claims."
CUT = ("I further understand that in consenting to the terms of the said mandatory arbitration agreement, I would not be prohibited from filing an administrative charge with any "
       "federal, state or local administrative agency such as the U.S.")
AFTER = " Department of Labor (‘DOL’), the National Labor Relations Board (“NLRB”), or the Equal Employment Opportunity Commission (“EEOC”)."


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    monkeypatch.setattr(config, "profile", lambda: {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}})


def _box(text):
    return {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}


@pytest.mark.parametrize("text", [f"{FIRST} {CUT}{AFTER}", f"{FIRST} {CUT}", CUT])
def test_what_it_leaves_him_is_no_promise(text):
    assert not answers.binding_sentences(text) and not answers.binds(_box(text), True, "Acme")


@pytest.mark.parametrize("text", [
    f"{FIRST} {CUT}{AFTER} I agree that any claim must be filed within six months.",
    f"{FIRST} {CUT}{AFTER} I waive my right to join a class action.",
    CUT.replace("would not be prohibited", "would be prohibited"),
    CUT.replace(" such as the U.S.", ", and I waive any right to recover money from it."),
    CUT.replace(" such as the U.S.", " but I agree to the Mutual Arbitration Agreement and give up my right to a jury trial."),
    CUT.replace("an administrative charge", "a charge, but I waive any damages from a charge"),
])
def test_anything_more_stops(text):
    assert answers.binding_sentences(text)
