"""QC: whose name, mail and phone a "Referral" section of a Paycor form asks for, however the employer words it. Fictional pages; nothing goes online."""
from types import SimpleNamespace

import pytest
from jobagent.apply.adapters import Blocked
from jobagent.apply.answers import of_a_reference
from jobagent.apply.ats_paycor import Paycor
from test_small_systems import PAYCOR_URL, _cell, _paycor, _section, at, page  # noqa: F401

OWN = ["First Name", "Email", "Address", "City"]


def read(page, *sections):  # noqa: F811
    """(the labels taken for somebody else's, the others between the applicant's own)"""
    snap = at(page, Paycor(), PAYCOR_URL, _paycor(_section("Personal Information", _cell("First Name", required=True), _cell("Email", "email", required=True)),
                                                  *[_section(t, *[x if x.startswith("<div") else _cell(x) for x in boxes]) for t, boxes in sections],
                                                  _section("Contact Information", _cell("Address"), _cell("City"))))
    people, labels = of_a_reference(snap.fields), [(f["id"], f["label"]) for f in snap.fields]
    assert [x for _, x in labels[:2] + labels[-2:]] == OWN and not people & {i for i, _ in labels[:2] + labels[-2:]}
    return [x for i, x in labels if i in people], [x for i, x in labels[2:-2] if i not in people]


@pytest.mark.parametrize("boxes", [["Employee's Name", "Email", "Phone"], ["Referrer’s Name", "Phone Number", "Relationship"], ["Contact Name", "Email"], ["Their Name", "Phone"],
                                   ["Full name of the employee who referred you", "Email"], ["Name and Phone Number", "Email"]])
def test_the_name_in_other_words(page, boxes):  # noqa: F811
    assert read(page, ("Employee Referral", boxes)) == ([f"Reference 1 — {x}" for x in boxes], [])


@pytest.mark.parametrize("asks", ["Who referred you?", "Referred By", "If yes, please provide their name"])
def test_the_question_keeps_its_words_and_the_rest_is_theirs(page, asks):  # noqa: F811
    assert read(page, ("Referral Details", [asks, "Email", "Phone"])) == (["Reference 1 — Email", "Reference 1 — Phone"], [asks])


@pytest.mark.parametrize("title, boxes", [("Referral Source", ["Referred By", "Website or company"]), ("Referral Source", ["Agency Name", "Other"]), ("Referral", ["Were you referred by an employee?"]),
                                          ("Personal Details", ["Referred By", "Phone"])])
def test_these_ask_for_nobody(page, title, boxes):  # noqa: F811
    assert read(page, (title, boxes)) == ([], boxes)


def test_numbers_beside_references_and_other_sections(page):  # noqa: F811
    two = ["First Name", "Phone"]
    theirs, rest = read(page, ("Referral Details", two), ("References", two * 2), ("Education", ["School Name", "City"]), ("Employment History", ["Employer Name", "Title"]))
    assert theirs == [f"Reference {n} — {x}" for n in (1, 2, 3) for x in two]
    assert rest == ["Education 1 — School Name", "Education 1 — City", "Work Experience 1 — Employer Name", "Work Experience 1 — Title"]


def test_a_required_one_is_his_to_fill(page):  # noqa: F811
    read(page, ("Referral Details", [_cell("Who referred you?"), _cell("Email", required=True)]))
    with pytest.raises(Blocked, match="推荐人"):
        Paycor().prepare(page, SimpleNamespace(profile={}, row={"company": "Acme"}))
