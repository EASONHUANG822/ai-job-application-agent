"""What stands behind the agencies' names is read."""
import pytest

from jobagent import config
from jobagent.apply import answers

SAYS = ("I further understand that in consenting to the terms of the said mandatory arbitration agreement, I would not be prohibited from filing an administrative charge with any "
        "federal, state or local administrative agency")
NAMES = " such as the U.S. Department of Labor (‘DOL’), the National Labor Relations Board (“NLRB”), or the Equal Employment Opportunity Commission (“EEOC”)"
MORE = [", and I waive any money such an agency wins for me", ", but I agree to the Mutual Arbitration Agreement", ", and I agree to pay half of the arbitrator's fees", ", provided I do so within 90 days",
        ", and agree not to work for a competitor", " but may not join a class action", ", although I give up any right to a jury trial", ", and I will keep the charge confidential"]


@pytest.fixture(autouse=True)
def yes(monkeypatch):
    profile = {"name": {"first": "Alex", "last": "Rivera"}, "agreements": {"arbitration": True, "sign_later_if_hired": True}}
    monkeypatch.setattr(config, "profile", lambda: profile)
    return profile


def _both(text):
    box = {"id": "a", "label": "I agree", "kind": "checkbox_single", "terms": text}
    return bool(answers.binding_sentences(text)), bool(answers.binds(box, True, "Acme"))


@pytest.mark.parametrize("more", MORE)
@pytest.mark.parametrize("names", ["", NAMES, NAMES.replace("U.S. ", ""), NAMES.replace("U.S.", "US")])
def test_a_promise_behind_it_stops(names, more):
    text = SAYS + names + more + "."
    assert not answers.settled(text) and _both(text) == (True, True)


@pytest.mark.parametrize("names", ["", NAMES, NAMES.replace("U.S. ", "")])
def test_only_the_names_go_through(names):
    assert answers.settled(SAYS + names + ".") and _both(SAYS + names + ".") == (False, False)


def test_an_agreement_accepted_now_stops_all_the_same():
    assert _both(f"I consent to the terms of the Company's mandatory arbitration agreement. {SAYS}{NAMES}.") == (True, True)


def test_nothing_new_without_his_yes(yes):
    yes["agreements"]["arbitration"] = False
    assert not answers._KEEPS_HIS_CHARGES.match("I agree to arbitration.") and not answers.settled(SAYS + ".")
