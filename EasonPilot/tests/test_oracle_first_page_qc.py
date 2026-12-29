import re

import pytest

from jobagent.apply import ats_oracle
from jobagent.apply.adapters import Blocked, Failed
from test_oracle import APPLY, FORM, SCHOOL_FORM, SCHOOLS, browser, history, page, visit  # noqa: F401
from test_oracle_first_page import LATE, PHONE, PILLS

MAIL = re.search(r"window\.mail = `.*?`", PHONE, re.S).group(0)
SWAP = "Do you want to communicate by email instead?"


def pills(page, monkeypatch, late=LATE, row=PILLS, last=False):  # noqa: F811
    top = '<div class="profile-item-content--form" id="small" style="display:none">'
    form = SCHOOL_FORM.replace("EXTRA", row + "EXTRA") if last else SCHOOL_FORM.replace(top, top + row)
    return history(page, monkeypatch, data=SCHOOLS, html=form, before=late)


@pytest.mark.parametrize("ms", [1200, 1800, 2600])
def test_pills_that_a_second_press_puts_out(page, monkeypatch, ms):  # noqa: F811
    """The last box of the window; shown after `ms`, and pressing the chosen one again takes the choice back."""
    toggles = LATE.replace("due = setTimeout(() => pills.forEach((x) => x.setAttribute('aria-checked', x === b)), 300)",
                           f"window.presses = (window.presses || 0) + 1; const on = b.want = !b.want; setTimeout(() => pills.forEach((x) => x.setAttribute('aria-checked', x === b && on)), {ms})").replace(
        "pills.forEach((x) => x.setAttribute('aria-checked', false)); add()", "pills.forEach((x) => { x.want = false; x.setAttribute('aria-checked', false) }); add()")
    assert toggles != LATE
    pills(page, monkeypatch, toggles, last=True)
    assert page.evaluate("window.got") == ["Master's Degree", "Bachelor's Degree"] and page.evaluate("window.presses") == 2


def test_a_switch_that_takes_three_seconds_is_not_pressed_back(page):  # noqa: F811
    slow = f"""<button onclick="window.phone = true; draw()">Apply Now</button><script>{MAIL};
      const draw = () => {{ document.body.innerHTML = window.phone ? `<label>Phone Number <input name="primary-phone"></label><button onclick="swap()">{SWAP}</button>` : window.mail }};
      const swap = () => {{ window.swaps = (window.swaps || 0) + 1; setTimeout(() => {{ window.phone = !window.phone; draw() }}, 3000) }};</script>"""
    visit(page, "window.sent = document.querySelector('[name=primary-email]').value; " + FORM, apply=slow)
    page.wait_for_timeout(3500)
    assert page.evaluate("window.swaps") == 1 and page.locator("[name=lastName]").count() == 1


def test_words_of_the_posting_are_not_pressed(page):  # noqa: F811
    """The posting itself says it, and a cover lies over it while the email page is on its way."""
    text = "<p onclick='window.hit = 1'>If you prefer, we can communicate by email instead of phone.</p>"
    cover = "document.body.insertAdjacentHTML('beforeend', '<div style=&quot;position:fixed;inset:0;background:#fff&quot;>Loading</div>'); setTimeout(() => { "
    apply = APPLY.replace('onclick="', 'onclick="' + cover, 1).replace('`">Apply Now', '` }, 1500)">Apply Now')
    assert apply != APPLY
    visit(page, FORM, apply=text + apply)
    assert page.evaluate("window.hit") is None


def test_a_note_on_the_phone_page_does_not_end_the_wait(page):  # noqa: F811
    noted = PHONE.replace("<p>SMS is", "<div class=notifications__item>We will send you a code.</div><p>SMS is").replace(
        "onclick='document.body.innerHTML = window.phone'", "onclick='setTimeout(() => { document.body.innerHTML = window.phone }, 700)'")
    assert noted != PHONE
    visit(page, FORM, apply=noted)
    assert page.locator("[name=lastName]").count() == 1


def test_the_button_the_browser_lists_comes_first(page):  # noqa: F811
    """A second Apply in a bar that only shows after scrolling: it stands before the real one, and nobody can press it."""
    bar = '<div aria-hidden="true" style="position:fixed;top:0;opacity:0;pointer-events:none"><button class="apply-now-button" onclick="window.bar = 1">Apply Now</button></div>'
    visit(page, FORM, apply=bar + APPLY)
    assert page.locator("[name=lastName]").count() == 1 and page.evaluate("window.bar") is None


@pytest.mark.parametrize("words", ["Applied", "Continue Application", "Apply with LinkedIn"])
def test_other_words_on_that_button(page, monkeypatch, words):  # noqa: F811
    monkeypatch.setattr(ats_oracle, "_GONE", re.compile("Intern"))  # ends the search at once
    with pytest.raises(Exception, match="岗位已关闭"):
        visit(page, FORM, apply=f'<div aria-hidden="true"><button class="apply-now-button" onclick="window.hit = 1">{words}</button></div>')
    assert page.evaluate("window.hit") is None


def test_two_of_them_are_not_guessed_between(page):  # noqa: F811
    one = '<div aria-hidden="true"><button class="apply-now-button" onclick="window.hit = 1">Apply Now</button></div>'
    with pytest.raises(Failed, match="Apply"):
        visit(page, FORM, apply=one + one)
    assert page.evaluate("window.hit") is None
