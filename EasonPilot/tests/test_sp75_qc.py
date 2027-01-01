"""Batch 69 (Sandisk on Avature), seen by somebody who did not write it. Fictional applicant, made-up pages, no network."""
import pytest

from jobagent.apply import forms, resume_fill
from jobagent.apply.answers import _sensitive_conflict
from test_reuse import browser  # noqa: F401


@pytest.mark.parametrize("label", [
    "Do you have the legal right to work in the U.S.? Are you party to any agreement that restricts your right to work for Acme?",
    "Are you party to any agreement that restricts your right to work for Acme, and do you have the legal right to work in the United States?",
    "I have an employment agreement elsewhere, I have the legal right to work in the U.S. and no contract limits my right to work for Acme.",
    "Are there any agreements, visa conditions or other restrictions that limit your right to work for Acme?",
    "Is there any contract or immigration status that would restrict your right to work for Acme?",
    "Please confirm you have the right to work for Acme. (Employment contracts limit your right to work for others.)"])
def test_the_right_to_work_is_still_compared_beside_a_contract(label):
    assert _sensitive_conflict({"label": label}, "No") and _sensitive_conflict({"label": label}, "Yes") is None


def test_a_contract_alone_is_none_of_its_business():
    label = "Are you party to any agreement that restricts your right to work for Acme?"
    assert _sensitive_conflict({"label": label}, "No") is None


@pytest.mark.parametrize("mark, options", [
    ("2.9", ["Not less than 3.0", "Other"]), ("2.9", ["No less than 3.0", "N/A"]), ("3.82", ["I do not have a GPA of 3.0 or above", "Prefer not to say"]),
    ("3.82", ["I don't have 3.0 or above", "Not applicable"])])
def test_a_range_the_other_way_round_is_not_picked(mark, options):
    assert resume_fill.gpa_range(mark, options) is None


@pytest.mark.parametrize("mark, options, want", [
    ("3.0", ["Below 3.0", "3.0+", "Not applicable"], "3.0+"), ("3.82", ["3.5-3.89", "3.9-4.0"], "3.9-4.0"), ("3.0", ["3.0 or below", "Above 3.0"], "3.0 or below"),
    ("3.82", ["3.0 and above", "3.5 and above"], None), ("3.0", ["2.5-3.0", "3.0-3.5"], None), ("3.82", ["3.5-3.9", "4.0"], None)])
def test_never_a_higher_range(mark, options, want):
    assert resume_fill.gpa_range(mark, options) == want


def entry(label, options, **more):
    return [{"id": "s", "kind": "text", "label": "Institution" if label == "GPA" else "Job Title", "value": "", "nth": 0},
            {"id": "x", "kind": "combobox", "label": label, "value": "", "options": options, "required": True, "nth": 0, **more}]


def test_a_list_read_in_part_is_searched():
    data = {"experience": [{"company": "Robo Inc", "title": "Intern", "start": "2026-04", "end": "2026-07"}], "education": [{"school": "Riverton University", "gpa": "3.82/4.00"}]}
    firms, marks = ["Other", *(f"Firm {n}" for n in range(119))], [f"{n / 100:.2f}" for n in range(120)]
    assert resume_fill.resolve(entry("Company", firms, option_count=120), data)["x"] == "Robo Inc"
    assert resume_fill.resolve(entry("Company", firms[:60], option_count=60), data)["x"] == "Other"
    assert resume_fill.resolve(entry("GPA", marks, editable=True, option_count=120), data)["x"] == "3.82"


TOLD = "<div class='fieldSpec TextField'><div class='description WizardFieldDescription'>%s</div></div>"
BOX = "<div class='fieldSpec fieldSpec--label--hidden RadioButtonListFormField'>%s</div>"
TWO = "<div><input type=radio name=q id=a><label for=a>Yes</label></div><div><input type=radio name=q id=b><label for=b>No</label></div>"
BARE = f"<fieldset><legend> *</legend><div role=radiogroup>{TWO}</div></fieldset>"


@pytest.mark.parametrize("above, inside, want", [
    ("About the answer above: tell us more at the end.", f"<div><span class=title>Do you smoke?</span></div><div><div role=radiogroup>{TWO}</div></div>", "Do you smoke?"),
    ("About the answer above: tell us more at the end.", f"<fieldset aria-labelledby=n><div role=radiogroup>{TWO}</div></fieldset><span id=n style='position:absolute;left:-999px'>Do you smoke?</span>", "Do you smoke?"),
    ("I have read the Privacy Notice.", BARE, "I have read the Privacy Notice."), ("Please choose one.", BARE, "")])
def test_the_block_above_only_where_there_is_no_title_at_all(browser, above, inside, want):  # noqa: F811
    page = browser.new_page()
    page.set_content(f"<form><h2>Step</h2>{TOLD % above}{BOX % inside}<button type=submit>Next</button></form>")
    got = [f["label"] for f in forms.snapshot(page, None).fields if f["kind"] == "radio"]
    page.close()
    assert got == [want]
