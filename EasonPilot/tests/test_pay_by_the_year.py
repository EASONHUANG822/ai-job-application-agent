"""A pay box beside a list that says for how long: "32" next to "Annual". Made-up applicant and forms."""
import pytest

from jobagent.apply import answers


def figure(period, pay="27", label="Desired Pay Rate: Required", name="Frequency:", between=("Currency:",), posted=True, kind="combobox", seen=False, own=None):
    fields = [{"id": "p", "kind": "number", "label": label}, *({"id": f"c{i}", "kind": "combobox", "label": x} for i, x in enumerate(between)),
              {"id": "q", "kind": kind, "label": name, **({"value": period} if seen else {})}]
    out = answers.Plan(items=[answers.Item(fields[0], pay, "fact")] + ([] if seen else [answers.Item(fields[-1], period, "fact")]))
    profile = {"defaults": {"salary_expectation": "Negotiable", "salary_if_number": own or {"hour": 25, "year": 52000}}, **({"posted_pay": {"amount": "27", "per": "hour"}} if posted else {})}
    answers._pay_by_the_year(out, fields, profile)
    return out.items[0].value


@pytest.mark.parametrize("period", ["Annual", "Yearly", "per year", "Annually"])
def test_the_figure_goes_with_the_period(period):
    assert figure(period) == "56160" and figure(period, pay="27.00", between=()) == "56160" and figure(period, seen=True) == "56160"


def test_the_applicant_s_own_figures():
    assert figure("Annual", pay="25", posted=False) == "52000"


@pytest.mark.parametrize("kw", [
    {"period": "Hourly"}, {"period": "Monthly"}, {"period": "Annual bonus"}, {"period": ""},
    {"period": "Annual", "pay": "56160"}, {"period": "Annual", "pay": "30"}, {"period": "Annual", "pay": "Negotiable"},          # the right one, another one, a word
    {"period": "Annual", "label": "Desired hourly pay"}, {"period": "Annual", "label": "Current pay rate"}, {"period": "Annual", "label": "Hours you can work"},
    {"period": "Annual", "name": "Review frequency of reports"}, {"period": "Annual", "kind": "text"}, {"period": "Annual", "between": ("Current salary",)},
])
def test_everything_else_stays(kw):
    assert figure(**kw) == kw.get("pay", "27")
