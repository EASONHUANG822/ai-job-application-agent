"""An employer (Greenhouse): "Choose not to disclose" is an answer, not the list's own "Choose…". Small local pages, no network."""
import pytest
from test_site_forms import browser, fields, site  # noqa: F401

DRAWN = ('<form><div class="select__control"><label for=g>What is your gender?</label><div class="select__single-value">{}</div>'
         '<input id=g role=combobox aria-haspopup=listbox></div></form>')
PLAIN = '<form><label for=g>What is your gender?</label><select id=g><option value="">Choose one</option><option value=n selected>{}</option></select></form>'


@pytest.mark.parametrize("said", ["Choose not to disclose", "Choose to not answer", "Select not to disclose"])
def test_declining_counts_as_picked(site, said):  # noqa: F811
    assert fields(site(DRAWN.format(said)))[0]["value"] == said
    f = fields(site(PLAIN.format(said)))[0]
    assert f["value"] == said and f["options"] == [said]


@pytest.mark.parametrize("prompt", ["Choose…", "Choose one", "Select...", "Select one", "Choose an option", "Select a note"])
def test_the_lists_own_prompt_is_still_empty(site, prompt):  # noqa: F811
    assert fields(site(DRAWN.format(prompt)))[0]["value"] == ""
