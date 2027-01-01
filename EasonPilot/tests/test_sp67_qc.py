"""QC of batch 58: a list of majors with the site's own code in front. Fictional applicant, pages built here."""
from types import SimpleNamespace

import pytest
from test_apply_logic import analytics_profile  # noqa: F401
from test_major_not_listed import MATH, ROW, _choose, _mathematics, box  # noqa: F401
from test_reuse import browser  # noqa: F401

from jobagent.apply import audit, forms

JEFFERSON = ["FINANCE - Finance", "APPLDMATH - Applied Mathematics", "MATHCOMP - Mathematics & Computers", "MATHECON - Mathematics & Economics", "MATHEMATIC - Mathematics", "MATHPROG - Math Programming"]
ANOTHER = ["MATHCOMP - Mathematics & Computers", "MATHECON - Mathematics & Economics", "MATHPROG - Math Programming", "MATHED - Math Ed.", "MATHTCH - Mathematics (Teaching)", "FINMATH - Financial Mathematics",
           "APPMATH - Applied Mathematics - Actuarial", "AMS - Applied Mathematics and Statistics", "STEM - Statistics and Applied Mathematics", "MBA - Mathematics", "PHD - Applied Mathematics", "MATH - Mathematics / Physics"]


@pytest.fixture(autouse=True, params=[(), ("Mathematics", "Applied Mathematics", "Mathematics and Statistics")], ids=["", "names"])
def names(request, _mathematics):  # noqa: F811
    """With and without other names of the major in the profile."""
    if request.param:
        _mathematics["education"][1]["field_alternatives"] = list(request.param)
    return request.param


@pytest.mark.parametrize("prompt", [True, False])
@pytest.mark.parametrize("value, offered, want", [
    (MATH, JEFFERSON, "MATHEMATIC - Mathematics"), (MATH, [o for o in JEFFERSON if "MATHEMATIC" not in o], "APPLDMATH - Applied Mathematics"), (MATH, ANOTHER, None),
    (MATH, ["MATHECON - Mathematics & Economics"], None), ("Business Analytics", JEFFERSON, "FINANCE - Finance")])
def test_the_list_of_jefferson_health(browser, value, offered, want, prompt):  # noqa: F811
    assert _choose(browser, offered, value, prompt=prompt) == want


@pytest.mark.parametrize("option", ANOTHER)
def test_a_subject_beside_it_is_still_seen(analytics_profile, names, option):  # noqa: F811
    assert forms.major_pick(box(""), MATH, [option])[1] is None and forms.other_subject(MATH, option)
    found = audit.major_problems([box(option)], analytics_profile)
    if names and "Statistics" in option:  # the check lets "Applied Mathematics and Statistics" stand for one who goes by "Mathematics and Statistics", code or not
        assert found == audit.major_problems([box(option.split(" - ", 1)[1])], analytics_profile) == []
    else:
        assert found and found[0].fix == MATH


@pytest.mark.parametrize("option", ["APPLDMATH - Applied Mathematics", "MATHEMATIC - Mathematics", "MATHSCI - Mathematical Sciences", "STAT - Mathematics and Statistics", "FINANCE - Finance"])
def test_the_applicant_s_own_passes_the_rule(analytics_profile, names, option):  # noqa: F811
    """What goes without the code goes with it."""
    fine = names or "Statistics" not in option
    assert [audit.major_problems([box(o)], analytics_profile) == [] for o in (option, option.split(" - ")[1])] == [bool(fine)] * 2


@pytest.mark.parametrize("fix", [MATH, "Applied Mathematics"])
def test_and_the_judge_s_word_against_it_does_not_count(analytics_profile, fix):  # noqa: F811
    shown = "APPLDMATH - Applied Mathematics"
    llm = SimpleNamespace(json_chat=lambda *a, **k: {"ok": False, "problems": [{"item": None, "field": "Field of Study", "shown": shown, "expected": fix, "fix": fix}]})
    assert audit.judge(llm, forms.config.profile(), ROW, [], "Review", [], [box(shown)]) == []


def test_nor_against_the_other_one(analytics_profile):  # noqa: F811
    shown = "MATHEMATIC - Mathematics"
    llm = SimpleNamespace(json_chat=lambda *a, **k: {"ok": False, "problems": [{"item": None, "field": "Field of Study", "shown": shown, "expected": MATH, "fix": MATH}]})
    assert audit.judge(llm, forms.config.profile(), ROW, [], "Review", [], [{**box(shown), "options": JEFFERSON}]) == []


@pytest.mark.parametrize("options", [["APPLSCI - Applied Science"], ["GENSTUD - General Studies"], ["SCIENCE - Science", "APPLSCI - Applied Sciences"], ["APPLPHYS - Applied Physics", "APPLMGMT - Applied Management"]])
def test_no_looser_hit_gets_through(analytics_profile, options):  # noqa: F811
    own, picked = forms.major_pick(box(""), MATH, options)
    assert picked is None and (own or forms.best_option(MATH, options) is None)


@pytest.mark.parametrize("options, want", [(JEFFERSON, "MATHEMATIC - Mathematics"), (JEFFERSON[1:4], "APPLDMATH - Applied Mathematics"), (ANOTHER[:3], None)])
def test_the_resume_s_own_rule_reads_such_a_list_too(names, options, want):
    from jobagent.apply import resume_fill
    got = resume_fill._edu_value(box("") | {"options": options}, "discipline", {"field": MATH, "level": "bachelor"})
    assert got == want or want is None and got in (None, MATH)
