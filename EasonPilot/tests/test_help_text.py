"""The site's own words under a question reach the planner and both checks, apart from the question."""
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import answers, audit, forms, runner
from jobagent.apply.adapters import Adapter

PAGE = """<form><p>* indicates a required field</p>
<div class=field-wrapper><label for=q>I certify that this is true*</label>
  <div class=question-description id=q-description>Please enter your full name and today's date.</div>
  <input id=q aria-describedby=q-error><p id=q-error class=error>Required</p></div>
<div class=field-wrapper><label for=n>Name</label><input id=n></div>
<div class=ashby-application-form-field-entry><label class=ashby-application-form-question-title>Sponsorship?</label>
  <div class=ashby-application-form-question-description>We do not sponsor.</div>
  <label><input type=radio name=s>Yes</label><label><input type=radio name=s>No</label></div>
<fieldset><legend>Address</legend><p class=description>As on your ID.</p><label>Street<input></label><label>City<input></label></fieldset></form>"""


def test_help_text_is_kept_apart_from_the_question_and_seen_by_everyone():
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(PAGE)
        q, n, s, street, city = forms.snapshot(page).fields
        assert (q["label"], q["note"], q["required"]) == ("I certify that this is true", "Please enter your full name and today's date.", True)
        assert not n["note"] and not n["required"] and "help_text" not in answers._describe(n)
        assert s["note"] == "We do not sponsor." and s["options"] == ["Yes", "No"]
        assert not street["note"] and not city["note"]  # one text for two questions: no telling which
        assert answers._describe(q)["help_text"] == q["note"] and q["note"] in audit._field_line(0, q)
        assert answers._cache_key(q) != answers._cache_key({**q, "note": ""})
        sheet = runner._sheet(page, Adapter(), runner.ApplyContext(None, config.profile(), "dry_run", None, None, None), [])
        assert [f["note"] for f in sheet["fields"]] == [q["note"], "", s["note"], "", ""]
        b.close()


def test_a_list_that_shows_nothing_but_the_pick_is_checked_with_all_it_offered():
    """GoFundMe: the list was closed again, so on the last page "Frontend, iOS" seemed the only thing to choose."""
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content("<form><label id=l>Which team?</label><input role=combobox aria-labelledby=l value='Frontend'><label for=c>City</label><input id=c value=Austin></form>")
        ctx = runner.ApplyContext(None, config.profile(), "dry_run", None, None, None)
        team = lambda: next(f for f in runner._sheet(page, Adapter(), ctx, [])["fields"] if f["label"] == "Which team?")  # noqa: E731
        assert team()["options"] == []
        ctx.field_options = {("Which team?", 0): ["Frontend", "Backend"], ("City", 1): ["x"]}
        assert team()["options"] == ["Frontend", "Backend"]
        assert next(f for f in runner._sheet(page, Adapter(), ctx, [])["fields"] if f["label"] == "City")["options"] == []
        b.close()
