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
