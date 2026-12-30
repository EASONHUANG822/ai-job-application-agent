"""QC of batch 45: a whole Phenom form through the real runner, local page, fictional applicant, nothing sent."""
import json

import pytest
from test_reuse import LLM, _own_cache, browser, fill  # noqa: F401
from test_sp45_qc import LISTS, form, tick

from jobagent import config
from jobagent.apply import answers
from jobagent.apply.ats_phenom import Phenom

ROW = {"id": "p1", "company": "Acme", "title": "Data Intern", "url": "https://careers.example.test/us/en/job/ACMEUS1EXTERNALENUS?ats=phenom", "ats": "phenom", "resume": "DE", "jd": "", "location": "Boston, MA"}
STEP1 = form('<div class="field"><label for="sourceType">How Did You Hear About Us?</label><select id="sourceType" required><option value="">Please Select</option>' + "".join(f"<option>{o}</option>" for o in ("Social Media", "Other"))
             + '</select></div><div class="field"><label for="p">Primary Phone</label><input id="p" required><ul class="error-detail" id="bad"></ul></div>' + tick("m", "Send me marketing messages")) + LISTS % (json.dumps({"Social Media": ["Facebook", "LinkedIn"], "Other": ["Radio", "Other"]}), 40)
MOVE = """<script>window.kept = []; document.querySelector('form').onsubmit = (e) => { e.preventDefault(); const p = document.getElementById('p');
  if (!/^[0-9]*$/.test(p.value)) { bad.innerHTML = '<li>should match pattern "^[0-9]*$"</li>'; return; }
  window.kept = [p.value, m.checked, ...[...document.querySelectorAll('select')].map((s) => s.options[s.selectedIndex].text)];
  document.querySelector('form.rjsf').innerHTML = '<fieldset><legend>Review</legend><div class="field"><label for="n">Preferred name</label><input id="n"></div></fieldset><button type="submit">Submit</button>'; };</script>"""


class Site(Phenom):
    def open(self, page, row, ctx, snapshot):
        page.route("**/*", lambda r: r.abort())
        page.set_content(STEP1 + MOVE)
        self.page = page
        self.tidy(page)

    def check_before_submit(self, page, ctx):
        self.kept = page.evaluate("window.kept")
        return super().check_before_submit(page, ctx)


def test_from_the_first_step_to_the_submit_button(fill, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "heard_options", lambda company="": ["Social Media", "Other"]), monkeypatch.setattr(config, "heard_last", lambda: ["LinkedIn"])
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    site = Site()
    out, sheet = fill(site, LLM(), row=ROW)
    phone = "".join(c for c in config.profile()["contact"]["phone"] if c.isdigit())[-10:]
    assert site.kept == [phone, False, "Other", "Other"], (out.status, out.reason)
