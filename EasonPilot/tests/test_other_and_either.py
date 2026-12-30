"""An option that only names a permit: for whom "Other" is meant (Dow), one of two things (Plante Moran).. Fictional applicant."""
import copy

import pytest

from jobagent import config
from jobagent.apply.answers import _claims_permit, _sensitive_conflict

DOW = "Please select which of the following statuses applies to you:"
OTHER = ("OTHER (NOTE: Individuals holding status such as F, J, L, H, O, TN or working with an Employment Authorization Document (EAD) Card should answer “Other” "
         "unless you have been granted refugee status or asylum by the U.S. government.)")
CITIZEN = "Citizen or National of the United States"
GREEN = "United States Permanent Resident (i.e. green card holders and conditional residents with green cards that expire in two years. Having a pending application for permanent resident/green card status requires an answer of “Other”)"
PLANTE = "Will you now or in the future require sponsorship for an immigration-related employment visa (H1B, TN, CPT, OPT) or job portability (when I-140 has been pending for more than 180 days)?"
YES = "Yes – I currently have a work visa or will require employer sponsorship to obtain a work visa in the future."
NO = "No – I am authorized to work in the U.S. without employer sponsorship now and in the future."


def field(label, *options):
    return {"label": label, "kind": "combobox", "options": ["Select One", *options], "required": True, "value": ""}


@pytest.fixture
def p():
    out = copy.deepcopy(config.profile())
    out["work_authorization"] |= {"requires_sponsorship_now_or_future": False, "requires_sponsorship_now": False, "requires_sponsorship_undated": False,
                                  "cpt_counts_when_named": True, "f1_counts_when_named": True, "ask_future_sponsorship": False,
                                  "us_citizen_or_permanent_resident": False, "authorized_for_any_employer": False, "holds_work_permit": False}
    return out


def test_other_is_where_an_f1_student_belongs(p):
    f = field(DOW, CITIZEN, GREEN, OTHER)
    assert _sensitive_conflict(f, OTHER, p) is None and _sensitive_conflict(f, [OTHER], p) is None
    assert _sensitive_conflict(f, GREEN, p)


def test_the_yes_that_says_either_goes_with_the_question_that_names_cpt(p):
    f = field(PLANTE, YES, NO)
    assert _sensitive_conflict(f, YES, p) is None
    assert _sensitive_conflict(f, NO, p)


def test_where_the_question_names_no_cpt_it_is_still_a_contradiction(p):
    label = "Will you now or in the future require sponsorship for an employment visa (H-1B, TN)?"
    assert _sensitive_conflict(field(label, YES, NO), YES, p) and _sensitive_conflict(field(label, YES, NO), NO, p) is None
    p["work_authorization"] |= {"cpt_counts_when_named": False, "f1_counts_when_named": False}
    assert _sensitive_conflict(field(PLANTE, YES, NO), YES, p)


@pytest.mark.parametrize("v", [
    "I have an active temporary work permit.",
    "Other: I hold an Employment Authorization Document (EAD)",
    "Other. Individuals holding status such as H, L or O with a work visa",                      # not his
    "OTHER (NOTE: Individuals holding status such as F, J should answer “Citizen”; I have an Employment Authorization Document)",
    "I have a work visa",
    "Yes, I have a work visa and will require sponsorship",
])
def test_everything_else_claims_one_as_before(v):
    assert _claims_permit(DOW, v)


@pytest.mark.parametrize("v", ["Yes, I have a work visa and will require sponsorship", "Yes, I hold a work permit or a green card", "Yes, I have a work visa or will not require sponsorship",
                               "I have a work visa, or will require training"])
def test_under_a_sponsorship_question_too(v):
    assert _claims_permit(PLANTE, v)


def test_the_either_or_counts_under_a_sponsorship_question_only():
    assert not _claims_permit(PLANTE, YES) and _claims_permit(DOW, YES)
