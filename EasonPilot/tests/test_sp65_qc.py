"""QC of batch 56: "Unlisted High School" is for a high school only. The local Workday page of test_sp62_qc.py, a fictional applicant."""
import pytest

from jobagent import config, resume
from jobagent.apply import forms
from test_reuse import browser  # noqa: F401
from test_sp62_qc import OTHERS, leave_out, quick, stays  # noqa: F401

HIGH = ["Unlisted High School", "Other High School", "High School Not Listed", "Other - High School (Not Listed)", "Not Listed High School"]


@pytest.mark.parametrize("extra", [["Unlisted High School"], ["Not Listed - High School"], ["Other High School", "Unlisted High School", "Westville High School"]])
def test_an_entry_for_high_schools_only_keeps_no_university(leave_out, quick, extra):  # noqa: F811
    n, page, ctx = leave_out([*OTHERS, *extra])
    assert n == 2 and ctx.unlisted == {"Harbor University"} and page.locator("#rows h4").all_inner_texts() == ["Education 1"]


@pytest.mark.parametrize("extra", ["High School / Other", "High School or Other", "High School, Other", "Other - High School/College", "High School or Equivalent - Other", "Other (not high school)",
                                   "Unlisted High Schools and Colleges", "Other High School, College or University", "Unlisted School"])
def test_one_for_universities_too_still_keeps_it(leave_out, quick, extra):  # noqa: F811
    assert stays(leave_out([*OTHERS, "Unlisted High School", extra]))


def test_a_high_school_on_the_resume_still_keeps_it(leave_out, quick, monkeypatch):  # noqa: F811
    school = "Harbor University High School"
    monkeypatch.setattr(config, "profile", lambda: {"education": [{"school": "State University"}, {"school": school}]})
    monkeypatch.setattr(resume, "structured", lambda kind: {"education": [{"school": "State University"}, {"school": school}], "experience": []})
    monkeypatch.setattr("test_sp62_qc.SAID", f"Education 2 — School or University：选不中 '{school}'（看到的选项：无）")
    assert stays(leave_out([*OTHERS, "Unlisted High School"]))


@pytest.mark.parametrize("listed", [[h] for h in HIGH] + [HIGH])
def test_no_university_gets_it(leave_out, quick, listed):  # noqa: F811
    """Alone it is even chosen by the site itself, and has to be taken out again."""
    _, page, _ = leave_out(["State University"], dead=1)  # only for the page
    page.evaluate("(l) => { MODE.dead = 0; LIST.push(...l); }", listed)
    f = next(x for x in forms.snapshot(page).fields if x["label"].startswith("Education 2 — School"))
    assert forms._fill_prompt(page, {**f, "school_country": "China"}, "Harbor University") and page.locator("#rows .pills").nth(1).inner_text().strip() == ""
    page.evaluate("LIST.push('Other')")
    assert forms._fill_prompt(page, {**f, "school_country": "China"}, "Harbor University") is None and page.locator("#rows .pills").nth(1).inner_text().strip() == "Other"
