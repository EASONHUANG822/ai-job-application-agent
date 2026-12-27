"""A system whose every page turns into a security check is recognised, and after two employers in a row
its other jobs are left as they are for a while. Fictional employers, local pages, no network."""
import json
from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright
from test_submit_marker import home  # noqa: F401

from jobagent import config
from jobagent.apply import adapters, forms, pause, runner
from jobagent.apply.adapters import Walled, Workday
from jobagent.db import DB
from jobagent.models import Posting
from jobagent.rules import job_id

CHECK = ("<title>Workday</title><img alt=workday><h1>Security Check</h1><iframe title=widget width=300 height=65></iframe>"
         "<p><b>Support ID:</b> a6ec11301994f151 - <b>Client IP:</b> 192.0.2.1</p>")
POSTING = "<h1>Data Intern</h1><p>Every hire passes a background and security check.</p><a href=# data-automation-id=adventureButton>Apply</a>"


@pytest.mark.parametrize("html, wall", [(CHECK, True), (POSTING, False)])
def test_workdays_security_check_is_recognised(monkeypatch, html, wall):
    monkeypatch.setattr(adapters, "settle", lambda page, ms=0: None)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html))
        ctx, row = SimpleNamespace(qa=[], posting=""), {"url": "https://acme.wd1.myworkdayjobs.com/x/job/1"}
        if wall:
            with pytest.raises(Walled, match="网站要人机验证"):
                Workday().open(page, row, ctx, forms.snapshot)
        else:
            Workday().open(page, row, ctx, forms.snapshot)
        assert forms.snapshot(page).captcha == wall
        browser.close()


def _run(home, monkeypatch, jobs, walled, mode="dry_run"):  # noqa: F811
    db, ids, now = DB(home / "jobs.db"), [], int(datetime.now().timestamp())  # one time for all: the newest goes first
    for company, url, ats in jobs:
        db.upsert(Posting("Simplify", company, "Data Intern", url, ["Ann Arbor, MI"], "Data", now))
        ids.append(job_id(url))
        db.update(ids[-1], stage="eligible", ats=ats)
    db.commit()
    monkeypatch.setattr(runner, "BrowserSession", lambda *a, **k: nullcontext(object()))
    monkeypatch.setattr(runner, "read_credentials", lambda path: None)
    monkeypatch.setattr(runner.Mailbox, "from_env", staticmethod(lambda email: None))
    opened = []

    def apply_job(session, row, ctx):
        opened.append(row["company"])
        return runner.Outcome("blocked", adapters.WALL, wall=True) if row["company"] in walled else runner.Outcome("dry_run", "ok")
    monkeypatch.setattr(runner, "apply_job", apply_job)
    results = runner._run_apply(db, mode, None, ids, True, False, 1, SimpleNamespace(usage=Counter()), None)
    return db, opened, {r["company"]: o for r, o in results}


def _wd(name):
    return name, f"https://{name.lower()}.wd1.myworkdayjobs.com/x/job/1", "workday"


def test_after_two_in_a_row_the_rest_of_the_system_is_left_as_it_was(home, monkeypatch):  # noqa: F811
    jobs = [_wd("Alpha"), _wd("Beta"), _wd("Gamma"), ("Delta", "https://boards.greenhouse.io/delta/jobs/1", "greenhouse"), _wd("Epsilon")]
    db, opened, out = _run(home, monkeypatch, jobs, {"Alpha", "Beta", "Gamma", "Epsilon"})
    assert opened == ["Alpha", "Beta", "Delta"]
    assert [out[c].status for c in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon")] == ["blocked", "blocked", "held", "dry_run", "held"]
    until = f"{pause.until({'ats': 'workday', 'url': ''}):%H:%M}"
    assert f"先停到 {until}" in out["Beta"].reason and until in out["Gamma"].reason and "先停到" not in out["Alpha"].reason
    assert {r["company"] for r in db.rows("id IN (SELECT job_id FROM attempts)")} == {"Alpha", "Beta", "Delta"}
    assert db.get(job_id(_wd("Gamma")[1]))["stage"] == "eligible"
    # the next run, one job at a time, knows about it; once the time is over the system is tried again
    assert _run(home, monkeypatch, [_wd("Zeta")], set())[1] == []
    d = json.loads((home / "paused_systems.json").read_text())
    d["workday"]["until"] = (datetime.now() - timedelta(minutes=1)).isoformat()
    (home / "paused_systems.json").write_text(json.dumps(d))
    assert _run(home, monkeypatch, [_wd("Zeta")], set())[1] == ["Zeta"]


def test_one_check_between_normal_pages_or_on_separate_sites_stops_nothing(home, monkeypatch):  # noqa: F811
    jobs = [_wd("Alpha"), _wd("Beta"), _wd("Gamma"), _wd("Delta")]
    assert _run(home, monkeypatch, jobs, {"Alpha", "Gamma"})[1] == ["Alpha", "Beta", "Gamma", "Delta"]
    own = [(n, f"https://careers.{n.lower()}.example/1", "other") for n in ("Eins", "Zwei", "Drei")]
    assert _run(home, monkeypatch, own, {"Eins", "Zwei", "Drei"})[1] == ["Eins", "Zwei", "Drei"]


def test_an_employers_own_address_that_opens_a_paused_system_waits_too(home, monkeypatch):  # noqa: F811
    own = ("Gamma", "https://careers.gamma.example/1", "other")
    for c in ("Alpha", "Beta"):
        pause.hit({"company": c, "url": "", "ats": "workday"})
    assert _run(home, monkeypatch, [own], set())[1] == ["Gamma"]  # nobody knows yet where it leads
    db = DB(home / "jobs.db")
    db.conn.execute("INSERT INTO attempts (job_id, at, mode, status, reason, answers, screenshots, final_url) VALUES (?, ?, 'dry_run', 'failed', '', '[]', '[]', ?)",
                    (job_id(own[1]), "2026-12-23T20:00:00", "https://gamma.wd1.myworkdayjobs.com/en-US/x/job/1"))
    db.commit()
    db.close()
    db, opened, out = _run(home, monkeypatch, [own], set())
    assert opened == [] and out["Gamma"].status == "held" and "workday" in out["Gamma"].reason
