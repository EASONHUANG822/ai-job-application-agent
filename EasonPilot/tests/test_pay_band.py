"""A list of pay ranges: the program does the sum, not the model. Made-up applicant and forms."""
import pytest

from jobagent import config
from jobagent.apply import answers

YEARLY = ["Select One", "Less than $30,000", "$30,000 - $39,999", "$40,000 - $49,999", "$50,000 - $59,999", "$60,000 - $79,999", "$80,000 - $89,999", "$90,000+"]
ASKS = "What is your desired Annual Base Salary?"


def pick(options, pay=None, label=ASKS, kind="select", own=None):
    p = {"defaults": {"salary_expectation": "Negotiable", "salary_if_number": own if own is not None else {"hour": 25, "year": 52000}}, **({"posted_pay": pay} if pay else {})}
    return answers.pay_band({"kind": kind, "label": label, "options": options}, p)


@pytest.mark.parametrize("pay, options, picked", [
    ({"amount": "27", "per": "hour"}, YEARLY, "$50,000 - $59,999"),
    ({"amount": "14", "per": "hour"}, YEARLY, "Less than $30,000"),
    ({"amount": "95000", "per": "year"}, YEARLY, "$90,000+"),
    ({"amount": "27", "per": "hour"}, ["$15 - $20", "$21 - $25", "$26 - $30", "Over $30"], None),   # by the hour under an annual question
    ({"amount": "27", "per": "hour"}, ["40k-50k", "50k-60k", "60k-70k"], "50k-60k"),
    ({"amount": "27", "per": "hour"}, ["$50,000 to $60,000 per year", "$60,000 to $70,000 per year", "More than $70,000"], "$50,000 to $60,000 per year"),
    (None, YEARLY, "$50,000 - $59,999"),                                                            # the applicant's own yearly figure
    ({"amount": "25", "per": "hour"}, ["$42,000 - $52,000", "$52,000 - $62,000"], None),            # on the line between two
    ({"amount": "24.03", "per": "hour"}, ["$40,000 - $49,982", "$49,983 - $60,000"], None),         # between two
    ({"amount": "27", "per": "hour"}, ["$4,000 - $4,999", "$5,000 - $5,999"], None),                # by the month
    ({"amount": "27", "per": "hour"}, ["$50,000", "$60,000"], None),                                # no ranges
    ({"amount": "27", "per": "hour"}, ["50,000 - 59,999 shares", "60,000 - 69,999 shares"], None),
])
def test_the_range_it_falls_in(pay, options, picked):
    assert pick(options, pay) == (picked or "")


def test_by_the_hour():
    bands = ["$15 - $20", "$21 - $25", "$26 - $30", "Over $30"]
    assert pick(bands, {"amount": "27", "per": "hour"}, "Desired hourly pay rate") == "$26 - $30"
    assert pick(bands, {"amount": "72800", "per": "year"}, "Pay expectations") == "Over $30"
    assert pick(YEARLY, {"amount": "27", "per": "hour"}, "Desired hourly pay") == ""


@pytest.mark.parametrize("label", ["What is your current annual salary?", "Annual salary at your most recent job", "Expected years of experience", "Desired monthly salary",
                                   "What is the minimum salary you would accept?", "How many people did you manage?", "Desired start date"])
def test_other_questions_stay_with_the_planner(label):
    assert pick(YEARLY, {"amount": "27", "per": "hour"}, label) == ""


def test_a_starting_salary_he_wants():
    bands = ["40,000 - 50,000", "50,000 - 60,000"]
    assert pick(bands, {"amount": "27", "per": "hour"}, "Desired Starting Salary") == "50,000 - 60,000" and pick(bands, label="Starting Salary") == ""


def test_a_box_to_type_in_is_another_matter():
    assert pick([], {"amount": "27", "per": "hour"}, kind="text") == ""
    assert pick(YEARLY, None, own={}) == ""


def test_it_is_the_answer(monkeypatch):
    p = {**config.profile(), "posted_pay": {"amount": "27", "per": "hour"}}
    it = answers._deterministic({"id": "a", "kind": "select", "label": ASKS, "options": YEARLY, "required": True, "value": "$80,000 - $89,999"}, p, None)
    assert it.value == "$50,000 - $59,999" and it.basis == "posting"
