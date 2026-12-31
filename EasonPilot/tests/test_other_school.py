"""Delek US: three answers the last check turned down. A small page of the same kind, a fictional applicant, no network."""
import copy
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config, resume
from jobagent.apply import adapters, answers, forms, resume_fill

DATA = {"education": [{"school": "State University", "degree": "M.S.", "level": "master", "field": "Business Analytics"},
                      {"school": "City College", "degree": "B.S.", "level": "bachelor", "field": "Mathematics"}]}


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def education(*rows, other="If Other School"):
    """Two entries, each with a school list and the box for a school it lacks; `rows`: (what is picked, what the box holds)."""
    return "".join(f"""<div role=group aria-labelledby=h{n}><h3 id=h{n}>Education {n}</h3><label for=s{n}>School</label><select id=s{n}><option></option>{''.join(f'<option {"selected" if o == school else ""}>{o}</option>' for o in ("State University", "Yo San University", "Other"))}</select>
        <label for=o{n}>{other}</label><input id=o{n} value="{said}"></div>""" for n, (school, said) in enumerate(rows, 1))


def name_it(page, monkeypatch, html):
    monkeypatch.setattr(resume, "structured", lambda kind: DATA)
    page.set_content(f"<form>{html}</form>")
    ctx = SimpleNamespace(row={"resume": "SDE"}, qa=[])
    done = adapters.name_unlisted_school(page, forms.snapshot(page), ctx)
    boxes = [page.locator(f"#o{n}").input_value() for n in (1, 2) if page.locator(f"#o{n}").count()]
    assert done == bool(ctx.qa)
    return boxes


@pytest.mark.parametrize("other", ["If Other School", "If other, enter School/Institution Name", "If you selected Other, please enter the school name.", "If your school is not listed, please enter it here"])
def test_a_school_the_list_lacks_is_named_in_its_box(page, monkeypatch, other):
    assert name_it(page, monkeypatch, education(("State University", ""), ("Other", ""), other=other)) == ["", "City College"]


@pytest.mark.parametrize("rows, want", [
    ((("Other", ""), ("State University", "")), ["City College", ""]),       # the site sorted them the other way round
    ((("Other", ""), ("Other", "")), ["State University", "City College"]),
    ((("State University", ""), ("Other", "N/A")), ["", "City College"]),
    ((("State University", ""), ("Other", "City College (CN)")), ["", "City College (CN)"]),   # said already
    ((("State University", ""), ("", "")), ["", ""]),                        # nothing picked there: no "Other"
    ((("State University", ""), ("Yo San University", "")), ["", ""])])      # another school: a mistake for the checks, not one to write over
def test_only_beside_other_and_only_the_school_that_is_missing(page, monkeypatch, rows, want):
    assert name_it(page, monkeypatch, education(*rows)) == want


def test_without_numbers_the_box_goes_with_the_list_above_it(page, monkeypatch):
    one = "<label for=s>School</label><select id=s><option>State University</option></select><label for=t>University</label><select id=t><option>Other</option></select>"
    assert name_it(page, monkeypatch, one + "<label for=o1>If other, name of school</label><input id=o1>") == ["City College"]
    for label in ("If other major, name it (school list)", "Other schools attended", "If other, name of your employer or school", "If High School is not listed, enter it"):
        assert name_it(page, monkeypatch, one + f"<label for=o1>{label}</label><input id=o1>") == [""], label


def test_the_street_alone_beside_an_apartment_box_whatever_remark_follows():
    p = copy.deepcopy(config.profile())
    p["contact"]["address"] |= {"line2": "Apt 4B"}
    f = lambda i, label: {"id": i, "kind": "text", "label": label, "value": ""}  # noqa: E731
    got = lambda *labels: [it.value for _, it in sorted(answers._own_address([f(str(i), x) for i, x in enumerate(labels)], p).items())]  # noqa: E731
    for first in ("Street Address Line 1: (No P.O. Box)", "Address Line 1 (no PO Boxes)", "Street Address (Do not use a P.O. Box)", "Address 1 - No P.O. Box addresses please", "Street Address Line 1 (not a post office box)"):
        assert got(first, "Street Address Line 2:") == ["123 Main St", "Apt 4B"], first
        assert got(first) == ["123 Main St, Apt 4B"], first
    assert got("P.O. Box") == [] and got("Street Address of your employer (no P.O. Box)") == []


@pytest.fixture
def analytics(monkeypatch):
    monkeypatch.setattr(config, "major_alternatives", lambda v: ["Business", "Finance"] if v in ("Business Analytics", "Business", "Finance") else [])
    return {"id": "m", "label": "Education 1 — Major", "kind": "combobox"}


@pytest.mark.parametrize("options, want", [
    (["Accounting", "Business/Managerial Economics", "Economics", "Finance"], "Finance"),      # Delek
    (["Business/Managerial Economics", "Business", "Finance"], "Business"),
    (["Business/Commerce, General", "Business/Managerial Economics", "Finance, General"], "Business/Commerce, General"),
    (["Business - Accounting", "Finance"], "Finance"), (["Business - Accounting", "Nursing"], "Business - Accounting"),
    (["Business/Managerial Economics", "Business Analytics", "Finance"], "Business Analytics")])
def test_plain_business_then_finance_then_a_neighbour(analytics, options, want):
    f = {**analytics, "options": options}
    assert resume_fill.resolve([f], {"education": [DATA["education"][0]]}) == {"m": want}
    assert forms.major_pick(f, "Business Analytics", options) == (True, want)


def test_managerial_economics_is_not_business(analytics):
    assert forms.major_pick(analytics, "Business Analytics", ["Business/Managerial Economics", "Nursing"]) == (True, None)
    assert not any(pick(["Business/Managerial Economics"]) for _, pick in forms._own_picks(analytics, "Business Analytics"))  # left by a draft: not kept
