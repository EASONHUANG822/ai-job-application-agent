"""The browser's own time box takes "08:00", never "8:00 AM"."""
import pytest

from jobagent.apply import forms
from test_reuse import browser  # noqa: F401 - fixture


@pytest.mark.parametrize("said, want", [("8:00 AM", "08:00"), ("8 PM", "20:00"), ("12:30 p.m.", "12:30"), ("12 am", "00:00"), ("08:00", None),
                                        ("13:00 PM", None), ("8:00 AM - 5:00 PM", None), ("Flexible", None), ("", None)])
def test_a_time_with_am_or_pm(said, want):
    assert forms.clock(said) == want


def test_only_a_time_box_gets_the_other_way_of_writing_it(browser):  # noqa: F811
    page = browser.new_page()
    page.set_content("""<label for=a>Start Time*</label><input id=a type=time required><label for=b>End Time*</label><input id=b required>
        <label for=c>Phone*</label><input id=c required>""")
    boxes = {f["label"]: f for f in forms.snapshot(page).fields}
    for label, value in (("Start Time", "8:00 AM"), ("End Time", "8:00 PM"), ("Phone", "555 010 0142")):
        assert forms.fill_field(page, boxes[label], value, lambda key: None) is None
    assert [page.locator(f"#{i}").input_value() for i in "abc"] == ["08:00", "8:00 PM", "555 010 0142"]
    page.close()
