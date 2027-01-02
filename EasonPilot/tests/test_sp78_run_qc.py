"""QC of batch 72: whole made-up Phenom forms through the real runner, fictional applicant, nothing sent."""
import json

import pytest
from test_reuse import LLM, _own_cache, browser, fill  # noqa: F401
from test_sp45_qc import form, tick

from jobagent import config
from jobagent.apply import answers
from jobagent.apply.ats_phenom import Phenom

ROW = {"id": "p1", "company": "Acme", "title": "Data Intern", "url": "https://careers.example.test/us/en/job/ACMEUS1EXTERNALENUS?ats=phenom", "ats": "phenom", "resume": "DE", "jd": "", "location": "Boston, MA"}
SCHOOL = "alex@example.edu"
END = '<fieldset><legend>Review</legend><div class="field"><label for="n">Preferred name</label><input id="n"></div></fieldset><button type="submit">Submit</button>'
MOVE = """<script>window.kept = {}; window.holds = () => false; document.querySelector('form').onsubmit = (e) => { e.preventDefault(); if (window.holds()) return;
  for (const x of document.querySelectorAll('form.rjsf input')) window.kept[x.id] = x.type === 'checkbox' ? x.checked : x.value;
  document.querySelector('form.rjsf').innerHTML = %s; }; %%s</script>""" % json.dumps(END)


class Site(Phenom):
    def __init__(self, label="E-Mail", more="", js=""):
        self.html = form(f'<div class="field field-string"><label class="control-label" for="m">{label}<span class="required">*</span></label><input type="text" id="m" required></div>'
                         '<div class="field field-string"><label class="control-label" for="f">First Name</label><input type="text" id="f"></div>'
                         '<div class="field field-string"><label class="control-label" for="c">City</label><input type="text" id="c"></div>' + more) + MOVE % js

    def open(self, page, row, ctx, snapshot):
        page.route("**/*", lambda r: r.abort())
        page.set_content(self.html)
        self.tidy(page)

    def check_before_submit(self, page, ctx):
        self.kept = page.evaluate("window.kept")
        return super().check_before_submit(page, ctx)


@pytest.fixture(autouse=True)
def me(monkeypatch):
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    mine = config.profile()
    return {**mine, "contact": {**mine["contact"], "school_email": SCHOOL}}


@pytest.mark.parametrize("label", ["E-Mail", "Email Address"])
def test_after_a_trial_run_the_sites_own_address_is_not_sent(fill, me, label):  # noqa: F811
    """The live run 08:29, with Viega's name for the box: the resume's school address comes into it once the cursor is out."""
    own, late = me["contact"]["email"], "let n = 1; m.addEventListener('blur', () => { if (n-- > 0) setTimeout(() => { m.value = '%s'; }, 5); });" % SCHOOL
    trial, _ = fill(Site(label), LLM(City="Ann Arbor", **{label: own}), row=ROW, profile=me)
    assert trial.status == "dry_run", trial.reason
    site = Site(label, js=late)
    out, _ = fill(site, LLM(City="Ann Arbor", **{label: own}), mode="submit", row=ROW, profile=me)
    assert out.status == "submitted" and site.kept["m"] == own, (out.status, out.reason)


@pytest.mark.parametrize("words", ["I agree to receive emails about my application", "I consent to receive emails. I understand participation is voluntary."])
@pytest.mark.parametrize("star", ["", '<span class="required" style="display:none">*</span>'])
@pytest.mark.parametrize("needed", [False, True])
def test_a_yes_the_page_does_not_go_on_without(fill, me, words, star, needed):  # noqa: F811
    """Left alone while nobody insists (the hidden star alone counts unless the words say "voluntary"); ticked once the page calls it required."""
    js = "ok.addEventListener('change', () => { e1.textContent = ''; });" + ("window.holds = () => { e1.textContent = ok.checked ? '' : 'is a required property'; return !ok.checked; };" if needed else "")
    site = Site("Email Address", tick("ok", words, 'aria-required="true"' if star else "", star).replace("</label></div>", '</label></div><div id="e1" class="error-detail"></div>'), js)
    out, _ = fill(site, LLM(**{w + words: True for w in ("", "Application Form — ")}), row=ROW, profile=me)
    assert out.status == "dry_run", out.reason
    assert site.kept["ok"] is (needed or bool(star) and "voluntary" not in words)
