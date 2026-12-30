"""A job title in a box too short for it."""
import pytest
from test_site_forms import browser, site  # noqa: F401

from jobagent.apply import answers, forms, resume_fill
from jobagent.resume import job_title

JOBS = {"experience": [{"company": "Acme Holdings", "title": "Investment Assistant Intern", "start": "2024-06", "end": "2024-09", "bullets": []}], "education": []}


@pytest.mark.parametrize("title, most, want", [
    ("Investment Assistant Intern", 25, "Investment Asst. Intern"),
    ("Investment Assistant Intern", 27, "Investment Assistant Intern"),
    ("Investment Assistant Intern", None, "Investment Assistant Intern"),
    ("Business Development and Technology Assistant", 40, "Business Dev. and Technology Asst."),
    ("Investment Assistant Intern", 20, "Investment Assistant Intern"),  # nothing true fits: the last check sees it cut off
    ("Intern", 25, "Intern"), ("", 25, "")])
def test_the_usual_short_forms_and_no_more_than_needed(title, most, want):
    assert job_title({"title": title}, most) == want


@pytest.mark.parametrize("size, want", [(25, "Investment Asst. Intern"), (40, "Investment Assistant Intern")])
def test_the_box_gets_a_whole_title(site, monkeypatch, size, want):  # noqa: F811
    page = site(f"""<form><h3>Work Experience 1</h3><div><label for="c">Company</label><input id="c" value="Acme Holdings"></div>
      <div><label for="t">Job Title</label><input id="t" maxlength="{size}"></div><div><label for="p">Phone</label><input id="p" maxlength="20"></div></form>""")
    fields = {f["label"].split(" — ")[-1]: f for f in forms.snapshot(page).fields}
    assert fields["Job Title"].get("maxlength") == size and not fields["Phone"].get("maxlength")
    monkeypatch.setattr(answers, "structured_resume", lambda kind: JOBS)
    box = {**fields["Job Title"], "label": "Work Experience 1 — Job Title"}
    company = {**fields["Company"], "label": "Work Experience 1 — Company"}
    assert answers._experience_by_company([company, box], {"resume": "X"})[box["id"]].value == want
    assert resume_fill._work_value(box, "job title", JOBS["experience"][0]) == want
    assert forms.fill_field(page, box, want, lambda v: None) is None and page.input_value("#t") == want
