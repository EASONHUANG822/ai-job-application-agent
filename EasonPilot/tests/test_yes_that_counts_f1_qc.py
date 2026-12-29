"""Where a "Yes" only tells that somebody on F-1 will need sponsorship later, the answer stays No."""
import pytest

from jobagent.apply.answers import _sensitive_conflict
from test_yes_that_counts_f1 import field, p  # noqa: F401


@pytest.mark.parametrize("yes", [
    "Yes, I will require sponsorship (I am currently on F-1 OPT and will need an H-1B later)",
    "Yes, I will require H-1B sponsorship (currently on F-1 OPT/CPT)",
    "Yes, I will need sponsorship to transfer from F-1 to H-1B",
    "Yes, I will need sponsorship to move on from F-1 (e.g., H-1B, TN)",
    "Yes, I will need sponsorship to continue working beyond my F-1 OPT",
    "Yes, I will require sponsorship later (F-1 CPT/OPT, H-1B)",
    "Yes, I will require sponsorship (e.g., H-1B at the end of F-1 OPT)",
    "Yes, I will require sponsorship (F-1 OPT/CPT does not count as sponsorship)",
    "Yes, I require sponsorship (F-1 to H-1B change of status)",
])
def test_a_yes_about_what_comes_after_f1(p, yes):  # noqa: F811
    assert _sensitive_conflict(field(yes, "No"), yes, p) and _sensitive_conflict(field(yes, "No"), "No", p) is None


@pytest.mark.parametrize("yes", [
    "Yes, I require sponsorship (F-1, H-1B)", "Yes, I need visa sponsorship, e.g. F-1 CPT/OPT, H-1B", "Yes - I will require sponsorship (H1-B, F1 OPT/CPT, TN)",
    "Yes, I require sponsorship (for example: H-1B, L-1A, O-1, F-1 with CPT or OPT STEM extension)"])
def test_a_yes_that_lists_f1_among_the_others(p, yes):  # noqa: F811
    assert _sensitive_conflict(field(yes, "No"), yes, p) is None and _sensitive_conflict(field(yes, "No"), "No", p)
