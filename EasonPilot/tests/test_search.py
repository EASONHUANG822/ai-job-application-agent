"""Finding jobs: search focus, which source wins, Workday pacing, and adding a job by link."""
import json
import time
from types import SimpleNamespace

import pytest

from jobagent import config, http, jd, pipeline
from jobagent import screen as sc
from jobagent.db import DB
from jobagent.models import NO_TERM, Posting
from jobagent.rules import csv_category, in_focus, pick_resume

FOCUS = {"titles": [r"\bdata\b", r"\brisk\b", "financ"], "exclude": [r"\btax\b"]}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A database and settings with a focus; no source is configured and nothing may reach the network."""
    settings = {**config.settings(), "focus": FOCUS, "sources": {}, "max_age_days": 30}
    monkeypatch.setattr(config, "settings", lambda: settings)
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    monkeypatch.setattr(pipeline, "LLM", lambda **kw: object())
    monkeypatch.setattr(http, "session", lambda *a, **kw: pytest.fail("network used"))
    return SimpleNamespace(db=DB(tmp_path / "jobs.db"), settings=settings)


def _post(title, url, source="Simplify", **kw):
    return Posting(source, kw.pop("company", title), title, url, ["Chicago, IL"], kw.pop("category", "Software"),
                   kw.pop("date_posted", int(time.time()) - 3600), **kw)


def test_in_focus():
    assert in_focus("Risk Intern", FOCUS) and in_focus("Corporate FINANCE Intern", FOCUS)
    assert not in_focus("Tax Data Intern", FOCUS)          # exclude beats titles
    assert not in_focus("Database Intern", FOCUS)
    assert not in_focus("Data Intern", None) and not in_focus("Data Intern", {})


def test_business_categories():
    assert pick_resume("Treasury Intern", "Finance") == "AIE" and pick_resume("Treasury Intern", "") == "SDE"
    assert pick_resume("Software Engineer Intern", "Finance") == "SDE"
    assert (csv_category("Finance"), csv_category("Software"), csv_category("AI/ML/Data")) == ("Finance", "SWE", "DS/AI")


def test_fetch_uses_configured_sources_and_keeps_a_known_term(env, monkeypatch):
    fake = lambda *ps: SimpleNamespace(fetch=lambda cfg, term: list(ps))  # noqa: E731
    summer = ["Summer 2027"]
    monkeypatch.setattr(pipeline, "SOURCES", (
        ("CoAwp", fake(_post("Risk Intern", "https://x.com/1", "CoAwp", terms=[NO_TERM]),
                       _post("Nurse Intern", "https://x.com/2", "CoAwp", terms=summer))),
        ("Notify", fake(_post("Risk Intern", "https://x.com/1", "Notify", terms=summer))),
        ("Simplify", fake(_post("Risk Intern", "https://x.com/1", terms=[NO_TERM]), _post("SWE Intern", "https://x.com/3"))),
        ("SpeedyApply", SimpleNamespace(fetch=lambda cfg, term: pytest.fail("not configured")))))
    env.settings["sources"] = {"coawp": {"focus_only": True}, "notify": {"focus_only": True}, "simplify": {"url": "x"}}
    stats = pipeline.fetch(env.db)
    assert stats.errors == {} and stats.per_source == {"CoAwp": 1, "Notify": 1, "Simplify": 2} and stats.new == 2
    rows = {r["title"]: r for r in env.db.rows()}
    assert set(rows) == {"Risk Intern", "SWE Intern"}                       # focus_only dropped the nurse
    assert rows["Risk Intern"]["source"] == "Simplify" and json.loads(rows["Risk Intern"]["terms"]) == summer


def test_focus_is_screened_first_and_a_rate_limit_costs_no_attempt(env, monkeypatch):
    now, seen = int(time.time()), []
    for title, age in (("SWE Intern", 1), ("Risk Intern", 9), ("Data Intern", 5)):
        env.db.upsert(_post(title, f"https://x.com/{title}", date_posted=now - age * 86400))
    env.db.conn.execute("UPDATE jobs SET stage = 'pending'")

    def fake_screen(r, *a):
        seen.append(r["title"])
        raise http.RateLimited("限流")
    monkeypatch.setattr(pipeline, "screen", fake_screen)
    stats = pipeline.screen_pending(env.db, 2, llm=object(), workers=1)
    assert seen == ["Data Intern", "Risk Intern"] and stats.outcomes == {"retry": 2}
    r = env.db.rows("title = 'Risk Intern'")[0]
    assert (r["stage"], r["screen_attempts"]) == ("pending", 0)


def test_label_for_a_job_without_a_term(monkeypatch):
    monkeypatch.setattr(sc, "fetch_detail", lambda *a: jd.JobDetail("text", "x"))
    prompts = []
    llm = SimpleNamespace(json_chat=lambda system, user: prompts.append(user) or {"decision": "unsure"})
    row = {"url": "u", "ats": "other", "company": "Acme", "title": "Risk Intern", "locations": "[]", "source": "CoAwp",
           "terms": json.dumps([NO_TERM]), "date_posted": 1796428800}
    assert sc.screen(row, llm, config.profile(), "Summer 2027", 1000).stage == "unsure"
    sc.screen({**row, "terms": '["Summer 2027"]', "date_posted": 0}, llm, config.profile(), "Summer 2027", 1000)
    assert "the list gives no term (CoAwp)" in prompts[0] and "Posted: 2026-12-05" in prompts[0]
    assert "Summer 2027 internship (CoAwp)" in prompts[1] and "Posted: unknown" in prompts[1]


# ---------------------------------------------------------------- Workday pacing

class _Site:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def get(self, url, **kw):
        self.asked.append(url)
        status, headers = self.replies.pop(0)
        return SimpleNamespace(status_code=status, headers=headers, raise_for_status=lambda: None)


@pytest.fixture
def workday(monkeypatch, tmp_path):
    clock, slept = SimpleNamespace(now=1000.0), []

    def sleep(s):
        slept.append(s)
        clock.now += s
    monkeypatch.setattr(http, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    monkeypatch.setattr(http.site_pace, "time", SimpleNamespace(time=lambda: clock.now))  # all programs together: same clock
    monkeypatch.setattr(http.site_pace, "_folder", lambda: tmp_path)
    monkeypatch.setattr(http, "_workday_next", 0.0)
    monkeypatch.setattr(http, "_workday_blocked_until", 0.0)
    monkeypatch.setattr(http, "workday_interval", 6.0)

    def site(*replies):
        s = _Site(*replies)
        monkeypatch.setattr(http, "session", lambda retry_429=True: s)
        return s
    return SimpleNamespace(clock=clock, slept=slept, site=site)


def test_workday_requests_are_spaced(workday):
    site = workday.site(*[(200, {})] * 4)
    for host in ("a.wd1.myworkdayjobs.com", "b.wd5.myworkdayjobs.com", "example.com"):
        http.get(f"https://{host}/x")
    assert [s for s in workday.slept if s] == [6.0] and len(site.asked) == 3      # other sites don't wait


def test_workday_is_left_alone_when_told_so(workday, monkeypatch):
    from jobagent import config
    site = workday.site((200, {}), (200, {}))
    monkeypatch.setattr(config, "settings", lambda: {"screening": {"workday_direct": False}})
    with pytest.raises(http.RateLimited, match="freehire"):
        http.get("https://a.wd1.myworkdayjobs.com/x")
    http.get("https://example.com/x")
    assert len(site.asked) == 1


def test_workday_stops_after_a_429(workday):
    site = workday.site((429, {"Retry-After": "60"}), (200, {}), (429, {}), (200, {}))
    url = "https://a.wd1.myworkdayjobs.com/x"
    for _ in range(3):
        with pytest.raises(http.RateLimited):
            http.get(url)
    assert len(site.asked) == 1                     # the later ones never reached the site
    workday.clock.now += 61
    assert http.get(url).status_code == 200
    with pytest.raises(http.RateLimited):
        http.get(url)
    workday.clock.now += http.WORKDAY_COOLDOWN - 60  # no Retry-After: the long pause
    with pytest.raises(http.RateLimited):
        http.get(url)
    assert len(site.asked) == 3


def test_workday_session_never_retries_a_429():
    retry = http.session(retry_429=False).get_adapter("https://x").max_retries
    assert not retry.is_retry("GET", 429, has_retry_after=True) and retry.is_retry("GET", 503)
    assert http.session().get_adapter("https://x").max_retries.is_retry("GET", 429)


# ---------------------------------------------------------------- jobagent add

def test_add_reads_company_and_title_then_screens(env, monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_detail", lambda *a: jd.JobDetail("text", "x", title="Risk Intern", company="Acme"))
    monkeypatch.setattr(pipeline, "screen", lambda r, *a: SimpleNamespace(stage="eligible", reason="ok", data={"llm": {"fit": 80}}))
    jid = pipeline.add(env.db, " https://careers.acme.com/jobs/1?utm_source=x ")
    r = env.db.get(jid)
    assert (r["source"], r["company"], r["title"], r["stage"], r["fit"]) == ("Manual", "Acme", "Risk Intern", "eligible", 80)
    monkeypatch.setattr(pipeline, "screen", lambda *a: pytest.fail("already decided"))
    assert pipeline.add(env.db, "https://careers.acme.com/jobs/1") == jid


def test_add_still_applies_the_hard_rules(env, monkeypatch):
    monkeypatch.setattr(pipeline, "screen", lambda *a: pytest.fail("filtered jobs are not screened"))
    jid = pipeline.add(env.db, "https://acme.com/2", "Acme", "PhD Risk Intern")
    assert env.db.get(jid)["stage"] == "filtered"


@pytest.mark.parametrize("url", ["https://www.linkedin.com/jobs/view/1", "https://school.joinhandshake.com/jobs/2", "acme.com/1"])
def test_add_never_reads_login_boards(env, monkeypatch, url):
    monkeypatch.setattr(pipeline, "fetch_detail", lambda *a: pytest.fail("must not be fetched"))
    with pytest.raises(SystemExit):
        pipeline.add(env.db, url)
    assert env.db.rows() == []


def test_add_asks_when_the_page_has_no_name(env, monkeypatch):
    monkeypatch.setattr(pipeline, "fetch_detail", lambda *a: None)
    with pytest.raises(SystemExit, match="--company"):
        pipeline.add(env.db, "https://acme.com/3")


def test_job_pages_give_company_and_title(monkeypatch):
    long = "<p>" + "Build things with the team. " * 30 + "</p>"
    monkeypatch.setattr(http, "get_json", lambda url, **kw: {
        "jobPostingInfo": {"title": "Risk Intern", "jobDescription": long}, "hiringOrganization": {"name": "Acme Bank"}})
    d = jd.fetch_detail("https://acme.wd1.myworkdayjobs.com/Careers/job/Boston/Risk-Intern_R1", "workday", "")
    assert (d.company, d.title) == ("Acme Bank", "Risk Intern")
    ld = {"@type": "JobPosting", "description": long, "title": "Data Intern", "hiringOrganization": {"name": "Beta"}}
    monkeypatch.setattr(http, "get_text", lambda url, **kw: f'<script type="application/ld+json">{json.dumps(ld)}</script>')
    d = jd.fetch_detail("https://beta.com/jobs/1", "other", "")
    assert (d.company, d.title) == ("Beta", "Data Intern")


# ---------------------------------------------------------------- jobagent mark

def test_marking_a_skipped_job_puts_it_back_in_the_queue(env):
    from jobagent import history
    jid = pipeline.add(env.db, "https://acme.com/4", "Acme", "PhD Risk Intern")  # filtered: nothing is screened
    blocked = lambda: history.load(config.APPLICATIONS_CSV).blocking_status("https://acme.com/4", "Acme", "PhD Risk Intern")  # noqa: E731
    pipeline.mark(env.db, jid, "skip", None)
    assert blocked() == history.SKIPPED
    pipeline.mark(env.db, jid, "apply", None)
    assert blocked() is None
    pipeline.mark(env.db, jid, "skip", None)        # skipped again after that: blocks again
    assert blocked() == history.SKIPPED
    pipeline.mark(env.db, jid, "applied", None)
    pipeline.mark(env.db, jid, "apply", None)       # an application that went out is never repeated
    assert blocked() == history.SUBMITTED


# ---------------------------------------------------------------- one job on two lists

def test_same_job_key():
    from jobagent.rules import same_job_key as key
    assert key("PACCAR", "Pricing & Sales Analytics Intern - Summer 2027") == key("Paccar", "Pricing & Sales Analytics, Intern")
    assert key("Port Authority of NY & NJ", "Risk Intern") == key("Port Authority NY NJ", "Summer Intern - Risk")
    assert key("W.W. Grainger", "CRM Intern - CRM") == key("Grainger", "CRM Intern (Summer 2027)")
    assert key("3M", "Risk Intern") != key("GE", "Risk Intern") and key("X", "Risk Intern") != key("Y", "Risk Intern")
    assert key("Acme", "Data Analyst Intern") != key("Acme", "Data Engineer Intern")
    assert key("Acme", "Summer Intern") == key("Acme", "Summer Intern") != key("Acme", "Data Intern")


def test_two_queued_rows_for_one_job_become_one(env):
    def job(title, url, stage, age, company="Acme"):
        p = _post(title, url, company=company, date_posted=int(time.time()) - age * 86400)
        env.db.upsert(p)
        jid = pipeline.job_id(url)
        env.db.update(jid, stage=stage)
        return jid
    new = job("Risk Intern - Summer 2027", "https://acme.com/1", "eligible", 1)
    fillable = job("Risk Intern", "https://boards.greenhouse.io/acme/jobs/1", "eligible", 5)
    sent = job("Data Intern", "https://acme.com/2", "applied", 9)
    again = job("Data Intern, Summer 2027", "https://boards.greenhouse.io/acme/jobs/2", "eligible", 1)
    skipped = job("Tax Intern", "https://acme.com/3", "skip", 1)
    restored = job("Tax Intern, 2027", "https://acme.com/4", "eligible", 2)
    for _ in range(2):  # and it stays that way on the next fetch
        pipeline.refilter(env.db)
        stages = {j: env.db.get(j)["stage"] for j in (new, fillable, sent, again, skipped, restored)}
        assert stages == {new: "duplicate", fillable: "eligible", sent: "applied", again: "duplicate",
                          skipped: "skip", restored: "eligible"}


def test_shortlist_lists_jobs_workday_did_not_let_us_read(env, tmp_path, monkeypatch):
    from jobagent import report
    monkeypatch.setattr(config, "SHORTLIST_DIR", tmp_path)
    env.db.upsert(_post("Risk Intern", "https://a.wd1.myworkdayjobs.com/x/job/y/1"))
    env.db.conn.execute("UPDATE jobs SET stage = 'pending', reason = 'Workday 限流，稍后再读'")
    pipeline.refilter(env.db)  # the next fetch doesn't forget it
    assert "还没读到职位描述（1 个）" in report.write_shortlist(env.db, 5).read_text(encoding="utf-8")


# ---------------------------------------------------------------- focus.required: the keywords decide, the score doesn't

def test_required_focus_decides_and_the_score_does_not(env, tmp_path, monkeypatch):
    from jobagent import report
    monkeypatch.setattr(config, "SHORTLIST_DIR", tmp_path)

    def job(title, stage, fit=None, source="Simplify"):
        env.db.upsert(_post(title, f"https://acme.com/{title}", source, company=title))
        env.db.update(jid := pipeline.job_id(f"https://acme.com/{title}"), stage=stage, fit=fit)
        return jid
    low, high = job("Risk Intern", "eligible", 5), job("SWE Intern", "eligible", 99)
    fresh, own, picked = job("QA Intern", "new"), job("Design Intern", "eligible", 50, "Manual"), job("Web Intern", "skip")
    stage = lambda j: env.db.get(j)["stage"]  # noqa: E731
    pipeline.refilter(env.db)
    assert (stage(low), stage(high), stage(fresh)) == ("eligible", "eligible", "pending")   # off by default
    env.settings["focus"] = {**FOCUS, "required": True}
    pipeline.mark(env.db, picked, "apply", None)
    for _ in range(2):
        pipeline.refilter(env.db)
        assert [stage(j) for j in (low, high, fresh, own, picked)] == ["eligible", "filtered", "filtered", "eligible", "eligible"]
    assert "Risk Intern" in report.write_shortlist(env.db, 1).read_text(encoding="utf-8")   # the cap hides nothing
    pipeline.mark(env.db, picked, "skip", None)
    assert pipeline.hand_picked(env.db) == []
