"""QC of batch 45: with 45 steps a form that never ends is not followed for longer than with 25. Local pages, fictional applicant."""
import re

import pytest
from test_reuse import LLM, ROW, _own_cache, browser, fill  # noqa: F401

from jobagent.apply import answers, runner
from jobagent.apply.adapters import Adapter

JS = """<form id=f></form><script>window.clicks = window.sends = 0; let n = 0; const draw = () => { const p = %s; f.innerHTML = p + '<button type=button id=go>' + (%s) + '</button>';
  go.onclick = () => { window.clicks++; n++; setTimeout(draw, 5); }; }; draw();</script>"""
Q = lambda x: f"'<label for=q>{x}</label><textarea id=q required></textarea>'"  # noqa: E731
CASES = {"two pages in turn": f"n % 2 ? {Q('Why us')} : {Q('Why this job')}", "a complaint that counts": "'<p role=alert class=error>This field is required</p><label for=q>Why us (attempt ' + n + ')</label><textarea id=q required></textarea>'",
         "three pages in turn": f"[{Q('A one')}, {Q('B two')}, {Q('C three')}][n % 3]"}


@pytest.mark.parametrize("name", CASES)
def test_never_ends(fill, monkeypatch, name):  # noqa: F811
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    seen = {}

    class Site(Adapter):
        name, root, redraws_steps = "greenhouse", "form", True

        def open(self, page, row, ctx, snapshot):
            page.set_content(JS % (CASES[which], "'Next'"))
            self.page = page

        def next_button(self, snap):
            seen["clicks"] = self.page.evaluate("window.clicks")
            return super().next_button(snap)
    which, llm = name, LLM()
    out, _ = fill(Site(), llm)
    assert out.status == "failed" and "来回转" in out.reason and seen["clicks"] <= 24 and len(llm.asked) <= 9


def test_submit_opens_one_more_page_for_ever(fill, monkeypatch):  # noqa: F811
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    count = {"sent": 0}

    class Site(Adapter):
        name, root, redraws_steps = "greenhouse", "form", True
        SUBMIT = re.compile("^Send$")

        def open(self, page, row, ctx, snapshot):
            page.set_content(JS % (CASES["two pages in turn"], "'Send'"))
    llm = LLM()

    def submit(page, adapter, sub, ctx, qa, *a):
        count["sent"] += 1
        page.click("#go")
        page.wait_for_timeout(50)
    site = Site()
    real = runner.apply_job
    monkeypatch.setattr(runner, "apply_job", lambda *a, **k: (monkeypatch.setattr(runner, "_submit", submit), real(*a, **k))[1])
    out, _ = fill(site, llm, mode="submit")
    assert "不再点" in out.reason and count["sent"] <= 4 and llm.judged <= 4


def test_a_long_form_with_one_question_to_a_page_goes_through(fill, monkeypatch):  # noqa: F811
    """"Question 1" … "Question 20", and Taleo's nine pages: none of them is a page seen before."""
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")

    class Site(Adapter):
        name, root, redraws_steps = "greenhouse", "form", True

        def open(self, page, row, ctx, snapshot):
            page.set_content(JS % ("'<label for=q>Question ' + n + '</label><textarea id=q required></textarea>'", "n < 20 ? 'Next' : 'Submit'"))
    out, _ = fill(Site(), LLM())
    assert out.status == "dry_run", out.reason
