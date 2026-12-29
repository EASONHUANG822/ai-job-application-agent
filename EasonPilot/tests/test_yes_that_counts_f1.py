"""A "Yes" of the list that counts the applicant's own status as needing sponsorship. Fictional applicant."""
import copy

import pytest

from jobagent import config
from jobagent.apply.answers import _sensitive_conflict

ASKED = "Will you now or in the future require sponsorship or a visa transfer for employment visa status (ie: H-1B visa)?"
YES = "Yes, I require sponsorship or a visa transfer (eg: J-1, F-1 CPT/OPT, H-1B, TN, etc.)"
NO = "No, I can work for any US employer without sponsorship (eg: US citizen, permanent resident, EAD, etc.)"


def field(*options, label=ASKED, **more):
    return {"label": label, "kind": "combobox", "options": list(options), "required": True, "value": "", **more}


@pytest.fixture
def p():
    out = copy.deepcopy(config.profile())
    out["work_authorization"] |= {"requires_sponsorship_now_or_future": False, "requires_sponsorship_now": False, "requires_sponsorship_undated": False,
                                  "cpt_counts_when_named": True, "f1_counts_when_named": True, "ask_future_sponsorship": False,
                                  "us_citizen_or_permanent_resident": False, "authorized_for_any_employer": False, "holds_work_permit": False}
    return out


def test_the_yes_that_names_f1_and_cpt_is_the_answer(p):
    f = field(NO, YES)
    assert _sensitive_conflict(f, YES, p) is None and _sensitive_conflict(f, [YES], p) is None
    assert _sensitive_conflict(f, NO, p)


def test_only_with_the_applicants_setting(p):
    p["work_authorization"] |= {"cpt_counts_when_named": False, "f1_counts_when_named": False}
    assert _sensitive_conflict(field(NO, YES), YES, p) and _sensitive_conflict(field(NO, YES), "No", p) is None


@pytest.mark.parametrize("options", [
    ("Yes", "No"),
    ("Yes, I will require sponsorship (eg: H-1B, TN)", "No"),                                   # his status isn't in it
    ("Yes, I require sponsorship after my F-1 OPT ends", "No"),  # about later
    ("Yes, I will require sponsorship in the future (I am on F-1 OPT)", "No"),
    ("Yes, I require sponsorship (eg: F-1, H-1B)", "No, I am on F-1 OPT"),                       # both name it: open
    ("Yes, I currently hold an F-1 OPT", "Yes, I hold an H-1B that needs sponsorship", "No"),    # what he holds
    ("Yes, I'm on CPT/OPT", "No"),
])
def test_everything_else_is_judged_as_before(p, options):
    assert _sensitive_conflict(field(*options), options[0], p) and _sensitive_conflict(field(*options), "No", p) is None


def test_small_print_that_takes_f1_out_again(p):
    f = field(NO, YES, note="F-1 students on OPT or CPT do not need sponsorship.")
    assert _sensitive_conflict(f, YES, p)
    assert _sensitive_conflict(field(NO, YES, note="Your answer doesn't affect your application."), YES, p) is None


def test_a_question_the_other_way_round_is_left_alone(p):
    f = field("Yes, I can (F-1 CPT/OPT included)", "No, I require sponsorship", label="Can you work in the U.S. without sponsorship now or in the future?")
    before = _sensitive_conflict(f, "Yes, I can (F-1 CPT/OPT included)", p)
    assert _sensitive_conflict({**f, "options": []}, "Yes, I can (F-1 CPT/OPT included)", p) == before
