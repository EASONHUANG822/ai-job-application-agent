"""QC of batch 38: what must not get through. Local pages and a fictional applicant only."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from jobagent import config
from jobagent.apply import adapters, answers, forms, runner
from jobagent.apply.adapters import Blocked
from jobagent.apply.ats_clearcompany import ClearCompany
from jobagent.apply.ats_taleo import Taleo
from test_reuse import LLM, ROW, Site, _own_cache, browser, fill  # noqa: F401


@pytest.fixture
def page(browser):  # noqa: F811
    page = browser.new_page()
    yield page
    page.close()


# ---- ClearCompany: thanks or refusal
def _said(text):
    return SimpleNamespace(text=text, url="https://acme.clearcompany.com/careers/jobs/1/apply", title="", fields=[], buttons=[], errors=[], wizard=None)


@pytest.mark.parametrize("text", [
    "Thank you for applying! Unfortunately, due to the volume of applications, we are unable to contact every applicant.", "Thank you for submitting your application. Unfortunately we cannot respond to each candidate individually.",
    "Your application has been received. Unfortunately, we are not able to give status updates by phone.", "We have received your application. Unfortunately, we are unable to accept walk-ins.",
    "Thank you for your interest in Acme. Unfortunately, we are unable to respond to everyone.", "Thank you for applying. Unfortunately, we are unable to provide employment sponsorship."])
def test_an_application_that_is_in_is_not_turned_down(page, text):
    """Not "blocked": that one could be applied to once more."""
    page.set_content(f"<p>{text}</p>")
    assert runner._thanks(ClearCompany(), _said(text))


@pytest.mark.parametrize("text", ["Thank you for your interest. Unfortunately at this time, we are currently unable to provide employment sponsorship. Good luck.",
                                  "Thank you for your interest. Unfortunately, you do not meet the minimum requirements."])
def test_and_a_refusal_is_one(page, text):
    page.set_content(f"<p>{text}</p>")
    assert not runner._thanks(ClearCompany(), _said(text))
    with pytest.raises(Blocked, match="网站说不收"):
        ClearCompany().handle_auth(page, _said(text), None)


# ---- Usercentrics: nothing optional is ever saved
FULL, BAR = "position:fixed;inset:0;background:#fff;z-index:9", "position:fixed;left:0;right:0;bottom:0;height:110px;background:#eee;z-index:9"
WINDOW = """<h1>Data Intern</h1><button id=apply onclick="window.applied = 1">Apply now</button><button onclick="window.hits.push('not theirs')">More</button><div id=usercentrics-root></div><script>window.hits = []; window.kept = null; {
 const r = document.getElementById('usercentrics-root').attachShadow({mode: 'open'}), first = '<button>More</button><button>Accept All</button>', css1 = '%s', second = `%s`, lag = %d;
 const on = (e) => e.matches('input') ? e.checked : e.getAttribute('aria-checked') === 'true';
 const show = (inner, css) => { r.innerHTML = inner && `<div style="${css}">${inner}</div>`; r.querySelectorAll('button').forEach((x) => x.onclick = () => {
  if (x.getAttribute('role') === 'switch') { if (!x.hasAttribute('stuck')) { const to = String(x.getAttribute('aria-checked') !== 'true'); setTimeout(() => x.setAttribute('aria-checked', to), +(x.getAttribute('late') || 0)); } return; }
  const w = x.innerText.trim() || x.getAttribute('aria-label'); window.hits.push(w);
  if (w === 'More') setTimeout(() => show(second, '""" + FULL + """'), lag); else if (w === 'Close') show(first, css1); else { window.kept = [...r.querySelectorAll('[role=switch], input')].filter(on).map((e) => e.getAttribute('aria-label')); show('', ''); } }); };
 show(first, css1); }</script>"""


def _switch(name, more=""):
    return f'<button role=switch aria-label="{name}" aria-checked=true {more}>o</button>'


NEED, SAVE, X = _switch("Necessary", "aria-disabled=true"), "<button>Save Services</button>", "<button data-testid=uc-close-button aria-label=Close></button>"


@pytest.mark.parametrize("second, lag, kept", [
    (NEED + _switch("Marketing", "late=250") + _switch("Statistics", "late=250") + SAVE + X, 200, ["Necessary"]),  # slow to answer: pressed twice it was on again
    (NEED + "<div style='display:none'>" + _switch("Marketing") + "</div>" + SAVE + X, 200, ["Necessary"]),  # folded away
    (NEED + "<label><input type=checkbox checked aria-label=Marketing>Marketing</label>" + SAVE + X, 200, ["Necessary"]),
    (NEED + _switch("Do not sell or share my personal information") + SAVE, 200, ["Necessary", "Do not sell or share my personal information"]),
    (NEED + SAVE, 3600, ["Necessary"]), (SAVE + X, 200, None), (NEED + "<button>Accept All</button>", 200, None), (NEED + _switch("Marketing", "stuck") + SAVE, 200, None)])
def test_nothing_optional_is_saved_and_a_free_page_stays_free(page, second, lag, kept):
    page.set_content(WINDOW % (BAR, second, lag))
    assert adapters.deny_usercentrics(page) is (kept is not None)
    assert page.evaluate("window.kept") == kept and "Accept All" not in page.evaluate("window.hits") and "not theirs" not in page.evaluate("window.hits")
    page.locator("#apply").click(timeout=700)
    assert page.evaluate("window.applied") == 1
    hits = page.evaluate("window.hits")
    assert adapters.deny_usercentrics(page) is False and page.evaluate("window.hits") == hits


# ---- Taleo: duties are written again, within the limit
class _Writes:
    def __init__(self, text):
        self.text = text

    def json_chat(self, system, user, max_tokens):
        import json
        return {"answers": {f["id"]: {"value": self.text, "basis": "resume"} for f in json.loads(user.split("Form fields:\n", 1)[1])}}


@pytest.mark.parametrize("text, cut", [("Checked the data of three sites. Built a report on it. Wrote tests for all of the code.", "Checked the data of three sites. Built a report on it."),
                                       ("• Checked the data of three sites\n• Built a report\n• Wrote tests for all of the code", "• Checked the data of three sites\n• Built a report")])
def test_duties_come_back_shorter(page, monkeypatch, text, cut):
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    page.set_content('<div class="message-error" role="alert">The value in the field "Job Duties" exceeds the maximum length allowed (60).</div><fieldset><legend>Work Experience 1</legend>'
                     f'<label for="d">Job Duties</label><textarea id="d">{text}</textarea></fieldset><fieldset><legend>Education 1</legend><label for="e">Job Duties</label><textarea id="e">short</textarea></fieldset>')
    a, cache = Taleo(), {}
    plan = lambda: answers.plan([f for f in forms.snapshot(page, None).fields if f["label"] == "Work Experience 1 — Job Duties"], _Writes(text), config.profile(), ROW, Path("resume.pdf"), cache)  # noqa: E731
    page.locator("#d").fill("")
    assert [it.value for it in plan().items] == [text]
    page.locator("#d").fill(text)
    assert a.too_long(page, forms.snapshot(page, None))
    assert [it.value for it in plan().items] == [cut] and page.locator("#e").input_value() == "short"


# ---- the references' release
@pytest.mark.parametrize("gives", ["the Company a release of all my claims and", "up my right to sue the Company and", "the Company, its insurers and heirs a waiver of claims, and"])
def test_no_other_release_in_the_place_of_the_name(gives, monkeypatch):
    yes = {**config.profile(), "agreements": {"release_for_background_checks": True, "arbitration": True, "inventions_belong_to_employer": True}}
    monkeypatch.setattr(config, "profile", lambda: yes)
    said = "I hereby give %s permission to contact schools, previous employers (unless otherwise indicated), references, and others, and hereby release the Company from any liability as a result of such contract."
    assert answers.binding_sentences(said % gives)
    for name in ("the Company", "The Toro Company", "Smith, Jones & Sons, Inc.", "Wright-Suter's"):
        assert not answers.binding_sentences(said % name), name


# ---- a middle name he doesn't have
@pytest.mark.parametrize("label, must, held, typed", [("Middle Name", True, "", "N/A"), ("Middle Name", True, "Alex", "N/A"), ("Middle Name", False, "Alex", ""), ("Middle Name", False, "", ""), ("Middle Name (Optional)", False, "Alex", ""),
                                                      ("Middle Name (enter N/A if none)", True, "", "N/A"), ("Middle Name (enter N/A if none)", False, "", ""), ("Middle Initial", False, "A", "")])
def test_no_middle_name(fill, label, must, held, typed):  # noqa: F811
    """What stands in the box at the end of a whole run: the site's own guess is gone, and only a box that insists says N/A."""
    site = Site()
    site.html = site.html.replace("<form>", f'<form><label for="m">{label}{"*" if must else ""}</label><input id="m" value="{held}" {"required" if must else ""}>', 1)
    out, shown = fill(site, LLM())
    assert out.status == "dry_run" and shown.get(label, "") == typed
