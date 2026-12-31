"""Acciona: who may work at all, said before a plain question. The truth is Yes. Another one, about being a citizen, is still No."""
import pytest

from jobagent import config
from jobagent.apply import answers

ACCIONA = ("Only US Citizens or aliens who have a legal right to work in the U.S. are eligible for employment. Can you, upon employment, provide genuine documentation "
           "establishing your identity and eligibility to be legally employed in the United States?")


@pytest.fixture
def profile():
    p = config.profile()
    return {**p, "work_authorization": {**p["work_authorization"], "authorized_to_work_in_us": True, "us_citizen_or_permanent_resident": False}}


def clash(label, value, p):
    return answers._sensitive_conflict({"id": "a", "kind": "select", "label": label, "options": ["Yes", "No"], "required": True}, value, p)


def test_yes_is_the_truth(profile):
    assert clash(ACCIONA, "Yes", profile) is None and clash(ACCIONA, "No", profile)


@pytest.mark.parametrize("label", ["Are you a U.S. citizen? Only US citizens or aliens who have a legal right to work are eligible.", "Are you a US citizen or permanent resident?",
                                   "Are you a U.S. citizen or lawful permanent alien?"])
def test_a_question_about_citizenship_is_still_one(profile, label):
    assert clash(label, "Yes", profile)
