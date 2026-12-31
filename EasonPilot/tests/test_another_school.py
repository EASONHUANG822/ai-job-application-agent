"""A list searched by typing "Lincoln University" offers George Lincoln University: another school. And the assistant's window over Oracle's Next (Pike, the same day). Local pages only."""
import json

import pytest
from playwright.sync_api import Error as PlaywrightError

from jobagent import config
from jobagent.apply import adapters, forms
from test_reuse import browser  # noqa: F401

WASH, SHENZHEN = "Lincoln University in St. Louis", "Nanjing University"
LIST = """<label for=s>School *</label><input id=s role=combobox aria-autocomplete=list aria-expanded=false aria-controls=l autocomplete=off required><ul id=l role=listbox hidden></ul>
<script>const all = %s, s = document.getElementById('s'), l = document.getElementById('l');
const draw = () => { const hit = all.filter((o) => o.toLowerCase().includes(s.value.toLowerCase()));
  l.innerHTML = hit.map((o) => `<li role=option>${o}</li>`).join('') || '<li>No results found</li>'; l.hidden = false; s.setAttribute('aria-expanded', 'true');
  l.querySelectorAll('[role=option]').forEach((e) => e.onmousedown = e.onclick = () => { s.value = e.innerText; l.hidden = true; s.setAttribute('aria-expanded', 'false'); }); };
s.addEventListener('input', draw); s.addEventListener('focus', draw); s.addEventListener('click', draw);
s.addEventListener('blur', () => setTimeout(() => { l.hidden = true; }, 150));</script>"""


@pytest.fixture
def page(browser):  # noqa: F811
    page = browser.new_page()
    yield page
    page.close()


@pytest.fixture(autouse=True)
def own(monkeypatch):
    p = {**config.profile(), "education": [{"school": WASH, "aliases": ["LincolnU", "WUSTL", "Lincoln University"]}, {"school": SHENZHEN}]}
    monkeypatch.setattr(config, "profile", lambda: p)


@pytest.mark.parametrize("listed, value, stands", [
    (["George Lincoln University", "University of Lincoln", "Other (Not Listed)"], WASH, "Other (Not Listed)"),
    (["George Lincoln University", "Lincoln University of Virginia", "Not Listed"], WASH, "Not Listed"),
    (["George Lincoln University", "Lincoln University", "Other"], WASH, "Lincoln University"),
    (["George Lincoln University", "Lincoln University-St Louis", "Other"], WASH, "Lincoln University-St Louis"),
    (["George Lincoln University", "Lincoln University in St. Louis", "Other"], WASH, "Lincoln University in St. Louis"),
    (["George Lincoln University", "Lincoln University in St. Louis, MO", "Other"], "The Lincoln University in St. Louis", "Lincoln University in St. Louis, MO"),
    (["Nanjing University of Technology", "Nanjing Technology University", "Other"], SHENZHEN, "Other")])
def test_only_the_applicants_own_school_is_taken(page, monkeypatch, listed, value, stands):
    monkeypatch.setattr(forms, "_search_terms", lambda v, real=forms._search_terms: [t for t in real(v) if t in ("Lincoln University", SHENZHEN, "Other", "Not Listed")] or real(v)[:1])
    page.set_content(LIST % json.dumps(listed))
    f = next(f for f in forms.snapshot(page, None).fields if f["label"].startswith("School"))
    assert forms.fill_field(page, f, value, lambda v: None) is None
    assert page.locator("#s").input_value() == stands
    assert stands == value or f["picked"] == stands  # and the record says what stands there


def test_with_neither_it_nor_other_the_box_is_not_filled(page, monkeypatch):
    monkeypatch.setattr(forms, "_search_terms", lambda v: ["Lincoln University"] if v == WASH else ["University"])  # an empty list is waited for, 7 s a term
    page.set_content(LIST % json.dumps(["George Lincoln University", "University of Lincoln"]))
    f = next(f for f in forms.snapshot(page, None).fields if f["label"].startswith("School"))
    assert forms.fill_field(page, f, WASH, lambda v: None)
    assert "George" not in page.locator("#s").input_value()


def test_any_other_school_is_looked_up_as_before():
    assert forms.listed_school("Olin Business School", ["George Lincoln University"], "Olin Business School") is None
    assert forms.listed_school("University of Texas", ["University of Texas at Austin", "Other"]) == "University of Texas at Austin"
    assert forms.listed_school("Lincoln High School in Portland", ["Lincoln High School"], "Lincoln High School") == "Lincoln High School"


WIDGET = """<style>.ai-assistant-widget{position:%s;right:12px;bottom:12px;width:330px;height:620px;background:#fff;z-index:9}</style>
<form onsubmit="window.sent = 1; return false"><p style="height:560px">You don't need to have an account</p><button id=next type=submit style="position:relative;left:78%%">Next</button></form>
<div class=shell><div class=ai-assistant-widget><div class="ai-assistant-widget__content-wrapper" style="height:100%%"><h2>Career Coach</h2><p>%s</p>
<input type=file hidden><div class=ai-assistant-widget-input__container style="height:300px"><textarea id=widget-input class=input-control required aria-required=true style="width:300px;height:280px"></textarea></div></div>%s</div></div>"""
PIKE = "Welcome to Candidate Experience site. Before I can assist you in finding job opportunities or answering questions, please review and accept our Terms and Conditions."


@pytest.mark.parametrize("placed", ["fixed", "absolute"])
def test_an_assistants_window_over_next_is_put_out_of_sight(page, placed):
    page.set_viewport_size({"width": 1000, "height": 700})
    page.set_content(WIDGET % (placed, PIKE, ""))
    adapters.click_through(page, page.get_by_role("button", name="Next"), 700)
    assert page.evaluate("window.sent") == 1 and not page.locator(".ai-assistant-widget").is_visible()
    assert page.locator("#widget-input").input_value() == ""  # nothing was said to it, nothing agreed to


@pytest.mark.parametrize("words, more", [("Please finish your application here.", ""), ("Enter the verification code we sent.", ""), (PIKE, "<input type=password>"), ("Are you sure you want to leave?", ""),
                                         (PIKE, "<input autocomplete=one-time-code>")])
def test_one_that_holds_something_of_the_application_stays(page, words, more):
    page.set_viewport_size({"width": 1000, "height": 700})
    page.set_content(WIDGET % ("fixed", words, more))
    with pytest.raises(PlaywrightError, match="intercepts pointer events"):
        adapters.click_through(page, page.get_by_role("button", name="Next"), 700)
    assert page.locator(".ai-assistant-widget").is_visible() and page.evaluate("window.sent") is None
