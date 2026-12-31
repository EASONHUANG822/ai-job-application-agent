"""QC of batch 54: which addresses are Teamtailor, and that the log about a missing school changes nothing. Goes into EasonPilot/tests."""
import logging

import pytest
from playwright.sync_api import Error as PlaywrightError

from jobagent.apply import forms
from jobagent.rules import detect_ats
from test_reuse import browser  # noqa: F401
from test_sp62_qc import OTHERS, leave_out, quick, stays  # noqa: F401


@pytest.mark.parametrize("url, ats", [
    ("https://careers.acme.com/jobs/619654-analyst-intern", "teamtailor"),
    ("https://careers.acme.com/en-us/jobs/619654-2027-summer-analyst-intern/?utm_source=x", "teamtailor"),
    ("https://acme.applicantpro.com/jobs/4308235-analyst-intern", "applicantpro"),  # a system's own address says more than the shape
    ("https://acme.breezy.hr/jobs/4308235-analyst-intern", "breezy"),
    ("https://acme.bamboohr.com/jobs/12345-analyst-intern", "bamboohr"),
    ("https://www.acme.com/jobs/5553163-0", "other"),                               # no title: governmentjobs.com numbers its postings so
    ("https://acme.com/jobs/2027-summer-intern", "other"),
    ("https://acme.com/jobs/12345-analyst-intern?gh_jid=77", "greenhouse")])
def test_the_shape_counts_only_where_nothing_else_tells(url, ats):
    assert detect_ats(url) == ats


def test_an_error_in_between_is_still_no(leave_out, quick, monkeypatch, caplog):  # noqa: F811
    real, n = forms._mark_options, []

    def breaks(page):
        n.append(1)
        if len(n) == 3:
            raise PlaywrightError("Locator.fill: Timeout 5000ms exceeded.\nCall log: secret")
        real(page)
    monkeypatch.setattr(forms, "_mark_options", breaks)
    caplog.set_level(logging.INFO)
    assert stays(leave_out(OTHERS))
    assert "Timeout 5000ms exceeded" in caplog.text and "secret" not in caplog.text


def test_the_search_that_stops_working_is_still_no(leave_out, quick, monkeypatch, caplog):  # noqa: F811
    real, n = forms._search_terms, []
    monkeypatch.setattr(forms, "_search_terms", lambda v: n.append(1) or (real(v) if len(n) == 1 else ["Nowhere"]))
    caplog.set_level(logging.INFO)
    assert stays(leave_out(OTHERS)) and "最后再搜" in caplog.text


@pytest.mark.parametrize("how, said", [
    ({"say": "If your school is not listed, choose Other"}, "网页自己写了"), ({"unset": 1}, "第一段的学校还没选好")])
def test_the_other_reasons_are_in_the_log_too(leave_out, quick, caplog, how, said):  # noqa: F811
    caplog.set_level(logging.INFO)
    assert stays(leave_out(OTHERS, **how)) and said in caplog.text
