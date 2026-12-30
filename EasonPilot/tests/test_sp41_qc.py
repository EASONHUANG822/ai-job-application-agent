"""Review of batch 35: the words before Paylocity's list are its own question only, and a race question nobody has to answer stays unanswered. Fictional applicant."""
import copy

import pytest
from playwright.sync_api import sync_playwright

from jobagent import config
from jobagent.apply import adapters, answers
from jobagent.apply.forms import missing_required, snapshot

LIST = """<div type="dropdown-wrapper"><div><div aria-haspopup="listbox" id="e-select-wrapper"><div>%s</div><div><input aria-autocomplete="list" id="e" type="text" value="%s"%s></div></div></div></div>"""
PROMPT = '<div class="input-select-input-single-value">Select an Item</div>'


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def read(page, before, inside=PROMPT, value="", attr=""):
    page.set_content(f"<form><h2>Optional Identity Questions</h2><div>{before}{LIST % (inside, value, attr)}</div><button>Submit</button></form>")
    return snapshot(page).fields


@pytest.mark.parametrize("before", ["<label>Nickname<input id=n></label>", "<label>Nickname<select id=n><option>a</select></label>"])
def test_the_label_around_another_box_is_not_taken(page, before):
    fields = read(page, before)
    assert [f["label"] for f in fields].count("Nickname") == 1 and adapters._unread_questions(fields)


def test_its_own_name_goes_first(page):
    assert [f["label"] for f in read(page, "<label>About you</label>", attr=' aria-label="Desired salary"')] == ["Desired salary"]


@pytest.mark.parametrize("before, attr", [("<label>What is your race?<span>*</span></label>", ""), ("<label>What is your race?</label>", " aria-required=true"), ("<label>What is your race?</label>", " required")])
def test_a_required_one_left_open_is_still_missing(page, before, attr):
    assert missing_required(read(page, before, attr=attr)) == ["What is your race?"]


def test_the_choice_does_not_become_the_question(page):
    (f,) = read(page, "<label>What is your race?</label>", inside="", value="Prefer not to say")
    assert f["label"] == "What is your race?" and f["value"] == "Prefer not to say"


@pytest.mark.parametrize("label", ["What is your ethnic/racial identity?", "What is your racial identity?", "What is your ethnic background?", "What is your race?"])
def test_a_race_question_nobody_has_to_answer_gets_no_race(label):
    p = copy.deepcopy(config.profile())
    p["eeo"] |= {"race": "Decline to answer"}
    f = {"label": label, "kind": "combobox", "options": [], "value": ""}
    assert answers._told_unasked(f, "Asian", p) and not answers._told_unasked(f, "Prefer not to say", p) and not answers._told_unasked({**f, "required": True}, "Asian", p)
