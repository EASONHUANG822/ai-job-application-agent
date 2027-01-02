"""Dates of certificates and licences are never those of the schools. Made-up applicant and forms."""
from pathlib import Path

import pytest

from jobagent import config
from jobagent.apply import answers
from test_reuse import LLM, ROW, _own_cache  # noqa: F401

MONTHS, YEARS = ["Month", "Jun", "Dec"], ["Year", "2026", "2027"]


def page(*labels, **kw):
    return [{"id": str(i), "label": x, "kind": {"Month": "select", "Year": "select"}.get(x.rsplit(" — ")[-1], "text"), "value": "", "nth": 0,
             **({"options": MONTHS if x.endswith("Month") else YEARS} if x.rsplit(" — ")[-1] in ("Month", "Year") else {}), **kw.get(x, {})} for i, x in enumerate(labels)]


def caught(*labels, **kw):
    fields = page(*labels, **kw)
    got = answers.of_a_certificate(fields)
    return [f["label"] for f in fields if f["id"] in got]


@pytest.mark.parametrize("label", [
    "Certification 1 — Issue Date — Month", "Certification 2 — Expiration Date — Year", "License 1 — Date", "Certifications and Licenses 1 — Date Issued — Year", "Certification Expiration Date",
    "Professional License Expiration Date", "License Issue Date", "Driver's License Expiration Date", "Date Certificate Received", "Certificate Obtained Year"])
def test_its_own_words_say_so(label):
    assert caught("First Name", label) == [label]


def test_bare_lists_go_by_what_stands_above_them():
    assert caught("Certification", "Issuing Organization", "Number/ID", "Month", "Year", "Month", "Year") == ["Month", "Year", "Month", "Year"]
    assert caught("License", "License Number", "State", "Issue Date", "Expiration Date", "Start Date") == ["Issue Date", "Expiration Date"]
    assert caught("Degree", "Month", "Year", "Certification Name", "Date", "Employer", "Month") == ["Date"]


@pytest.mark.parametrize("labels", [
    ("Education 1 — Degree/Certificate Completion Date",), ("Degree/Certificate Completion Date",),  # An employer: the school's
    ("Education 1 — Graduation Date — Month", "Education 1 — Graduation Date — Year"), ("Graduate Certificate Completion Date",),
    ("Institution", "Program", "Month", "Year"), ("Work Experience 1 — Start Date — Month",), ("Date Available to Work — Month",),
    ("I certify that the above is true", "Signature", "Date"), ("Certification Date",), ("Signature", "Certification Date"),  # today's
    ("Passport Number", "Expiration Date"), ("Expiration Date",), ("Certification", "Employer", "Month"), ("Certification", "Date of Birth"), ("When does your license expire?",)])
def test_other_dates_are_asked_as_before(labels):
    assert not caught(*labels)


def test_a_box_for_a_list_of_certificates_is_no_row_of_one():
    assert not caught("Certifications", "Month", "Year", Certifications={"kind": "textarea"})


def planned(fields, monkeypatch, rules=(), **resume):
    monkeypatch.setattr(answers, "extra_answers", lambda: list(rules))
    monkeypatch.setattr(answers, "structured_resume", lambda kind: {"education": [], "experience": [], **resume})
    llm = LLM(**{f["label"]: "Dec" if f["label"].endswith("Month") else "2027" for f in fields})
    return answers.plan(fields, llm, config.profile(), ROW, config.ROOT / Path("materials/Resume_Alex_Rivera_SDE.docx"), {}), llm


ISSUED = ("Certification 1 — Issue Date — Month", "Certification 1 — Issue Date — Year")


def test_it_stays_empty(monkeypatch):
    out, llm = planned(page(*ISSUED), monkeypatch)
    assert not out.items and not out.unknown and not llm.labels, "nobody is asked for it"


def test_a_required_one_is_the_person_s(monkeypatch):
    out, _ = planned(page(*ISSUED, **{ISSUED[0]: {"required": True}}), monkeypatch)
    assert not out.items and len(out.unknown) == 1 and "资料里没有" in out.unknown[0]


def test_his_own_entry_or_a_certificate_on_the_resume_goes_first(monkeypatch):
    out, _ = planned(page(*ISSUED), monkeypatch, rules=[("issue date", "Dec 2027")])
    assert [it.value for it in out.items] == ["Dec", "2027"]
    out, _ = planned(page(*ISSUED), monkeypatch, certifications=[{"name": "CFA Level I", "date": "2027-12"}])
    assert [it.value for it in out.items] == ["Dec", "2027"]


def test_the_schools_keep_theirs(monkeypatch):
    out, _ = planned(page("Education 1 — Graduation Date — Month", "Education 1 — Graduation Date — Year"), monkeypatch)
    assert [it.value for it in out.items] == ["Dec", "2027"]
