"""The pattern a page names for a phone number."""
import pytest

from playwright.sync_api import sync_playwright

from jobagent.apply import forms, runner

PAGE = """<form><div class="errorMessageContent" role="alert">%s</div>
<label for="h">Home Phone Number</label><input id="h" value="(314) 555-0100">
<label for="c">Cellular Number</label><input id="c" value="314.555.0100">
<label for="z">Work Phone Number</label><input id="z" value="555-0100">
<label for="k">Company registration number</label><input id="k" value="(314) 555-0100"></form>"""
HOLDS = "['h','c','z','k'].map((i) => document.getElementById(i).value)"


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


@pytest.mark.parametrize("error, now", [
    ("The value does not match the pattern 999-999-9999.", "314-555-0100"),
    ("Please enter in the format: xxx-xxx-xxxx", "314-555-0100"),
    ("Use (###) ###-####", "(314) 555-0100"),
    ("The value does not match the pattern 9999999999.", "3145550100"),
    ("Invalid phone", "3145550100"),
])
def test_the_number_is_written_as_the_page_asks(page, error, now):
    page.set_content(PAGE % error)
    snap = forms.snapshot(page)
    assert snap.errors
    assert runner._plain_phone(page, snap)
    assert page.evaluate(HOLDS) == [now, now, "555-0100", "(314) 555-0100"]


@pytest.mark.parametrize("error", ["The value does not match the pattern 99999.", "The value does not match the pattern 999-99-9999.", "This field is required."])
def test_another_pattern_leaves_the_phone_alone(page, error):
    page.set_content(PAGE % error)
    assert not runner._plain_phone(page, forms.snapshot(page))


PAY = """<form><div class="errorMessageContent" role="alert">The field "%s" contains an invalid value.</div>
<label for="s">What are your salary requirements?</label><input id="s" value="%s">
<label for="r">Salary range you were paid last</label><input id="r" value="Negotiable">
<label for="n">Preferred name</label><input id="n" value="Negotiable"></form>"""


@pytest.mark.parametrize("named, held, now", [
    ("What are your salary requirements?", "Negotiable", "25"),
    ("What are your salary requirements?", "$25 per hour", "25"),
    ("What are your salary requirements?", "about what others get", ""),  # not the applicant's own word: nobody guesses a figure for it
    ("Preferred name", "Negotiable", "")])
def test_a_pay_box_that_takes_a_number_only(page, named, held, now):
    """Lockton: "Negotiable" was typed three times, and the job failed."""
    from types import SimpleNamespace
    page.set_content(PAY % (named, held))
    said = [{"label": "What are your salary requirements?", "value": held, "nth": 0}, {"label": "Preferred name", "value": "Negotiable", "nth": 0}]
    ctx = SimpleNamespace(profile={"defaults": {"salary_expectation": "Negotiable", "salary_if_number": {"hour": 25, "year": 52000}}}, qa=[dict(q) for q in said], seen=[dict(q) for q in said])
    changed = runner._plain_pay(page, forms.snapshot(page), ctx)
    holds = page.evaluate("['s','r','n'].map((i) => document.getElementById(i).value)")
    if named == "Preferred name":
        assert holds[0] == held and holds[1] == "Negotiable"
        return
    assert changed is bool(now) and holds == [now or held, "Negotiable", "Negotiable"]
    assert [q["value"] for q in ctx.qa] == [q["value"] for q in ctx.seen] == [now or held, "Negotiable"]
