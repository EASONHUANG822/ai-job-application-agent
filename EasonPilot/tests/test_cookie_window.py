"""The cookie settings lying over a posting. Local pages, no network."""
import pytest

from jobagent.apply import forms
from jobagent.apply.adapters import Dayforce, close_cookie_window

from test_site_forms import FORM, browser, job, site  # noqa: F401 - fixtures

WINDOW = """<div id=w role=dialog aria-labelledby=t style="position:fixed;inset:0;background:#fff;z-index:9">
<form onsubmit="return false"><h2 id=t>Cookie Preferences</h2><button type=button aria-label=Close onclick="done('close')"></button>
<button type=button onclick="perf.checked=true">Enable All</button>
<h3>Strictly Necessary Cookies</h3><label><input type=checkbox checked disabled>Always enabled</label>
<h3>Performance Cookies</h3><label><input id=perf type=checkbox>Enable</label>
<button type=button onclick="done('save')">Save</button></form></div>
<script>function done(how) { document.title = how + ' ' + perf.checked; w.hidden = true; w.style.display = 'none' }</script>"""
SHUT = WINDOW.replace("position:fixed", "display:none;position:fixed")
BANNER = """<div style="position:fixed;right:5px;bottom:5px"><p>Cookie Preferences</p><button onclick="%s">Accept</button>
<button>Reject</button><button onclick="w.style.display='block'">Cookie Settings</button></div>"""
FOOT = "<a href='#' onclick=\"w.style.display='block'\">Cookie Preferences</a>"


def opened(site, posting):  # noqa: F811
    page = site({"/1": posting, "/form": FORM})
    Dayforce().open(page, {"url": page.url}, job(), forms.snapshot)
    return page


@pytest.mark.parametrize("posting", [
    WINDOW + "<a href=/form>Apply</a>" + FOOT,  # it is open from the start
    SHUT + "<a href=/form>Apply</a>" + BANNER % "w.style.display='block'" + FOOT,  # pressing Accept opened it
    SHUT + "<button onclick=\"if (window.n) location='/form'; else { n = 1; w.style.display = 'block' }\">Apply</button>" + FOOT,  # Apply did
])
def test_the_cookie_settings_over_a_posting_are_closed_and_apply_is_pressed(site, posting):  # noqa: F811
    assert opened(site, posting).url.endswith("/form")


def test_no_optional_cookie_is_accepted_when_the_window_is_closed(site):  # noqa: F811
    page = site(WINDOW)
    assert close_cookie_window(page) and page.title() == "save false"
    page = site(WINDOW.replace("id=perf", "id=perf checked"))  # ticked already: leave without saving
    assert close_cookie_window(page) and page.title() == "close true"
    assert not close_cookie_window(page)


@pytest.mark.parametrize("html", [
    "<div role=dialog><h2>Your application</h2><label><input type=checkbox>I agree</label><button>Save</button></div>",
    "<div role=dialog><h2>Cookies and you</h2><label>Name<input type=text></label><label><input type=checkbox>x</label><button>Save</button></div>",
    "<div role=dialog><h2>This website uses cookies</h2><label><input type=checkbox checked>Statistics</label><button>Allow all</button></div>",
    "<h2>Cookie Preferences</h2><label><input type=checkbox>Enable</label><button>Save</button>",
])
def test_other_windows_are_left_alone(site, html):  # noqa: F811
    page = site(html + "<script>onclick = () => { document.title = 'pressed' }</script>")
    assert not close_cookie_window(page) and page.title() == ""


def test_apply_is_pressed_again_when_the_first_click_went_nowhere(site):  # noqa: F811
    assert opened(site, "<button onclick=\"if (window.n) location='/form'; n = 1\">Apply</button>").url.endswith("/form")
    page = opened(site, "<button onclick=\"n = (window.n || 0) + 1\">Apply</button>")
    assert page.evaluate("n") == 2  # not for ever
