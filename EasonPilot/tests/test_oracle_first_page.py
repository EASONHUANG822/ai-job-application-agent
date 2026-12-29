"""Yanfeng's Degree pills, a first page that wants a phone number (Greenwood Village South), and an
Apply button the browser's list of buttons leaves out (Blue Cross of Michigan)."""
import re

import pytest
from jobagent.apply import ats_oracle
from jobagent.apply.adapters import Blocked
from test_oracle import APPLY, FORM, HISTORY, SCHOOL_FORM, SCHOOLS, browser, history, page, visit  # noqa: F401

# React draws the choice 300 ms after the press, and forgets the press when another box is typed into before that
PILLS = """<div class="input-row"><label class="input-row__label--required">Degree</label><ul role="radiogroup" aria-label="Degree" class="cx-select-pills-container">
<li><button type="button" role="radio" aria-checked="false" class="cx-select-pill-section">Bachelor's Degree</button></li>
<li><button type="button" role="radio" aria-checked="false" class="cx-select-pill-section">Master's Degree</button></li></ul></div>"""
LATE = """() => { let due; const pills = [...document.querySelectorAll('.cx-select-pill-section')];
  pills.forEach((b) => b.onclick = () => { clearTimeout(due); due = setTimeout(() => pills.forEach((x) => x.setAttribute('aria-checked', x === b)), 300) });
  document.querySelectorAll('#small input').forEach((i) => i.addEventListener('input', () => clearTimeout(due)));
  const add = window.add; window.got = [];
  window.add = () => { got.push((pills.find((b) => b.getAttribute('aria-checked') === 'true') || {}).innerText); pills.forEach((x) => x.setAttribute('aria-checked', false)); add(); } }"""


def test_a_degree_on_slow_pills_is_kept(page, monkeypatch):  # noqa: F811
    form = SCHOOL_FORM.replace('<div class="profile-item-content--form" id="small" style="display:none">', '<div class="profile-item-content--form" id="small" style="display:none">' + PILLS)
    changed, tiles, qa = history(page, monkeypatch, data=SCHOOLS, html=form, before=LATE)
    assert page.evaluate("window.got") == ["Master's Degree", "Bachelor's Degree"] and len(tiles) == len(qa) == 2


PHONE = """<button onclick='document.body.innerHTML = window.phone'>Apply Now</button>
<script>window.phone = `<label>Phone Number <input name="primary-phone"></label><p>SMS is how we'll communicate with you.</p>
  <button type="button" id="swap" onclick="document.body.innerHTML = window.mail"><span>Do you want to communicate by email instead?</span></button>
  <button onclick="window.pressed = 1">Next</button>`;
window.mail = `<label>Email Address <input name="primary-email"></label><button>Do you want to communicate by phone instead?</button><button onclick="next()">Next</button>`</script>"""


def test_a_first_page_that_wants_a_phone_number_is_switched_to_email(page):  # noqa: F811
    visit(page, "window.sent = document.querySelector('[name=primary-email]').value; " + FORM, apply=PHONE)
    assert "@" in page.evaluate("window.sent") and page.evaluate("window.pressed") is None
    assert ats_oracle._FORM_URL.search(page.url) and page.locator("[name=lastName]").count() == 1


def test_without_a_way_to_email_the_phone_page_stops(page, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ats_oracle.Oracle, "_message", lambda self, page: "Enter a phone number.")
    with pytest.raises(Blocked, match="Enter a phone number"):
        visit(page, FORM, apply=re.sub(r"<button type=.button. id=.swap.*?</button>", "", PHONE, flags=re.S))
    assert page.locator("[name=primary-phone]").input_value() == "" and page.evaluate("window.pressed") is None


def test_an_apply_button_that_is_no_button_to_the_browser(page):  # noqa: F811
    hidden = '<div aria-hidden="true">' + APPLY.replace("<button onclick", '<button class="button apply-now-button" onclick', 1) + "</div>"
    visit(page, FORM, apply=hidden)
    assert page.locator("[name=lastName]").count() == 1
