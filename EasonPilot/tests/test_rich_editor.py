"""Boxes that write into a little page of their own (TinyMCE)."""
import pytest
from playwright.sync_api import sync_playwright

from jobagent.apply import forms


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


EDITOR = """<form><label for="3048-7-0">Job Duties<span> *</span></label><textarea id="3048-7-0" name="3048-7-0" required aria-required="true" aria-hidden="true" style="display:none"></textarea>
<div role=application class="tox tox-tinymce"><div role=toolbar class=tox-toolbar__group><button type=button aria-label=Bold aria-pressed=false class=tox-tbtn>B</button><button type=button aria-label=Italic aria-pressed=false class=tox-tbtn>I</button></div>
<iframe id="3048-7-0_ifr" title="Rich Text Area" style="height:120px"></iframe></div>
<label for=c>Company</label><input id=c></form><script>
const frame = document.getElementById('3048-7-0_ifr'), box = document.getElementById('3048-7-0'); frame.contentDocument.body.contentEditable = 'true';
window.tinymce = {get: (id) => id === '3048-7-0' ? {save() { if (!window.deaf) box.value = frame.contentDocument.body.innerHTML; }} : null};</script>"""


def test_the_words_go_into_a_rich_text_editor(page):
    """An employer: "Job Duties" is TinyMCE. Its Bold and Italic were read as a required question, and the box itself wasn't seen."""
    page.set_content(EDITOR)
    seen = {f["label"]: f for f in forms.snapshot(page, None).fields}
    assert set(seen) == {"Job Duties", "Company"} and seen["Job Duties"]["kind"] == "textarea" and seen["Job Duties"]["required"] and not seen["Job Duties"]["value"]
    assert forms.fill_field(page, seen["Job Duties"], "• Built a map.\n• Ran <b>two</b> shops & a stall.", None) is None
    assert {f["label"]: f for f in forms.snapshot(page, None).fields}["Job Duties"]["value"].split("\n") == ["• Built a map.", "• Ran <b>two</b> shops & a stall."]
    assert "Built a map" in page.evaluate("box.value") and "&lt;b&gt;two" in page.evaluate("box.value")
    page.evaluate("window.deaf = true; box.value = ''")
    assert "空的" in forms.fill_field(page, seen["Job Duties"], "Ran a shop.", None)


def test_a_hidden_editor_is_no_question(page):
    page.set_content(EDITOR.replace('class="tox tox-tinymce"', 'class="tox tox-tinymce" style="visibility:hidden"'))
    assert [f["label"] for f in forms.snapshot(page, None).fields] == ["Company"]


def test_no_name_is_given_twice_in_one_file():
    """The later one silently replaces the earlier: a new `_NO_OFFER` made "Visa sponsorship offered: no" an offer."""
    import collections
    import pathlib
    import re
    known = {("answers.py", "_NUMBER"), ("forms.py", "_MONTHS")}  # the first is used up where it stands; both month tables count from January
    root = pathlib.Path(forms.__file__).parent
    twice = {(f.name, name) for f in [*root.glob("*.py"), *root.parent.glob("*.py")]
             for name, n in collections.Counter(a or b for a, b in re.findall(r"^(_?[A-Za-z]\w*)(?:\s*:[^=\n]+)? = |^(?:def|class) (\w+)", f.read_text(encoding="utf-8"), re.M)).items() if n > 1}
    assert twice <= known
