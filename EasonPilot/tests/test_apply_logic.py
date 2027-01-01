import pytest

import pytest
from jobagent.apply import answers
from jobagent.apply.answers import _deterministic, _sensitive_conflict
from jobagent.apply.forms import _search_terms, best_option, missing_required
from jobagent.apply.runner import read_credentials

PROFILE = {
    "name": {"first": "Alex", "last": "Rivera", "preferred": "Al"},
    "contact": {"email": "a@b.com", "phone": "(555) 010-0199", "address": {"country": "United States"}},
    "links": {"linkedin": "https://linkedin.com/in/x", "github": "https://github.com/x"},
}


def test_best_option():
    assert best_option("Yes", ["Yes", "No"]) == "Yes"
    assert best_option("No", ["Yes", "No, I do not require sponsorship"]) == "No, I do not require sponsorship"
    assert best_option("No", ["I am not a protected veteran", "Decline"]) is None  # "no" is not "not"
    assert best_option("United States", ["United States Minor Outlying Islands", "United States +1", "Canada +1"]) == "United States +1"
    assert best_option("Chicago", ["Chicago Heights, Illinois, United States", "Chicago, Illinois, United States"]) == \
        "Chicago, Illinois, United States"
    assert best_option("The University of Michigan", ["University of Michigan", "Michigan State University"]) == "University of Michigan"
    assert best_option("Master's", ["Bachelor's Degree", "Master's Degree", "Doctorate"]) == "Master's Degree"
    assert best_option("Asian", ["Asian (Not Hispanic or Latino)", "White"]) == "Asian (Not Hispanic or Latino)"
    assert best_option("", ["Yes"]) is None


def test_search_terms():
    assert _search_terms("The University of Michigan") == ["The University of Michigan", "University of Michigan"]
    assert _search_terms("Chicago") == ["Chicago"]


def test_sensitive_conflict():
    f = lambda label: {"label": label}  # noqa: E731
    assert _sensitive_conflict(f("Will you now or in the future require sponsorship?"), "No") is None
    assert _sensitive_conflict(f("Will you now or in the future require sponsorship?"), "Yes") is not None
    assert _sensitive_conflict(f("Are you legally authorized to work in the United States?"), "No") is not None
    assert _sensitive_conflict(f("Are you a U.S. citizen?"), "Yes") is not None
    assert _sensitive_conflict(f("Are you a U.S. citizen?"), "No") is None
    # compound / negated questions are left to the planner
    assert _sensitive_conflict(f("Are you authorized to work and will you not require sponsorship?"), "Yes") is None


def test_deterministic_identity_and_files():
    row = {"resume": "SDE"}
    mk = lambda kind, label, **kw: {"id": "x", "kind": kind, "label": label, **kw}  # noqa: E731
    assert _deterministic(mk("text", "First Name"), PROFILE, row).value == "Alex"
    assert _deterministic(mk("text", "Legal Last Name"), PROFILE, row).value == "Rivera"
    assert _deterministic(mk("text", "Name"), PROFILE, row).value == "Alex Rivera"
    assert _deterministic(mk("email", "Email"), PROFILE, row).value == "a@b.com"
    assert _deterministic(mk("text", "LinkedIn Profile"), PROFILE, row).value == "https://linkedin.com/in/x"
    assert _deterministic(mk("file", "Resume/CV"), PROFILE, row).value == "resume"
    assert _deterministic(mk("file", "Cover Letter"), PROFILE, row).value == ""
    assert _deterministic(mk("file", "Transcript", required=False), PROFILE, row).value == ""
    assert _deterministic(mk("file", "Transcript", required=True), PROFILE, row).value == "transcript"
    assert _deterministic(mk("text", "Why do you want to work here?"), PROFILE, row) is None


def test_phone_country_is_united_states():
    # An employer: the LLM picked "China +86" for the phone's country code from the citizenship
    row = {"resume": "SDE"}
    dial = ["China +86", "United States Minor Outlying Islands +1", "Canada +1", "United States +1"]
    assert _deterministic({"id": "x", "kind": "select", "label": "Country", "options": dial}, PROFILE, row).value == \
        "United States +1"
    assert _deterministic({"id": "x", "kind": "combobox", "label": "Phone Country Code", "options": ["+86 China", "+1 United States"]},
                          PROFILE, row).value == "+1 United States"
    assert _deterministic({"id": "x", "kind": "select", "label": "Country", "options": ["China", "United States", "Canada"]},
                          PROFILE, row).value == "United States"
    assert _deterministic({"id": "x", "kind": "combobox", "label": "Country"}, PROFILE, row).value == "United States"
    assert _deterministic({"id": "x", "kind": "select", "label": "Country of citizenship", "options": ["China"]}, PROFILE, row) is None


def test_missing_required():
    fields = [
        {"id": "a", "label": "First", "required": True, "value": "Alex"},
        {"id": "b", "label": "Auth", "required": True, "value": []},
        {"id": "c", "label": "Optional", "required": False, "value": ""},
    ]
    assert missing_required(fields) == ["Auth"]


def test_read_credentials(tmp_path):
    p = tmp_path / "c.txt"
    p.write_text("招聘网站注册账号\nemail: me@x.com\npassword: s3cret!\n", encoding="utf-8")
    assert read_credentials(p) == ("me@x.com", "s3cret!")
    assert read_credentials(tmp_path / "missing.txt") is None


def test_greenhouse_code_regex():
    import re
    pat = re.compile(r"(?i)(?:application|code)\s*:\s*([A-Za-z0-9]{8})\b")
    body = ("Security code for your application. Copy and paste this code into the security code field on your "
            "application: Ab3dE9xZ After you enter the code, resubmit your application.")
    assert pat.search(body).group(1) == "Ab3dE9xZ"


def test_workday_field_rules():
    row = {"resume": "SDE"}
    mk = lambda kind, label: {"id": "x", "kind": kind, "label": label}  # noqa: E731
    assert _deterministic(mk("text", "Phone Number"), PROFILE, row).value == "(555) 010-0199"
    assert _deterministic(mk("text", "Phone Extension"), PROFILE, row) is None
    assert _deterministic(mk("checkbox_single", "I have a preferred name"), PROFILE, row).value is False


def test_dispatcher_never_overshoots_and_keeps_companies_apart():
    from jobagent.apply.runner import _Dispatcher
    rows = [{"company": c, "id": str(i)} for i, c in enumerate(["A", "A", "B", "C", "D"])]
    d = _Dispatcher(rows, target=2, max_attempts=10, low_water=1)
    first, second = d.take(), d.take()
    assert {first["company"], second["company"]} == {"A", "B"}   # the second "A" waits while A is busy
    d.done(first, success=False)                                  # a failure frees a slot...
    third = d.take()
    assert third["company"] in {"A", "C"}
    d.done(second, success=True)
    d.done(third, success=True)                                   # ...and two successes reach the target
    assert d.take() is None and d.succeeded == 2


def test_dispatcher_stops_when_exhausted():
    from jobagent.apply.runner import _Dispatcher
    d = _Dispatcher([{"company": "A", "id": "1"}], target=5, max_attempts=10, low_water=1)
    r = d.take()
    d.done(r, success=False)
    d.no_more()
    assert d.take() is None


def test_dispatcher_requeues_transient_failures():
    from jobagent.apply.runner import _Dispatcher
    d = _Dispatcher([{"company": "A", "id": "1"}], target=1, max_attempts=1, low_water=1)
    d.no_more()
    r = d.take()
    assert d.may_retry(r)
    d.done(r, success=False, requeue=True)     # rate-limited: goes back, attempt not used up
    again = d.take()
    assert again is not None and again["id"] == "1"
    d.done(again, success=True)
    assert d.take() is None


def test_runner_tops_up_from_background_screening(tmp_path, monkeypatch):
    """While older jobs are screened in the background, jobs it passes join the queue after today's."""
    import threading
    import time
    from collections import Counter
    from contextlib import nullcontext
    from jobagent import config, pipeline
    from jobagent.apply import runner
    from jobagent.db import DB
    from jobagent.models import Posting
    from jobagent.rules import job_id
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runner, "SCREEN_POLL_SECONDS", 0)
    monkeypatch.setattr(runner, "BrowserSession", lambda *a, **k: nullcontext(object()))
    monkeypatch.setattr(runner, "read_credentials", lambda path: {})
    monkeypatch.setattr(runner.Mailbox, "from_env", staticmethod(lambda email: None))
    monkeypatch.setattr(runner, "_record", lambda db, row, out, mode: None)
    monkeypatch.setattr(pipeline, "score_fit", lambda db, llm=None: 0)
    monkeypatch.setattr(pipeline, "screen_pending", lambda db, *a, **k: pipeline.ScreenStats())
    applied = []
    monkeypatch.setattr(runner, "apply_job", lambda session, row, ctx: applied.append(row["company"])
                        or runner.Outcome("dry_run", "ok"))
    path = tmp_path / "jobs.db"
    db = DB(path)
    now = int(time.time())
    for name in ("Today", "Older"):
        db.upsert(Posting("Simplify", name, "SWE Intern", f"https://x.com/{name}", ["Chicago, IL"], "Software", now))
    db.update(job_id("https://x.com/Today"), stage="eligible")
    db.commit()

    def screen_older():  # the background screen passes "Older" a moment after applying has started
        time.sleep(0.5)
        other = DB(path)
        other.update(job_id("https://x.com/Older"), stage="eligible")
        other.commit()
        other.close()
        time.sleep(0.5)
    screening = threading.Thread(target=screen_older)
    screening.start()
    llm = type("FakeLLM", (), {"usage": Counter()})()
    results = runner._run_apply(db, "dry_run", 5, None, True, False, 1, llm, screening)
    assert applied == ["Today", "Older"]
    assert [o.status for _, o in results] == ["dry_run", "dry_run"]


def test_workday_activation_link_pattern():
    import re
    host = "zillow.wd5.myworkdayjobs.com"
    pat = re.compile(rf"(https://{re.escape(host)}/[^\s\"'<>]*?/activate/[^\s\"'<>]+)")
    body = ("Click this link https://zillow.wd5.myworkdayjobs.com/Zillow_Group_External/activate/abc123/?redirect=%2Fapply "
            "or visit https://other.wd1.myworkdayjobs.com/x/activate/zzz/")
    assert pat.search(body).group(1).startswith("https://zillow.wd5.myworkdayjobs.com/Zillow_Group_External/activate/abc123/")


def test_date_parts():
    from jobagent.apply.forms import date_parts
    assert date_parts("07/2026", "MM/YYYY") == ["07", "2026"]
    assert date_parts("Jul 2026", "MM/YYYY") == ["07", "2026"]
    assert date_parts("10/28/2026", "MM/DD/YYYY") == ["10", "28", "2026"]
    assert date_parts("2026-07-15", "MM/DD/YYYY") == ["07", "15", "2026"]
    assert date_parts("Sep 2022", "YYYY") == ["2022"]
    assert date_parts("Present", "MM/YYYY") is None
    assert date_parts("13/2025", "MM/YYYY") is None


def test_answer_cache_reuses_llm_answers(tmp_path, monkeypatch):
    from jobagent import config
    from jobagent.apply import answers
    from jobagent.apply.answers import plan
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")   # never touch data/
    monkeypatch.setattr(answers, "_shared", None)

    class FakeLLM:
        calls = 0

        def json_chat(self, system, user, max_tokens):
            FakeLLM.calls += 1
            return {"answers": {"a1": {"value": "No", "basis": "fact"}, "a2": {"value": "Engineer", "basis": "resume"},
                                "a3": {"value": "Analyst", "basis": "resume"}}}

    profile = config.profile()
    resume = config.ROOT / profile["resumes"]["SDE"]["pdf"]
    row = {"company": "X", "title": "Intern", "resume": "SDE"}
    q = {"id": "a1", "kind": "radio", "label": "Previously worked here?", "required": True,
         "options": ["Yes", "No"], "option_ids": ["o1", "o2"], "value": [], "nth": 0}
    t1 = {"id": "a2", "kind": "text", "label": "Job Title", "required": True, "value": "", "nth": 0}
    t2 = {"id": "a3", "kind": "text", "label": "Job Title", "required": True, "value": "", "nth": 1}
    cache: dict = {}
    first = plan([q, t1, t2], FakeLLM(), profile, row, resume, cache)
    assert FakeLLM.calls == 1 and [it.value for it in first.items] == ["No", "Engineer", "Analyst"]
    redrawn = [dict(q, id="b1"), dict(t1, id="b2"), dict(t2, id="b3")]   # same page drawn again: new ids
    again = plan(redrawn, FakeLLM(), profile, row, resume, cache)
    assert FakeLLM.calls == 1 and [it.value for it in again.items] == ["No", "Engineer", "Analyst"]


def test_the_same_words_under_another_question_are_asked_again(tmp_path, monkeypatch):
    """"Please Specify" under the source on page 1 and under the right to work on page 5."""
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)
    said = []

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            said.append("F-1" if "right to work" in user else "Online job board")
            return {"answers": {"t": {"value": said[-1], "basis": "fact"}}}

    profile, cache = config.profile(), {}
    resume, row = config.ROOT / profile["resumes"]["SDE"]["pdf"], {"company": "X", "title": "Intern", "resume": "SDE"}
    box = {"id": "t", "kind": "text", "label": "Please Specify", "required": True, "value": "", "nth": 0}
    under = lambda label: [{"id": "q", "kind": "combobox", "label": label, "value": "Other", "options": ["Other"]}, box]  # noqa: E731
    fill = lambda label: answers.plan([box], FakeLLM(), profile, row, resume, cache, page=under(label)).items[0].value  # noqa: E731
    asked = ("What brought you to this page?", "Which best describes your right to work?")
    assert [fill(q) for q in asked] == ["Online job board", "F-1"] and [fill(q) for q in asked] == ["Online job board", "F-1"]
    assert len(said) == 2  # the same page drawn again costs nothing


def test_a_box_that_shows_later_is_not_the_one_first_counted(tmp_path, monkeypatch):
    """A job's "End date" shows once "Is current position?" is No. Until then the first one of that name was the school's, and
    its answer was kept for "the first End date": the internship ended in 2027-12."""
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)
    asked = []

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            asked.append(user)
            return {"answers": {"job": {"value": "2026-07", "basis": "resume"}, "school": {"value": "2027-12", "basis": "fact"}}}

    profile, cache = config.profile(), {}
    resume, row = config.ROOT / profile["resumes"]["SDE"]["pdf"], {"company": "X", "title": "Intern", "resume": "SDE"}
    box = lambda i, nth: {"id": i, "kind": "text", "label": "Last day", "required": True, "value": "", "nth": nth}  # noqa: E731
    fill = lambda ask, page: [it.value for it in answers.plan(ask, FakeLLM(), profile, row, resume, cache, page=page).items]  # noqa: E731
    before, after = [box("school", 0), box("other", 1)], [box("job", 0), box("school", 1), box("other", 2)]
    assert fill(before[:1], before) == ["2027-12"] and fill(after[:1], after) == ["2026-07"] and len(asked) == 2
    assert fill(after[:1], after) == ["2026-07"] and fill(before[:1], before) == ["2027-12"] and len(asked) == 2


@pytest.mark.parametrize("label", ["End date month", "School term"])
def test_a_list_that_shows_later_is_not_the_one_first_counted_either(tmp_path, monkeypatch, label):
    """The same with lists. Their answers are kept for other jobs too, by the same count, and the wrong one came back from there."""
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)
    asked = []

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            asked.append(user)
            return {"answers": {"job": {"value": "July", "basis": "resume"}, "school": {"value": "December", "basis": "fact"}}}

    profile = config.profile()
    resume, row = config.ROOT / profile["resumes"]["SDE"]["pdf"], {"company": "X", "title": "Intern", "resume": "SDE"}
    box = lambda i, nth: {"id": i, "kind": "select", "label": label, "options": ["July", "December"], "required": True, "value": "", "nth": nth}  # noqa: E731
    fill = lambda ask, page, cache: [it.value for it in answers.plan(ask, FakeLLM(), profile, row, resume, cache, page=page).items]  # noqa: E731
    before, after, cache = [box("school", 0)], [box("job", 0), box("school", 1)], {}
    assert fill(before, before, cache) == ["December"] and fill(after[:1], after, cache) == ["July"] and len(asked) == 2
    assert fill(after[:1], after, cache) == ["July"] and len(asked) == 2  # the same page drawn again costs nothing
    if label.startswith("End date"):  # whose date it is, only its own page tells: at the next employer the only one is a job's
        assert fill([box("job", 0)], [box("job", 0)], {}) == ["July"]


def test_rate_limiter_backs_off_and_recovers():
    from jobagent.llm import _RateLimiter
    lim = _RateLimiter(0.5)
    lim.slow_down()
    lim.slow_down()
    assert lim.interval > 2.0
    for _ in range(50):
        lim.speed_up()
    assert lim.interval == 2.0


def test_sensitive_conflict_ignores_other_countries():
    f = {"label": "Do you hold Legal Permanent Resident Status in a country outside the US?"}
    assert _sensitive_conflict(f, "Yes") is None
    assert _sensitive_conflict({"label": "Are you a U.S. permanent resident?"}, "Yes") is not None


def test_shared_cache_serves_other_jobs(tmp_path, monkeypatch):
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)

    class FakeLLM:
        calls = 0

        def json_chat(self, system, user, max_tokens):
            FakeLLM.calls += 1
            return {"answers": {"g1": {"value": "Male", "basis": "fact"}, "t1": {"value": "N/A", "basis": "default"}}}

    profile = config.profile()
    resume = config.ROOT / profile["resumes"]["SDE"]["pdf"]
    gender = {"id": "g1", "kind": "select", "label": "Gender", "required": True, "options": ["Male", "Female"], "value": "", "nth": 0}
    other = {"id": "t1", "kind": "select", "label": "If you selected Other above, specify", "required": False,
             "options": ["N/A", "Other"], "value": "", "nth": 0}
    answers.plan([gender, other], FakeLLM(), profile, {"company": "A", "title": "x"}, resume, {})
    assert FakeLLM.calls == 1
    answers.plan([dict(gender, id="g9")], FakeLLM(), profile, {"company": "B", "title": "y"}, resume, {})
    assert FakeLLM.calls == 1                                    # another job: gender comes from the shared cache
    answers.plan([dict(other, id="t9")], FakeLLM(), profile, {"company": "B", "title": "y"}, resume, {})
    assert FakeLLM.calls == 2                                    # follow-up questions are never shared


def test_other_followup_gets_na():
    from jobagent import config
    from jobagent.apply import answers

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"answers": {"x": {"value": "__UNKNOWN__", "basis": "unknown"}}}

    profile = config.profile()
    f = {"id": "x", "kind": "text", "label": "If you selected Other, please specify below:", "required": True, "value": "", "nth": 0}
    p = answers.plan([f], FakeLLM(), profile, {"company": "A", "title": "x"}, config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    assert not p.unknown and p.items[0].value == "N/A"



def test_required_gpa_box_without_a_gpa_gets_the_profile_placeholder(tmp_path, monkeypatch):
    # An employer' Workday made "Education 1 — Overall Result (GPA)" required for a school with no GPA yet
    import copy
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"answers": {"g": {"value": "", "basis": "fact"}, "o": {"value": "", "basis": "fact"}}}

    profile = copy.deepcopy(config.profile())
    resume = config.ROOT / profile["resumes"]["SDE"]["pdf"]
    req = {"id": "g", "kind": "text", "label": "Education 1 — Overall Result (GPA)", "required": True, "value": "", "nth": 0}
    opt = dict(req, id="o", required=False)
    p = answers.plan([req, opt], FakeLLM(), profile, {"company": "A", "title": "x"}, resume, {})
    assert p.unknown == ["Education 1 — Overall Result (GPA)"] and not p.items   # no placeholder set: your call
    profile["defaults"]["gpa_if_required"] = "N/A"
    p = answers.plan([dict(req, id="g"), dict(opt, id="o")], FakeLLM(), profile, {"company": "B", "title": "y"}, resume, {})
    assert not p.unknown and [(it.field["id"], it.value) for it in p.items] == [("g", "N/A")]   # optional one stays blank
    assert "(a required one: 'N/A')" in answers.facts_text(profile)


@pytest.mark.parametrize("label, asks", [
    ("Have you ever filed an application with us before?", True), ("Have you previously submitted an application to Acme?", True),
    ("Have you completed an application here in the past?", True), ("Have you applied with us before?", True),
    ("Have you applied on any previous occasions for employment in any capacity with Micron?", True),  # Micron: went to the planner, which left it open
    ("Have you ever filed a complaint?", False), ("Have you ever completed a mobile application project?", False),
    ("Date the application was submitted", False)])
def test_filing_an_application_is_applying(label, asks):
    # The form stopped at this one, a No for the history to give
    from jobagent.apply.answers import _APPLIED_BEFORE, norm
    assert bool(_APPLIED_BEFORE.search(norm(label))) is asks


@pytest.mark.parametrize("label, asks", [
    ("Have you applied machine learning in a project before? If yes, please describe.", False), ("Have you applied data analysis tools in the past? If so, which ones?", False),
    ("Have you ever applied statistical methods at work?", False), ("Have you ever applied for an H-1B visa?", False),
    ("Have you previously applied for U.S. permanent residence? If yes, please explain.", False), ("Have you ever applied for employment authorization (EAD)?", False),
    ("Have you ever applied for a security clearance? If yes, give the date.", False), ("Have you ever filed an application for unemployment benefits?", False),
    ("Please select all that apply: I have previously worked with SQL", False), ("Have you ever applied under a different name?", False),
    ("Have you ever applied for an international student visa?", False), ("Have you ever applied for work at Visa?", True),
    ("Have you previously applied with us? If yes, under what name and which position?", True), ("Have you ever applied for employment with, or been employed by, Acme?", True),
    ("Have you ever applied for work at Acme?", True), ("Have you applied to Visa in the past?", True), ("Have you applied for a position at Visa before?", True),
    ("Have you previously applied/interviewed with Acme?", True), ("Have you ever applied for a role that needs a security clearance with us?", True),
    ("Have you applied to this role or another role at Acme within the last 12-18 months?", True), ("Have you previously applied, or been referred, to Acme?", True)])
def test_only_an_application_to_the_employer_is_answered_from_the_record(label, asks, tmp_path, monkeypatch):
    # with "If yes, …" behind them, the first two got the record's No; visas and clearances are the applicant's to say
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    got = answers._deterministic({"id": "q", "kind": "radio", "label": label, "options": ["Yes", "No"], "value": "", "nth": 0}, config.profile(), {"company": "New Corp", "title": "Intern", "resume": "SDE"})
    assert (got and got.value) == ("No" if asks else None)


def test_one_employer_one_key():
    from jobagent.history import company_key as key
    # the same job went to an employer twice: the second list had "LP" after the name
    assert key("Stevens Capital Management LP") == key("Stevens Capital Management, L.P.".replace("L.P.", "LP")) == key("Stevens Capital Management")
    assert key("Hubbell Incorporated / Hubbell Utility Solutions") == key("Hubbell") and key("Schonfeld Strategic Advisors") == key("Schonfeld")
    assert key("Samsung Research America") != key("Samsung") and key("Tapestry Energy") != key("Tapestry") and key("Co") == "co"
    assert key("Samsung Semiconductor") != key("Samsung")  # one careers page, but the phone company is another (manager.employer counts the page)
    assert key("SCM") == key("Stevens Capital Management LP") and key("Port Authority of NY & NJ") == key("Port Authority NY NJ")


def test_applied_before_comes_from_the_history(tmp_path, monkeypatch):
    # An employer: "Have you applied … within the past 6 months?" got "No" two weeks after the agent applied there
    from datetime import datetime, timedelta
    from jobagent import config, history
    from jobagent.apply import answers
    csv_path = tmp_path / "applications.csv"
    monkeypatch.setattr(config, "APPLICATIONS_CSV", csv_path)
    recent, old = datetime.now() - timedelta(days=13), datetime.now() - timedelta(days=400)
    history.append(csv_path, [
        {"申请时间": recent.strftime("%Y-%m-%d %H:%M"), "公司名称": "Example Foundries", "岗位名称": "A", "状态": "已提交"},
        {"申请时间": old.strftime("%Y-%m-%d %H:%M"), "公司名称": "Old Corp", "岗位名称": "B", "状态": "已提交"},
        {"申请时间": recent.strftime("%Y-%m-%d %H:%M"), "公司名称": "Failed Inc", "岗位名称": "C", "状态": "失败"}])
    profile = config.profile()
    yn = lambda label, company: answers._deterministic(  # noqa: E731
        {"id": "q", "kind": "radio", "label": label, "options": ["Yes", "No"], "value": [], "nth": 0},
        profile, {"company": company, "title": "Intern", "resume": "SDE"})
    assert yn("Have you applied to EXAMPLE FOUNDRIES within the past 6 months?", "Example Foundries").value == "Yes"
    assert yn("Have you ever applied with Old Corp previously?", "Old Corp").value == "Yes"
    assert yn("Have you applied to Example Foundries before?", "Example Foundries Inc.").value == "Yes"  # the other way to write it
    assert yn("Have you applied to Old Corp within the past 6 months?", "Old Corp").value == "No"   # outside the window
    assert yn("Have you applied for a job with us before?", "Failed Inc").value == "No"   # only submissions count
    # Several employers: the reminder after the question says "when", which is not asking when
    cycle = "Have you applied to this role or another internship role at {} within this recruiting cycle? As a reminder, if you have already applied, you may reapply when the next season begins in 2027."
    assert yn(cycle.format("Example Foundries"), "Example Foundries").value == "Yes" and yn(cycle.format("Failed Inc"), "Failed Inc").value == "No"
    assert yn("When have you applied to us within this recruiting cycle?", "Example Foundries") is None
    assert yn("At the time of applying, are you 18 years of age or older?", "Example Foundries") is None
    prefilled = {"id": "q", "kind": "select", "label": "Have you applied to us within the past 6 months?", "options": [],
                 "value": "No", "nth": 0}   # a pre-filled Workday dropdown: no options read
    assert answers._deterministic(prefilled, profile, {"company": "Example Foundries", "title": "x"}).value == "Yes"


def test_a_no_needs_no_name_and_a_yes_says_what_was_sent(tmp_path, monkeypatch):
    # First American: "Have you previously applied …? If yes, under what name and which position?" was left open although
    # nothing had gone there. An employer: "Yes", and "If yes, please explain" stayed empty.
    from jobagent import config, history
    from jobagent.apply import answers
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    monkeypatch.setattr(config, "settings", lambda: {"applying": {"hold_companies": ["Held Corp"]}})
    history.append(config.APPLICATIONS_CSV, [
        {"申请时间": "2026-12-26 14:05", "公司名称": "Example Motors", "岗位名称": "Data Intern", "状态": "已提交"},
        {"申请时间": "2026-12-03 09:00", "公司名称": "Example Motors Inc.", "岗位名称": "IT Intern", "状态": "已提交"},
        {"申请时间": "2026-12-27 10:00", "公司名称": "Example Motors", "岗位名称": "Not sent", "状态": "失败"},
        {"申请时间": "2025-01-05 10:00", "公司名称": "Old Motors", "岗位名称": "IT Intern", "状态": "已提交"}])
    assert answers.applied_note("Example Motors") == "December 3, 2026: IT Intern; December 26, 2026: Data Intern"
    assert [t for _, t in history.sent_to(config.APPLICATIONS_CSV, "Example Motors")] == ["IT Intern", "Data Intern"]
    assert len(history.submitted_to(config.APPLICATIONS_CSV, "Example Motors")) == 2
    assert answers.applied_fact("Example Motors").endswith("Example Motors: December 3, 2026: IT Intern; December 26, 2026: Data Intern")
    assert answers.applied_fact("New Corp").endswith(": none") and answers.applied_fact("Held Corp").endswith("outside this program")

    profile, asked = config.profile(), "Have you previously applied with {}? If yes, under what name and which position?"
    def pick(label, company, options=("Yes", "No")):
        got = answers._deterministic({"id": "q", "kind": "select", "label": label, "options": list(options), "value": "", "nth": 0},
                                     profile, {"company": company, "title": "Intern", "resume": "SDE"})
        return got and got.value
    assert pick(asked.format("New Corp"), "New Corp") == "No"
    assert pick(asked.format("Example Motors"), "Example Motors") is None                      # a Yes has to say more: not decided here
    assert pick(asked.format("New Corp"), "New Corp", ("Yes, as an intern", "Yes, full time", "No")) is None
    assert pick(asked.format("New Corp"), "New Corp", ()) is None
    assert pick("When have you applied to us before?", "New Corp") is None and pick("Which jobs have you applied for in the past?", "New Corp") is None

    ask = {"id": "a", "kind": "radio", "label": "Have you previously applied for a position at SIA?", "options": ["Yes", "No"], "value": "", "nth": 0}
    box = {"id": "b", "kind": "textarea", "label": "If yes, please explain:", "options": [], "value": "", "nth": 0}
    said = lambda fields, company: {k: it.value for k, it in answers._applied_details(fields, {"company": company}).items()}  # noqa: E731
    assert said([ask, box], "Example Motors") == {"b": "Applied before: December 3, 2026: IT Intern; December 26, 2026: Data Intern"}
    assert said([ask, box], "New Corp") == {} and said([ask, box], "Held Corp") == {}
    assert said([ask, dict(box, label="If yes, who referred you?")], "Example Motors") == {}
    assert said([dict(ask, label="Have you ever been convicted of a crime?"), box], "Example Motors") == {}   # another question's details
    assert said([ask, dict(ask, id="c", label="Are you over 18?"), box], "Example Motors") == {}               # not right under it
    for other in ("Have you ever applied for an H-1B visa?", "Have you applied machine learning in a project before?"):
        assert said([dict(ask, label=other), box], "Example Motors") == {}
    for label in ("If yes, list location and supervisor", "If yes, please provide your candidate ID", "If yes, what was the outcome?", "If yes, date (MM/DD/YYYY)", "If so, how many times?"):
        assert said([ask, dict(box, label=label)], "Example Motors") == {}, label                               # nothing the record says
    for label in ("If yes, when and what position?", "If yes, please give the date(s) and details:", "If so, for which job?", "If yes:",
                  'If "Yes", please provide dates and position(s):', "If “yes”, when?"):  # Chartway put N/A beside a Yes
        assert said([ask, dict(box, label=label)], "Example Motors"), label
    chartway = dict(ask, label="Have you previously applied for employment to Chartway?")
    assert said([chartway, dict(box, label='If "Yes", please provide dates and position(s):')], "Example Motors")
    assert said([ask, dict(box, maxlength=60)], "Example Motors") == {"b": "Applied before: December 26, 2026: Data Intern"}   # the latest that fit
    assert said([ask, dict(box, maxlength=30)], "Example Motors") == {}
    # "N/A" beside a Yes that was about an application
    both = dict(ask, label="Have you previously worked for or applied for a position with the Company, in any of our locations?")
    when = dict(box, label="Please explain when and, if employed, in what capacity")
    monkeypatch.setattr(answers, "rules_for", lambda label, company=None: ["No"] if "worked for" in label else [])
    assert said([both, when], "Example Motors") == {"b": "Applied before: December 3, 2026: IT Intern; December 26, 2026: Data Intern. Never employed by the company"}
    assert said([both, dict(when, maxlength=80)], "Example Motors") == {"b": "Applied before: December 26, 2026: Data Intern. Never employed by the company"}
    assert said([both, dict(box, label="Please explain when")], "Example Motors") == {"b": "Applied before: December 3, 2026: IT Intern; December 26, 2026: Data Intern"}
    assert said([both, when], "New Corp") == {} and said([dict(ask, label="Have you ever been convicted of a crime?"), when], "Example Motors") == {}
    for said_of_work in ([], ["Yes: an internship in 2023"], ["No", "Yes, in 2023"], ["Not sure"]):    # whether he worked there isn't known
        monkeypatch.setattr(answers, "rules_for", lambda label, company=None, a=said_of_work: a)
        assert said([both, when], "Example Motors") == {}
    lately = dict(ask, label="Have you applied for a position here within the past 6 months?")
    assert said([ask, box], "Old Motors") and said([lately, box], "Old Motors") == {}                          # the second is answered No


def test_unknown_in_a_box_list_is_a_question_and_an_unlisted_school_takes_other(tmp_path, monkeypatch):
    # An employer: "on-site, hybrid and/or remote?" boxes came back ["__UNKNOWN__"] and were "ticked" (a failure, not a
    # question); an employer's Lever school list lacks the school and says to pick "Other (School Not Listed)"
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"answers": {"w": {"value": ["__UNKNOWN__"], "basis": "unknown"},
                                "s": {"value": "The University of Michigan", "basis": "fact"}}}

    profile = config.profile()
    work = {"id": "w", "kind": "checkbox", "label": "Would you prefer to work on-site, hybrid and/or remote only?",
            "required": True, "options": ["On-site", "Hybrid", "Remote only"], "value": [], "nth": 0}
    school = {"id": "s", "kind": "select", "label": "Which university are you currently attending?", "required": True,
              "options": ["Harvard University", "Other (School Not Listed)"], "value": "", "nth": 0}
    p = answers.plan([work, school], FakeLLM(), profile, {"company": "A", "title": "x"},
                     config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    assert p.unknown == [work["label"] + "（选项：On-site / Hybrid / Remote only）"]
    assert [(it.field["id"], it.value) for it in p.items] == [("s", "Other (School Not Listed)")]

def _fake_llm(monkeypatch, behaviour):
    """An LLM whose slots call `behaviour(model, key_no)` instead of the network."""
    from types import SimpleNamespace
    from jobagent import config, llm as llm_mod
    monkeypatch.setattr(config, "llm_credentials", lambda: (["k1", "k2"], "http://x", "primary"))
    monkeypatch.setattr(config, "settings", lambda: {"llm": {"fallback_models": ["backup"]}})
    client = llm_mod.LLM(rps=1000)
    for s in client.slots:
        def create(s=s, **kw):
            behaviour(s.model, s.key_no, kw)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": "%s"}' % s.model))])
        s.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return client


def _api_error(cls, message: str):
    e = cls.__new__(cls)          # skip the SDK constructor (it wants a real HTTP response)
    e.args = (message,)
    return e


def _rate_limit():
    from openai import RateLimitError
    return _api_error(RateLimitError, "inference exceeds tpm/rpm limit")


def test_llm_prefers_primary_model(monkeypatch):
    client = _fake_llm(monkeypatch, lambda m, k, kw: None)
    assert client.json_chat("s", "u") == {"ok": "primary"}


def test_llm_falls_back_when_primary_is_rate_limited(monkeypatch):
    def behaviour(model, key, kw):
        if model == "primary":
            raise _rate_limit()
    client = _fake_llm(monkeypatch, behaviour)
    assert client.json_chat("s", "u") == {"ok": "backup"}
    assert client.usage == {"backup": 1}
    assert all(s.cool_until > 0 for s in client.slots if s.model == "primary")   # both primary keys cool down


def test_llm_retries_with_temperature_one(monkeypatch):
    from openai import BadRequestError

    def behaviour(model, key, kw):
        if kw["temperature"] != 1.0:
            raise _api_error(BadRequestError, "field Temperature invalid, only 1 is allowed for this model")
    client = _fake_llm(monkeypatch, behaviour)
    assert client.json_chat("s", "u") == {"ok": "primary"}


def test_veteran_claims_are_conflicts():
    f = {"label": "Please select the veteran status which most accurately describes how you identify yourself"}
    assert _sensitive_conflict(f, "I identify as a veteran, just not a protected veteran")
    assert _sensitive_conflict(f, "I identify as one or more of the classifications of protected veteran")
    assert _sensitive_conflict(f, "I am not a veteran") is None
    assert _sensitive_conflict(f, "I am not a protected veteran") is None


def test_already_applied_detection():
    from jobagent.apply.adapters import Adapter
    from jobagent.apply.forms import Snapshot
    snap = lambda t: Snapshot([], [], [], False, "", "", t, [])   # noqa: E731
    a = Adapter()
    assert a.already_applied(snap("Summer 2027 Intern You applied for this job on October 27, 2026. View Application")) == "October 27, 2026"
    assert a.already_applied(snap("Innovation Intern You've already applied for this job. View My Applications")) == ""
    assert a.already_applied(snap("You already applied for this position. Back to Job Listings")) == ""  # An employer
    for other in ("If you already applied for this position, sign in", "Have you already applied for this position? Sign in", "Unless you already applied for this position, click Apply."):
        assert a.already_applied(snap(other)) is None, other
    assert a.already_applied(snap("Apply now to join our team")) is None
    assert a.already_applied(snap("If you have already applied for this position during the current recruitment season "
                                  "and were not selected, you may reapply")) is None  # An employer job description


def test_llm_retries_empty_reply_on_another_model(monkeypatch):
    client = _fake_llm(monkeypatch, lambda m, k, kw: None)
    from types import SimpleNamespace
    for s in client.slots:
        if s.model == "primary":
            s.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
                create=lambda **kw: SimpleNamespace(model="primary", choices=[SimpleNamespace(
                    finish_reason="length", message=SimpleNamespace(content=""))]))))
    assert client.json_chat("s", "u") == {"ok": "backup"}


def test_cpt_is_not_permission_to_work_for_any_employer():
    """"authorized to work?" Yes, "for any employer?" No. "No" used to be stopped as a contradiction."""
    import copy
    from jobagent import config
    from jobagent.apply import answers
    p = copy.deepcopy(config.profile())
    p["work_authorization"]["authorized_for_any_employer"] = False
    check = lambda label, value: answers._sensitive_conflict({"label": label}, value, p)  # noqa: E731
    for label in ("Are you legally authorized to work in the United States for any employer?", "Are you legally authorized to work for any U.S Employer?",
                  "Are you currently authorized to work for all employers in the United States on a full-time basis?", "Are you authorized to work with any employers in the US now?",
                  "Are you authorized to work for any employer in the U.S. without sponsorship?"):
        assert check(label, "No") is None and check(label, "Yes"), label
    plain = "Are you legally authorized to work in the United States?"
    assert check(plain, "Yes") is None and check(plain, "No")
    assert check("Are you legally authorized to work in this country?", "I am authorized to work in this country for any employer")
    # "any company" is any employer, and "No" was stopped
    textron = "Do you have the legal right to reside and work for any company in the country in which this position is located? (proof of citizenship or resident alien status will be required upon hire)."
    rest = "I have the legal right to reside and work in the country in which this position is located."
    assert check(textron, f"Yes, {rest}") and check(textron, f"No, {rest.replace('have', 'do not have')}") is None
    for other in ("Are you authorized to work in the United States? We don't work with any company that supplies workers.", "Are you legally authorized to work in the United States? (This applies to all companies of the group.)"):
        assert check(other, "Yes") is None and check(other, "No"), other


def test_permanent_authorization_expects_no():
    f = {"label": "Are you legally authorized to work permanently in the United States?"}
    assert _sensitive_conflict(f, "No") is None
    assert _sensitive_conflict(f, "Yes") is not None
    assert _sensitive_conflict({"label": "Are you legally authorized to work in the United States?"}, "Yes") is None


def test_school_email_is_deterministic():
    from jobagent import config
    p = config.profile()
    it = _deterministic({"id": "e", "kind": "text", "label": "Please provide your university email address."}, p, None)
    assert it is not None and it.value == p["contact"]["school_email"]
    it = _deterministic({"id": "e", "kind": "email", "label": "Email"}, p, None)
    assert it.value == p["contact"]["email"]


def test_daily_report_lists_manual_links(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from jobagent import daily
    from jobagent.apply.runner import Outcome
    from jobagent.pipeline import FetchStats, ScreenStats
    monkeypatch.setattr(daily, "REPORT_DIR", tmp_path)

    class FakeDB:
        def rows(self, where, **kw):
            return []
    job = lambda i, c, t: {"id": i, "company": c, "title": t, "url": f"https://jobs.example/{i}"}  # noqa: E731
    results = [
        (job("a1", "Acme Robotics", "ML Intern"), Outcome("submitted", "提交成功")),
        (job("b2", "Beta Corp", "AI Intern"), Outcome("blocked", "有必填题答不了：Do you have a driver's license?（可在 config/answers.yaml 补充答案后重新排队）")),
        (job("c3", "Gamma", "SWE Intern"), Outcome("failed", "页面上没有找到申请表")),
        (job("d4", "Delta", "Research Intern"), Outcome("skip", "需要开放式回答：Why us?")),
        (job("e5", "Gamma", "Data Intern"), Outcome("failed", "点了下一步但一直停在同一页")),
    ]
    emails = [(datetime.now(timezone.utc), "gamma@myworkday.com", "Thank you for applying to Gamma")]
    path = daily.write_report(FakeDB(), FetchStats(per_source={"Simplify": 10}, new=3), ScreenStats(attempted=3),
                              results, emails, datetime.now(timezone.utc), None)
    text = path.read_text()
    assert "[Beta Corp — AI Intern](https://jobs.example/b2)" in text
    assert "Do you have a driver's license?（Beta Corp）" in text
    assert "邮箱里有这家公司的确认信" in text and "[Gamma — SWE Intern]" in text   # failed, but Gamma emailed
    assert "[Delta — Research Intern](https://jobs.example/d4)" in text             # essay list
    assert "- Acme Robotics — ML Intern" in text


def test_other_country_and_dhs_questions_are_not_conflicts():
    hpe = {"label": "For any of the countries listed below: Are you a citizen or have a passport, or permanent residency?"}
    assert _sensitive_conflict(hpe, "YES") is None
    toyota = {"label": "Are you required to be authorized by the Department of Homeland Security (DHS), e.g. an EAD, to work?"}
    assert _sensitive_conflict(toyota, "Yes") is None
    assert _sensitive_conflict({"label": "Are you a U.S. citizen or permanent resident?"}, "Yes") is not None


@pytest.mark.parametrize("label, note, right", [
    ("Do you now or in the future require sponsorship for employment visa status?", "(e.g., H-1B, TN, E-3, F-1 visa status)", "Yes"),   # Matic Robots
    ("Will you need F&G to sponsor you for a visa to work legally in the United States in the future?", "* Candidates eligible to renew employment authorization without employer sponsorship, such as "
     "beneficiaries of DACA, should answer “No”. ** Candidates currently authorized to work on an F-1 visa’s optional practical training should answer “Yes\".", "Yes"),
    ("Will you now, or in the future, require sponsorship to work in the USA?", "If you are on H1B, F1, OPT, EAD, or similar status, you should answer yes.", "Yes"),
    ("Will you require a work sponsorship now or in the future? (For example: H1-B, Student Sponsorship, etc.)", "", "Yes"),   # Choice Bank
    ("Will you now or in the future require sponsorship for employment visa status?", "including H-1B, E-3, or I-140 / Adjustment of Status portability", "No"),
    ("Will you now or in the future require sponsorship for employment visa status?", "", "No")])
def test_small_print_that_counts_f1_as_sponsorship(label, note, right):
    """A question that names F-1 itself is answered Yes. The right answer was stopped, the wrong one went through."""
    from jobagent import config
    p = {**config.profile()}
    p["work_authorization"] = {**p["work_authorization"], "requires_sponsorship_now_or_future": False, "requires_sponsorship_now": False, "requires_sponsorship_undated": False,
                               "f1_counts_when_named": True, "cpt_counts_when_named": True, "ask_future_sponsorship": False}
    wrong = {"Yes": "No", "No": "Yes"}[right]
    assert _sensitive_conflict({"label": label, "note": note}, right, p) is None and _sensitive_conflict({"label": label, "note": note}, wrong, p)


def test_what_is_not_a_question_about_citizenship_or_sponsorship():
    assert _sensitive_conflict({"label": "Would you be willing to provide further information as requested by our immigration counsel to help assess our ability to accommodate your request for sponsorship?"}, "Yes") is None
    either = "Only U.S. Citizens or individuals who have a legal right to work in the U.S. are eligible. Do you?"   # Halifax Health
    assert _sensitive_conflict({"label": either}, "Yes") is None
    assert _sensitive_conflict({"label": "Are you a U.S. citizen?"}, "Yes") and _sensitive_conflict({"label": "Do you have the legal right to work in the United States?"}, "No")
    proof = "If hired can you present evidence of your U.S. citizenship or proof of your legal right to live and work in this country?"   # Allen Lund
    assert _sensitive_conflict({"label": proof}, "Yes") is None and _sensitive_conflict({"label": proof}, "No")
    assert _sensitive_conflict({"label": "Can you present evidence of your U.S. citizenship?"}, "Yes")
    for asks in ("Are you a U.S. citizen? You will be asked for proof of your citizenship or right to work when hired.",   # still asks it
                 "Are you a U.S. citizen? Only citizens or individuals with a right to work are hired."):
        assert _sensitive_conflict({"label": asks}, "Yes") and _sensitive_conflict({"label": asks}, "No") is None, asks
    for abroad in ("Do you have the right to live and work in the UK?", "Do you have the legal right to work in Canada?", "Are you authorized to work in Canada?"):
        assert _sensitive_conflict({"label": abroad}, "No") is None, abroad
    assert _sensitive_conflict({"label": "Do you have the right to live and work in the United States or Canada?"}, "No")


def test_a_contract_that_stands_in_the_way_is_no_work_permit():
    """"No" to this was stopped as if the applicant weren't allowed to work in the U.S."""
    asks = ("Are you currently party to any employment, consulting or personal services agreement that (i) restricts your right to terminate such agreements "
            "or (ii) restricts your right to work for Sandisk immediately upon hire?")
    assert _sensitive_conflict({"label": asks}, "No") is None
    for permit in ("Do you have the right to work for Acme in the United States?", "Do you have the legal right to work in the United States?", "Do you have the right to work for Acme?",
                   "Under the agreement, does anything limit your right to work for Acme in the U.S.?"):
        assert _sensitive_conflict({"label": permit}, "No"), permit  # still compared with the profile
    both = "Are you authorized to work in the U.S., and does any agreement restrict your right to work for Acme?"
    assert _sensitive_conflict({"label": both}, "No")


def test_a_stopped_legal_question_is_shown_whole():
    label = "Are you a U.S. citizen or permanent resident? " + "This position requires access to export controlled technology. " * 4
    assert label[:300] in _sensitive_conflict({"label": label}, "Yes")


def _resume_data():
    return {
        "experience": [
            {"company": "Acme Cloud", "title": "AI Engineer Intern", "location": "Seattle", "start": "2026-07", "end": "2026-08",
             "bullets": ["Built an agent.", "Shipped a skill."]},
            {"company": "Globex", "title": "Technology Consultant Trainee", "location": "Toronto", "start": "2026-01",
             "end": "present", "bullets": ["Co-developed a framework."]},
        ],
        "education": [
            {"school": "The University of Michigan", "degree": "M.S. in Computer Science", "level": "master",
             "field": "Computer Science", "start": "2026-09", "end": "2028-03", "gpa": ""},
        ],
        "skills": {"AI & ML": ["PyTorch", "LangChain"], "Languages": ["Python", "Java", "TypeScript", "C"]},
    }


def test_resume_fill_workday_experience_page():
    from jobagent.apply.resume_fill import resolve
    f = lambda i, kind, label, nth=0, **kw: {"id": i, "kind": kind, "label": label, "nth": nth, "value": "", **kw}  # noqa: E731
    fields = [
        f("t1", "text", "Job Title"), f("c1", "text", "Company"), f("l1", "text", "Location"),
        f("cur1", "checkbox_single", "I currently work here"),
        f("d1", "date_parts", "Work Experience 1 — From", format="MM/YYYY"),
        f("e1", "date_parts", "Work Experience 1 — To (Actual or Expected)", format="MM/YYYY"),
        f("r1", "textarea", "Role Description"),
        f("t2", "text", "Job Title", 1), f("c2", "text", "Company", 1),
        f("cur2", "checkbox_single", "I currently work here", 1),
        f("e2", "date_parts", "Work Experience 2 — To", format="MM/YYYY"),
        f("sk", "combobox", "Type to Add Skills", prompt=True, options=[]),
        f("q", "radio", "Are you 18 or older?", options=["Yes", "No"]),
    ]
    got = resolve(fields, _resume_data())
    assert got["t1"] == "AI Engineer Intern" and got["c1"] == "Acme Cloud" and got["l1"] == "Seattle"
    assert got["cur1"] is False and got["d1"] == "2026-07" and got["e1"] == "2026-08"
    assert got["r1"] == "• Built an agent.\n• Shipped a skill."
    assert got["t2"] == "Technology Consultant Trainee" and got["c2"] == "Globex" and got["cur2"] is True
    assert "e2" not in got                       # still working there: no end date
    assert got["sk"] == "Python, Java, TypeScript, PyTorch, LangChain"
    assert "q" not in got                        # not a resume question: left to the LLM


@pytest.mark.parametrize("labels, want", [
    # Several employers: the page's first "City" is the applicant's own address, and got the first job's city
    ("Street Address|City*|Country*|State*|Zip Code|Company|Position title", {}),
    ("Country*|Phone Number|City*|Position Title|Employer Name|City|Confirm Email Address|Position Title|Employer Name|City", {5: "Seattle", 9: "Springfield"}),
    ("Company|Title|City|Company|Title|City", {2: "Seattle", 5: "Springfield"}),
    ("Title|Company|City|Title|Company|Current Address|City*|Zip Code", {2: "Seattle"}),  # below the jobs, and the last one has no city
    ("School|Degree|State|School|Degree|Address|City*|State*", {2: "MI"}),
])
def test_the_applicants_own_city_is_not_a_jobs(labels, want):
    from jobagent.apply.resume_fill import resolve
    fields, seen = [], {}
    for i, l in enumerate(labels.split("|")):  # "*": the applicant's own
        l = l.rstrip("*")
        fields.append({"id": i, "kind": "select" if l == "State" else "text", "label": l, "nth": seen.get(l, 0), "value": "", "options": ["IL", "MI", "OH"]})
        seen[l] = seen.get(l, 0) + 1
    data = {"experience": [{"company": "Acme", "title": "Analyst", "location": "Seattle, WA"},
                           {"company": "Globex", "title": "Trainee", "location": "Springfield, IL"}],
            "education": [{"school": "The University of Michigan", "level": "master", "location": "Ann Arbor, MI"},
                          {"school": "Ohio State University", "level": "bachelor", "location": "Columbus, OH"}]}
    own = lambda got: {i: v for i, v in got.items() if fields[i]["label"] in ("City", "State", "Country", "Zip Code")}  # noqa: E731
    assert own(resolve(fields, data)) == want
    left = [f for f in fields if f["label"] not in ("School", "Company")]  # settled already: the page still tells whose it is
    assert set(own(resolve(left, data, fields)).items()) <= set(want.items())


def test_resume_fill_education_and_degree_options():
    from jobagent.apply.resume_fill import resolve
    fields = [
        {"id": "s", "kind": "combobox", "label": "School or University", "nth": 0, "value": "", "prompt": True, "options": []},
        {"id": "dg", "kind": "select", "label": "Degree", "nth": 0, "value": "",
         "options": ["High School", "Bachelor's Degree", "Master's Degree", "Doctorate"]},
        {"id": "fs", "kind": "combobox", "label": "Field of Study", "nth": 0, "value": "", "prompt": True, "options": []},
        {"id": "y", "kind": "date_parts", "label": "Education 1 — To (Actual or Expected)", "nth": 0, "value": "", "format": "YYYY"},
        {"id": "gpa", "kind": "text", "label": "Overall Result (GPA)", "nth": 0, "value": ""},
    ]
    got = resolve(fields, _resume_data())
    assert got["s"] == "The University of Michigan" and got["dg"] == "Master's Degree"
    assert got["fs"] == "Computer Science" and got["y"] == "2028-03"
    assert "gpa" not in got                      # no GPA on the resume: the LLM uses profile.yaml instead


def test_structured_resume_goes_stale_when_file_changes(tmp_path, monkeypatch):
    from jobagent import resume
    src = tmp_path / "r.pdf"
    src.write_bytes(b"v1")
    monkeypatch.setattr(resume, "DIR", tmp_path)
    monkeypatch.setattr(resume, "source", lambda kind, profile=None: src)
    monkeypatch.setattr(resume.config, "ROOT", tmp_path)
    monkeypatch.setattr(resume, "_cache", {})           # restored afterwards: later tests see the real resumes
    (tmp_path / "AIE.yaml").write_text(f"source: r.pdf\nsource_sha1: {resume._sha1(src)}\nexperience: []\n")
    resume._cache.clear()
    assert resume.structured("AIE") is not None
    src.write_bytes(b"v2")                       # resume edited after parsing
    resume._cache.clear()
    assert resume.structured("AIE") is None


def test_fuzzy_match_never_swaps_degree_levels():
    assert best_option("Master of Science", ["Bachelor of Science"]) is None
    assert best_option("Master of Science", ["Bachelor of Science", "Master's Degree"]) is None or \
        best_option("Master of Science", ["Bachelor of Science", "Master's Degree"]) == "Master's Degree"
    assert best_option("I am not a protected veteran", ["I am a protected veteran"]) is None
    assert best_option("Colour", ["Color"]) == "Color"           # ordinary typos still match


def test_how_did_you_hear_falls_back_to_first_option():
    from jobagent import config
    from jobagent.apply import answers

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"answers": {"h": {"value": "__UNKNOWN__", "basis": "unknown"}}}

    profile = config.profile()
    f = {"id": "h", "kind": "combobox", "label": "How Did You Hear About Us?", "required": True, "value": "", "nth": 0,
         "options": ["Select One", "Agency / Search Firm", "Current Employee", "GE Vernova Recruiter"]}
    p = answers.plan([f], FakeLLM(), profile, {"company": "GE", "title": "x"}, config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    assert not p.unknown and p.items[0].value == "Agency / Search Firm"


def test_skill_match_is_strict():
    from jobagent.apply.forms import skill_match
    assert skill_match("Python", ["Python IDLE", "Python (Programming Language)"]) == "Python (Programming Language)"
    assert skill_match("C", ["C NMR", "C (Programming Language)"]) == "C (Programming Language)"
    assert skill_match("tool calling", ["Cold Calling"]) is None
    assert skill_match("MCP", ["Unisys MCP"]) is None
    assert skill_match("PostgreSQL", ["PostgreSQL"]) == "PostgreSQL"


GH_FORM = """<form id="application-form"><div id="edu">
 <div class="block"><label for="school--0">School</label><input id="school--0" role="combobox" aria-autocomplete="list">
  <label for="degree--0">Degree</label><select id="degree--0"><option></option><option>Master's Degree</option><option>Bachelor's Degree</option></select>
  <label for="start-year--0">Start date year</label><input id="start-year--0" type="number"></div>
 <button type="button" id="add" onclick="
   const b = document.querySelector('.block').cloneNode(true);
   b.querySelectorAll('[id]').forEach(e => e.id = e.id.replace('--0', '--1'));
   b.querySelectorAll('[data-ja-id]').forEach(e => e.removeAttribute('data-ja-id'));
   b.querySelectorAll('label').forEach(l => l.htmlFor = l.htmlFor.replace('--0', '--1'));
   this.before(b);">Add another</button></div>
 <label for="q1">Why us?</label><textarea id="q1"></textarea></form>"""


def test_greenhouse_education_blocks():
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    from jobagent.apply.adapters import _GH_BLOCKS_JS
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(GH_FORM)
        labels = [f["label"] for f in forms.snapshot(page, "#application-form").fields]
        assert "Education 1 — School" in labels and "Education 1 — Degree" in labels and "Why us?" in labels
        assert page.evaluate(_GH_BLOCKS_JS, None) == {"edu": 1, "work": 0}
        assert page.evaluate(_GH_BLOCKS_JS, "edu") is True
        assert page.evaluate(_GH_BLOCKS_JS, None) == {"edu": 2, "work": 0}
        labels = [f["label"] for f in forms.snapshot(page, "#application-form").fields]
        assert "Education 2 — School" in labels and "Education 2 — Start date year" in labels
        b.close()


GH_EMPLOYMENT = """<form id="application-form"><div id="emp">
 <div class="job"><label for="company-name-0">Company name</label><input id="company-name-0">
  <label for="title-0">Title</label><input id="title-0"></div>
 <button type="button" onclick="
   const n = document.querySelectorAll('.job').length, b = document.querySelector('.job').cloneNode(true);
   b.querySelectorAll('[id]').forEach(e => e.id = e.id.replace(/-0$/, '-' + n));
   b.querySelectorAll('label').forEach(l => l.htmlFor = l.htmlFor.replace(/-0$/, '-' + n));
   this.before(b);">Add another</button></div>
 <div><label for="school--0">School</label><input id="school--0"><button type="button">Add another</button></div></form>"""


def test_greenhouse_employment_blocks_with_single_dash_ids():
    # An employer's board: "company-name-0", not "company-name--0" — the block was never counted or added
    from playwright.sync_api import sync_playwright
    from jobagent.apply.adapters import _GH_BLOCKS_JS
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(GH_EMPLOYMENT)
        assert page.evaluate(_GH_BLOCKS_JS, None) == {"edu": 1, "work": 1}
        assert page.evaluate(_GH_BLOCKS_JS, "work") is True and page.evaluate(_GH_BLOCKS_JS, "work") is True
        assert page.evaluate(_GH_BLOCKS_JS, None) == {"edu": 1, "work": 3}
        b.close()


def test_entry_problems_match_by_content():
    from types import SimpleNamespace
    from jobagent.apply.adapters import entry_problems
    from jobagent.apply.forms import Snapshot
    ctx = SimpleNamespace(row={"resume": "AIE"})
    f = lambda label, value: {"id": label, "kind": "combobox", "label": label, "value": value}  # noqa: E731
    ok = Snapshot([f("Education 1 — School", "University of Toronto"), f("Education 1 — Degree", "Bachelor's"),
                   f("Education 2 — School", "The University of Michigan"), f("Education 2 — Degree", "Master's")],
                  [], [], False, "", "", "", [])
    assert entry_problems(ok, ctx) == []                       # any order is fine
    other = Snapshot([f("Education 1 — School", "University of Michigan"), f("Education 2 — School", "Other")],
                     [], [], False, "", "", "", [])
    assert entry_problems(other, ctx) == []                    # unlisted school → "Other" is accepted
    strange = Snapshot([f("Education 1 — School (If you select 'GED', please choose 'Others' here)", "AMBERTON UNIVERSITY"), f("Education 2 — School", "OTHERS"),
                        f("Education 1 — School State", "Missouri")], [], [], False, "", "", "", [])
    assert [p for p in entry_problems(strange, ctx) if "AMBERTON" in p] and not any("多了" in p and "Missouri" in p for p in entry_problems(strange, ctx))  # An employer
    own = "Education 2 — If other, enter School/Institution Name"  # An employer: written in its own box, the list left alone
    row = [f("Education 1 — School/Institution Name", "University of Michigan"), f("Education 2 — School/Institution Name", "")]
    written = lambda *more: entry_problems(Snapshot([*row, *more], [], [], False, "", "", "", []), ctx)  # noqa: E731
    assert written(f(own, "University of Toronto")) == []
    assert written(f(own, "")) and written(f(own, "Yo San University")) and written(f(own.replace("2", "1"), "University of Toronto"))
    row[1]["required"] = True
    assert any("空" in p for p in written(f(own, "University of Toronto")))
    wrong = Snapshot([f("Education 1 — School", "University of Michigan"),
                      f("Education 2 — School", "Yo San University of Traditional Chinese Medicine")],
                     [], [], False, "", "", "", [])
    assert any("University of Toronto" in p for p in entry_problems(wrong, ctx))
    empty = Snapshot([f("Education 1 — School", "University of Michigan"), f("Education 1 — Degree", "")],
                     [], [], False, "", "", "", [])
    assert any("空" in p for p in entry_problems(empty, ctx))
    day = lambda label: {"label": label, "kind": "date_parts", "value": ""}  # noqa: E731 - L3Harris: a degree still being earned has no such day yet
    assert written(day("Education 1 — Degree Received"), day("Education 1 — Degree Conferred")) == written()
    assert any("Education 1 — Degree" in p for p in written({"label": "Education 1 — Degree", "kind": "combobox", "value": ""}))


def test_confirmation_subjects():
    from jobagent.inbox import _CONFIRM, _NOT_CONFIRM
    is_conf = lambda s: bool(_CONFIRM.search(s) and not _NOT_CONFIRM.search(s))  # noqa: E731
    for s in ["Thank you for applying to Scale AI", "Got it! Application received for: REQ380492 Summer 2027",
              "Your application with CVS Health has been received!", "You've applied to a position at Analog Devices - DevOps Co-Op",
              "Thank you for your interest in NVIDIA", "Application Received for Software Engineering Co-op"]:
        assert is_conf(s), s
    for s in ["A Task Awaits You: Campus Job Submission", "Complete your application with Hewlett Packard Enterprise",
              "Update on Your Application – CARIAD, Inc.", "Security code for your application to Waymo",
              "Congratulations! You are invited to our screening process", "Your feedback matters - Cox Automotive Careers"]:
        assert not is_conf(s), s


def test_inbox_store_dedup_and_autoclose(tmp_path):
    from jobagent.db import DB
    from jobagent import inbox
    db = DB(tmp_path / "t.db")
    m = lambda i, day, subj: {"msg_id": i, "received": f"2026-10-{day}T09:00:00-05:00", "sender": "hpe@myworkday.com",  # noqa: E731
                              "subject": subj, "text": "", "links": []}
    v = lambda kind, company="Hewlett Packard Enterprise", action=True: {  # noqa: E731
        "kind": kind, "company": company, "action": action, "deadline": "", "link": "https://x/assess", "summary": "完成测评"}
    mails = [m("a", 27, "Complete your application with HPE"), m("b", 28, "Complete your application with HPE"),
             m("c", 29, "BCG X: Coffee Chat Invitation"), m("d", 29, "Your IBM Application Status")]
    inbox.store(db, mails, {"a": v("task"), "b": v("task"), "c": v("interview", "BCG X"), "d": v("rejection", "IBM", False)})
    items = inbox.open_items(db)
    assert [i["kind"] for i in items] == ["interview", "task"]          # interviews first; IBM rejection isn't open
    assert next(i for i in items if i["kind"] == "task")["count"] == 2  # the two an employer reminders collapse into one
    inbox.store(db, [m("e", 30, "Thank you for completing your HPE assessment")], {"e": v("completed", action=False)})
    assert [i["kind"] for i in inbox.open_items(db)] == ["interview"]  # An employer closed by the "completed" email
    bcg = inbox.open_items(db)[0]["id"]
    assert inbox.mark(db, bcg) and inbox.open_items(db) == []


def test_confirmations_search_a_day_back_across_utc_midnight(monkeypatch):
    """A 19:30 CST run is 01:30 UTC the next day; its confirmations must still be found."""
    from datetime import datetime, timezone
    from jobagent.apply import mail
    searches = []

    class FakeIMAP:
        def __init__(self, host): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, *a): pass
        def select(self, *a, **k): pass

        def search(self, charset, query):
            searches.append(query)
            return "OK", [b"1 2"]

        def fetch(self, num, what):
            date, subject = {b"1": ("Mon, 2 Nov 2026 01:00:00 -0000", "Daily digest"),
                             b"2": ("Mon, 2 Nov 2026 01:41:36 +0000", "Thank You For Applying!")}[num]
            return "OK", [(b"", f"From: x@myworkday.com\r\nSubject: {subject}\r\nDate: {date}\r\n\r\n".encode())]
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", FakeIMAP)
    since = datetime(2026, 11, 2, 1, 33, tzinfo=timezone.utc)
    found = mail.Mailbox("me@example.com", "pw").confirmations(since)
    assert searches == ['(SINCE "01-Nov-2026")']
    assert [subj for _, _, subj in found] == ["Thank You For Applying!"]


def test_run_confirmations_skip_security_notices_and_rejections(monkeypatch):
    """GitHub's OAuth notice says "application" and Greenhouse's rejection says "your application to": neither is a
    confirmation in the daily report's during-the-run count."""
    from datetime import datetime, timezone
    from jobagent import inbox
    from jobagent.apply import mail
    subjects = {b"1": ("noreply@github.com", "[GitHub] A third-party OAuth application has been added to your account"),
                b"2": ("no-reply@us.greenhouse-mail.io", "Important information about your application to Lumbermen's"),
                b"3": ("hitachi@myworkday.com", "Thank you for applying to Hitachi")}

    class FakeIMAP:
        def __init__(self, host): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def login(self, *a): pass
        def select(self, *a, **k): pass
        def search(self, charset, query): return "OK", [b"1 2 3"]

        def fetch(self, num, what):
            frm, subject = subjects[num]
            head = f"From: {frm}\r\nSubject: {subject}\r\nDate: Mon, 9 Nov 2026 05:40:00 +0000\r\n\r\n"
            return "OK", [(b"", head.encode())]
    monkeypatch.setattr(mail.imaplib, "IMAP4_SSL", FakeIMAP)
    found = mail.Mailbox("me@example.com", "pw").confirmations(datetime(2026, 11, 9, 5, 27, tzinfo=timezone.utc))
    assert [subj for _, _, subj in found] == ["Thank you for applying to Hitachi"]
    # the rejection still reaches the LLM in the inbox scan, by subject alone too
    assert inbox.triage("Important information about your application to Acme", "careers@acme.com") == "classify"


def test_throttled_pre_submit_check_is_retried_not_failed(monkeypatch):
    """Every key rate-limited during the pre-submit check: nothing is submitted and the job is tried again later."""
    from types import SimpleNamespace
    import pytest
    from jobagent.apply import audit, forms, runner
    from jobagent.apply.adapters import Failed
    from jobagent.llm import Throttled
    monkeypatch.setattr(forms, "snapshot", lambda page, root: SimpleNamespace(fields=[]))
    monkeypatch.setattr(forms, "missing_required", lambda fields: [])
    adapter = SimpleNamespace(root=None, relevant=lambda f: True)

    def run(*a):
        raise Throttled("所有 API key 都被限流，稍后再试")
    monkeypatch.setattr(audit, "run", run)
    with pytest.raises(Throttled):
        runner._final_audit(None, adapter, SimpleNamespace(resume_pdf=None), [], lambda name: None)

    def broken(*a):
        raise ValueError("judge reply was not JSON")
    monkeypatch.setattr(audit, "run", broken)
    with pytest.raises(Failed):  # any other problem still blocks the submission
        runner._final_audit(None, adapter, SimpleNamespace(resume_pdf=None), [], lambda name: None)


def test_beng_gets_be_from_a_list_of_bare_abbreviations(monkeypatch):
    """An employer lists BS and BE: the B.Eng. takes BE, even when the page already shows BS."""
    from jobagent.apply import answers
    data = {"education": [{"school": "Example Tech University", "degree": "B.Eng. in Artificial Intelligence",
                           "level": "bachelor", "field": "Artificial Intelligence"}]}
    monkeypatch.setattr(answers, "structured_resume", lambda kind: data)
    opts = ["AA", "BA", "BS", "BE", "MS", "PhD"]
    for shown in ("", "BS"):
        fields = [{"id": "s", "kind": "combobox", "label": "Education 1 — School or University", "nth": 0,
                   "value": "Example Tech University", "options": []},
                  {"id": "dg", "kind": "select", "label": "Education 1 — Degree", "nth": 0, "value": shown, "options": opts}]
        assert answers._education_by_school(fields, {"resume": "AIE"})["dg"].value == "BE"


def test_preferred_name_box_stays_unticked_in_either_form():
    from jobagent.apply import answers
    profile = {"name": {"first": "Ada", "last": "Lovelace", "preferred": "Countess"}}
    single = {"id": "c", "kind": "checkbox_single", "label": "I have a preferred name", "value": False}
    group = {"id": "g", "kind": "checkbox", "label": "My Information", "value": [], "options": ["I have a preferred name"]}
    assert answers._deterministic(single, profile, None).value is False
    item = answers._deterministic(group, profile, None)
    assert item is not None and item.value == []


def test_review_page_with_a_lost_entry_blocks_submission():
    from jobagent.apply.audit import missing_entries
    page = ("My Experience\nWork Experience\nWork Experience 1\nJob Title\nAI Engineer Intern\nWork Experience 2\n"
            "Job Title\nTrainee\nEducation\nEducation 1\nSchool or University\nExample Tech University\n")
    problems = missing_entries(page, {"work": 2, "edu": 2})
    assert [p.field for p in problems] == ["教育经历条数"] and problems[0].fix is None
    assert missing_entries(page, {"work": 2, "edu": 1}) == []
    assert missing_entries("Thanks for applying", {"work": 4, "edu": 2}) == []  # no numbered entries: not checked


def test_btech_is_an_ordinary_bachelors_and_preferred_name_never_ticked_in_a_group():
    from jobagent.apply import answers
    assert answers._degree_fit("BE", "bachelor") > answers._degree_fit("BTECH", "bachelor") == \
        answers._degree_fit("Bachelors", "bachelor") == 3
    # a "My Information" group with other boxes: the planner's answer loses the preferred-name box
    f = {"id": "g", "kind": "checkbox", "label": "My Information", "value": [], "required": False,
         "options": ["I have a preferred name", "Text me about my application"]}
    assert answers._deterministic(f, {"name": {"first": "A", "last": "B", "preferred": "C"}}, None) is None



def test_required_my_information_group_ticks_none_instead_of_the_preferred_name(tmp_path, monkeypatch):
    """An employer / Marriott: a required "My Information" group of [I have a preferred name, SMS Opt-in]."""
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")
    monkeypatch.setattr(answers, "_shared", None)
    llm = type("L", (), {"json_chat": lambda self, *a, **k: {"answers": {
        "g": {"value": ["I have a preferred name"], "basis": "fact"},
        "h": {"value": ["I have a preferred name", "SMS Opt-in"], "basis": "fact"}}}})()
    profile = config.profile()
    group = {"id": "g", "kind": "checkbox", "label": "My Information", "required": True, "nth": 0, "value": [],
             "options": ["I have a preferred name", "SMS Opt-in"], "option_ids": ["p", "s"]}
    both = dict(group, id="h", nth=1)
    got = answers.plan([group, both], llm, profile, {"company": "X", "title": "Intern", "resume": "SDE"},
                       config.ROOT / profile["resumes"]["SDE"]["pdf"])
    assert not got.unknown
    assert {it.field["id"]: it.value for it in got.items} == {"g": [], "h": ["SMS Opt-in"]}


def test_privacy_dialog_is_acknowledged_but_never_a_marketing_signup():
    """Eightfold: a "Data Privacy Agreement" dialog covers the form. A plain acknowledgement is accepted; one that
    also signs up for job-recommendation email goes to the user."""
    import pytest
    from jobagent.apply import adapters

    class FakePage:
        def __init__(self, result):
            self.result = result

        def evaluate(self, js):
            assert "privacy" in js and "job (recommendation|alert)" in js
            return self.result

        def wait_for_timeout(self, ms):
            pass
    assert adapters.accept_privacy_notice(FakePage("accepted")) is True
    assert adapters.accept_privacy_notice(FakePage("")) is False
    with pytest.raises(adapters.Blocked):
        adapters.accept_privacy_notice(FakePage("declined"))


def test_inbox_triage_keeps_confirmations_and_catches_disguised_rejections():
    from jobagent.inbox import triage
    assert triage("Thank you for applying to Acme", "jobs@acme.com") == "applied"
    assert triage("Thank You For Applying!", "x@myworkday.com", "Thanks, we received your application.") == "applied"
    # Several employers: a rejection under a thank-you subject goes to the LLM
    assert triage("Thank you from NVIDIA", "hr@nvidia.com", "we have decided not to move forward") == "classify"
    assert triage("Thank You For Applying!", "x@myworkday.com", "we will be progressing with other candidates") == "classify"
    assert triage("Thank you from NVIDIA", "hr@nvidia.com",
                  "we are no longer recruiting for the JR2027170 AI Systems Software Engineering Intern role") == "classify"
    # not applications
    assert triage("Alex, thanks for being a valued member", "LinkedIn Premium <x@linkedin.com>") == "skip"
    assert triage("Thank you for signing up for Newmont Job Alerts", "jobs@newmont.com") == "skip"
    assert triage("Your HackerRank assessment invitation", "noreply@hackerrank.com") == "classify"
    # An employer's HR wrote in person: a phone-call request, then a proposed time in a reply (both were skipped)
    assert triage("Dee Zee application", "Jordan Smith <recruiter@deezee.com>") == "classify"
    assert triage("RE: [EXTERNAL]Re: Dee Zee application", "Jordan Smith <recruiter@deezee.com>") == "classify"
    assert triage("Your weekly digest", "news@example.com") == "skip"


def test_cumulative_stats_count_mail_and_agent_submissions(tmp_path, monkeypatch):
    from datetime import date
    from jobagent import config, stats
    from jobagent.db import DB
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    (tmp_path / "applications.csv").write_text(
        "申请时间,公司名称,岗位名称,类别,使用简历,申请链接,来源,状态,失败原因\n"
        "2026-11-03 21:44,Acme Robotics,ML Intern,DS/AI,AIE,https://a/1,SimplifyJobs,已提交,\n"   # has a confirmation
        "2026-11-03 22:11,Vizient,Data Intern,DS/AI,AIE,https://v/1,SimplifyJobs,已提交,\n"       # never mailed
        "2026-11-03 23:00,Beta Corp,SWE Intern,SWE,SDE,https://b/1,手动投递,已提交,\n"           # recorded by you
        "2026-09-20 10:00,Old Co,SWE Intern,SWE,SDE,https://o/1,SimplifyJobs,已提交,\n", encoding="utf-8-sig")
    db = DB(tmp_path / "j.db")
    rows = [("a1", "2026-11-03T21:45:00-06:00", "Acme Robotics <jobs@acme.com>", "Thank you for applying to Acme Robotics", "Acme Robotics", "applied"),
            ("a2", "2026-11-03T21:46:00-06:00", "Acme Robotics <jobs@acme.com>", "Thank you for applying to Acme Robotics", "Acme Robotics", "applied"),
            ("a3", "2026-11-03T23:05:00-06:00", "Beta <no-reply@beta.com>", "Application received", "Beta Corp", "applied"),
            ("a4", "2026-11-04T09:00:00-06:00", "Gamma <hr@gamma.com>", "Thanks for applying", "Gamma", "applied"),
            ("o1", "2026-11-02T10:00:00-06:00", "HackerRank", "Acme assessment", "Acme Robotics", "assessment"),
            ("o2", "2026-11-04T10:00:00-06:00", "HackerRank", "Reminder: Acme assessment", "Acme Robotics", "assessment"),
            ("i1", "2026-11-04T11:00:00-06:00", "Gamma", "Interview invitation", "Gamma", "interview"),
            ("r1", "2026-11-04T12:00:00-06:00", "Delta", "Update on your application", "Delta", "rejection"),
            ("r0", "2026-09-25T12:00:00-06:00", "Old", "Update", "Old Co", "rejection")]
    db.conn.executemany("insert into inbox_items(msg_id, received, sender, subject, company, kind, status) values(?,?,?,?,?,?,'closed')", rows)
    db.commit()
    since = date(2026, 10, 1)
    assert stats.cumulative(db, since) == {"total": 4, "agent": 2, "oa": 1, "interview": 1, "rejection": 1}
    # the confirmation sent twice counts once; an employer's submission without a confirmation still counts
    assert stats.cumulative(db, since, before=date(2026, 11, 4)) == {"total": 3, "agent": 2, "oa": 1, "interview": 0,
                                                                     "rejection": 0}


def test_unlisted_school_names_agree():
    """Eversource: "If you are unable to find your school, please enter 'Not Found'": the fill and the entry check must
    know the same names for an unlisted school."""
    from jobagent.apply import adapters, forms
    assert adapters.entry_problems and all(forms.is_unlisted_school(u) for u in forms.UNLISTED_SCHOOL)
    assert forms.UNLISTED_SCHOOL[0] == "Other"  # still the first choice


C3 = "NOT LISTED / NOT ON THIS LIST"


@pytest.mark.parametrize("option, unlisted", [
    (C3, True), ("Other (School Not Listed)", True), ("Not in List", True), ("My school is not listed", True), ("Other", True),
    ("0 - Other", True), ("1. My school is not listed", True), ("12 - Other - Angola", False), ("1st Other College", False), ("42", False),  # An employer, VEG
    ("0-Not Available", True), ("0-Not Applicable/None", False), ("Not Available College", False),  # Turner's list: the second is for no school at all
    ("Unknown School Conv", True), ("Unknown University", True), ("Unknown High School", False), ("University of the Unknown", False),  # Jefferson Health's
    ("University of Other", False), ("Other University College", False), ("University of Toronto", False), ("", False)])
def test_one_test_says_what_an_unlisted_school_is(option, unlisted):
    """An employer: the fill picked the right option and the check called the school missing."""
    from jobagent.apply import answers, forms
    assert forms.is_unlisted_school(option) is unlisted
    assert (answers.unlisted_school_option(["Harvard University", option]) == option) is unlisted


@pytest.mark.parametrize("schools, missing", [
    (["University of Michigan", C3], 0), (["University of Michigan", ""], 1), (["University of Michigan", "University of Other"], 1),
    ([C3, "Harvard University"], 1), ([C3, C3], 0)])
def test_one_not_listed_stands_for_one_school(schools, missing):
    from types import SimpleNamespace
    from jobagent.apply.adapters import entry_problems
    from jobagent.apply.forms import Snapshot
    snap = Snapshot([{"id": str(n), "kind": "combobox", "label": f"Education {n} — School", "value": v} for n, v in enumerate(schools, 1)],
                    [], [], False, "", "", "", [])
    assert sum("教育经历里没有" in p for p in entry_problems(snap, SimpleNamespace(row={"resume": "AIE"}))) == missing


def test_date_and_month_inputs_get_iso_values():
    """Notion: "03/2028" in a type=month input is rejected and the required Graduation Date stays empty."""
    from jobagent.apply.forms import iso_date
    assert iso_date("03/2028", "month") == "2028-03" and iso_date("03/2028", "date") == "2028-03-15"
    assert iso_date("March 2028", "month") == "2028-03" and iso_date("05/01/2027", "date") == "2027-05-01"
    assert iso_date("2028-03", "date") == "2028-03-15"
    assert iso_date("13/2028", "month") is None and iso_date("soon", "date") is None


def test_one_language_box_takes_the_first_offered_language():
    """answers.yaml lists several languages; a single "Language" box takes the first one the list offers."""
    from jobagent.apply.answers import first_offered
    answer = "English – Fluent; Chinese (Mandarin) – Native（只能填一种语言时选 English）"
    assert first_offered(answer, ["Select One", "English", "Spanish"]) == "English"
    assert first_offered("Chinese (Mandarin) – Native; English – Fluent", ["Mandarin", "English"]) == "English"
    assert first_offered("Chinese", ["Select One", "English", "Spanish"]) is None


def test_finished_degree_takes_the_graduate_option(monkeypatch):
    """NYT: "Bachelors Graduate" / "Bachelors degree in progress": the B.Eng. ended 2026-07, the M.S. is under way."""
    from jobagent.apply import answers
    opts = ["Select One", "Bachelors Graduate", "Bachelors degree in progress", "Masters Graduate", "Masters degree in progress"]
    for school, end, level, want in (("Example Tech U", "2026-07", "bachelor", "Bachelors Graduate"),
                                     ("Example Grad U", "2999-03", "master", "Masters degree in progress")):
        data = {"education": [{"school": school, "degree": "x", "level": level, "end": end}]}
        monkeypatch.setattr(answers, "structured_resume", lambda kind, d=data: d)
        fields = [{"id": "s", "kind": "combobox", "label": "Education 1 — School", "value": school, "options": []},
                  {"id": "d", "kind": "select", "label": "Education 1 — Degree", "value": "", "options": opts}]
        assert answers._education_by_school(fields, {"resume": "SDE"})["d"].value == want


def test_month_only_dates_land_mid_month_and_language_without_options():
    from jobagent.apply.answers import first_offered
    from jobagent.apply.forms import iso_date
    assert iso_date("03/2028", "date") == "2028-03-15" and iso_date("05/01/2027", "date") == "2027-05-01"
    assert first_offered("English – Fluent; Chinese (Mandarin) – Native", []) == "English"


def test_payment_receipts_are_not_application_confirmations():
    from jobagent.inbox import triage
    assert triage("Thank you for your payment", "Bursar <bursaremail@school.edu>") == "skip"
    assert triage("Thank you for your order", "shop@example.com") == "skip"


def test_account_mails_and_lever_pairs_count_once(tmp_path):
    """An employer / Westinghouse account-creation mail is not an application; Lever's two mails for one an employer
    application (company + job, 1 s apart) count once, but two jobs at one company stay two."""
    from datetime import date
    from jobagent.db import DB
    from jobagent.inbox import applied_mails, sender_company, triage
    assert triage("Thank you for creating an account with CHS", "CHS Careers <recruiting@chsinc.com>") == "skip"
    assert triage("Confirmation of receipt of your application", "jobs@acme.com") == "applied"
    lever = "Match Group <no-reply@hire.lever.co>"
    allegion = '"atwork.systems allegion" <allegion@myworkday.com>'
    gh = "no-reply@us.greenhouse-mail.io"
    db = DB(tmp_path / "j.db")
    rows = [("w", "2026-10-21T17:05:00-05:00", "Westinghouse Talent Acquisition <x@wec.com>", "Welcome / Thanks for Creating Account"),
            ("m1", "2026-11-07T04:56:10-06:00", lever, "Thank you for your application to Match Group"),
            ("m2", "2026-11-07T04:56:11-06:00", lever, "Thanks for applying to Backend Engineer Intern"),
            ("a1", "2026-10-30T02:47:00-05:00", allegion, "Thank you for applying to Summer Intern - Software Engineering"),
            ("a2", "2026-10-30T02:47:12-05:00", allegion, "Thank you for applying to Summer Intern - Software Systems"),
            ("g1", "2026-11-01T00:06:00-05:00", gh, "Thank you for applying to Arcesium LLC"),
            ("g2", "2026-11-01T00:06:30-05:00", gh, "We've received your application for IT Engineer Intern")]
    db.conn.executemany("insert into inbox_items(msg_id, received, sender, subject, company, kind, status) "
                        "values(?,?,?,?,'','applied','closed')", rows)
    db.commit()
    mails = applied_mails(db, since=date(2026, 10, 1))
    assert [subject for _, _, subject in mails] == [
        "Thank you for applying to Summer Intern - Software Engineering",
        "Thank you for applying to Summer Intern - Software Systems",
        "Thank you for applying to Arcesium LLC", "We've received your application for IT Engineer Intern",
        "Thanks for applying to Backend Engineer Intern"]
    assert sender_company(lever, "Thanks for applying to Backend Engineer Intern") == "Match Group"
    assert sender_company(gh, "Thank you for applying to Burns Engineering, Inc.") == "Burns Engineering, Inc"


@pytest.fixture
def analytics_profile(monkeypatch):
    """A B.S. + M.S. in Business Analytics applicant who listed what may be picked when a form lacks the real answer."""
    import copy

    from jobagent import config
    p = copy.deepcopy(config.profile())
    p["education"] = [
        {"school": "University of Michigan", "degree": "M.S. in Business Analytics", "level": "master", "expected": True,
         "start": "2026-09", "end": "2028-05", "gpa": None,
         "field_alternatives": ["Business", "Business Administration", "Finance"]},
        {"school": "University of Toronto", "degree": "B.S. in Mathematics", "level": "bachelor", "start": "2022-09",
         "end": "2026-06", "expected": False, "gpa": None}]
    p["defaults"]["how_did_you_hear_options"] = ["Social Media", "Other"]
    monkeypatch.setattr(config, "profile", lambda: p)
    return p


def test_strict_option_needs_the_whole_name():
    from jobagent.apply.forms import strict_option
    assert strict_option("Business", ["Business Education", "Business Communications"]) is None
    assert strict_option("Business Administration", ["Business Education", "Business Administration/Management"]) == \
        "Business Administration/Management"
    assert strict_option("Other", ["Another", "Other (please specify)"]) == "Other (please specify)"
    assert strict_option("Finance", ["Finance and Accounting", "Finance"]) == "Finance"


def test_major_follows_the_applicants_own_order(analytics_profile):
    from jobagent.apply.resume_fill import _edu_value
    school = {"level": "master", "field": "Business Analytics"}
    pick = lambda *opts: _edu_value({"kind": "combobox", "options": list(opts)}, "field of study", school)  # noqa: E731
    assert pick("Applied Mathematics", "Business Analytics", "Finance") == "Business Analytics"
    assert pick("Applied Mathematics", "Finance", "Business Education", "Business Administration/Management") == \
        "Business Administration/Management"
    assert pick("Applied Mathematics", "Business Education", "Finance") == "Finance"
    assert pick("Applied Mathematics") == "Business Analytics"   # not offered: the fill fails, nothing else is picked


def test_heard_options_from_the_profile_never_fall_back_to_the_first(analytics_profile, monkeypatch):
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_shared_put", lambda key, answer: None)  # no cache file in the test home

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"answers": {"h": {"value": "Handshake", "basis": "default"}}}

    def plan(options, **extra):
        f = {"id": "h", "kind": "select", "label": "How Did You Hear About Us?", "required": True, "value": "", "nth": 0,
             "options": options, **extra}
        pdf = config.ROOT / analytics_profile["resumes"]["SDE"]["pdf"]
        return answers.plan([f], FakeLLM(), analytics_profile, {"company": "Acme", "title": "x"}, pdf, {})
    assert plan(["Handshake", "Other", "Social Media"]).items[0].value == "Social Media"
    assert plan(["Handshake", "Other"]).items[0].value == "Other"
    none = plan(["Some University", "Handshake"])
    assert none.unknown and not none.items
    # a nested Workday list shows only its categories: the search happens while filling
    assert plan(["Networking", "Online Job Board"], kind="combobox", prompt=True).items[0].value == "Social Media"


def test_select_one_is_not_an_answer(analytics_profile, monkeypatch):
    """An employer's Hispanic question: the LLM answered "Select One", the row that means nothing is picked."""
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_shared_put", lambda key, answer: None)

    class FakeLLM:
        said = "Select One"
        def json_chat(self, system, user, max_tokens):
            return {"answers": {"h": {"value": self.said, "basis": "fact"}}}
    f = {"id": "h", "kind": "combobox", "label": "Have you visited our plant?", "required": True, "value": "", "nth": 0, "options": ["Select One", "Yes", "No"]}
    pdf, llm = config.ROOT / analytics_profile["resumes"]["SDE"]["pdf"], FakeLLM()
    out = answers.plan([f], llm, analytics_profile, {"company": "Acme", "title": "x"}, pdf, {})
    assert out.unknown and not out.items
    for said in ("Please select one", "Select an option", ["Select One"], "No Selection"):
        llm.said = said
        assert answers.plan([f], llm, analytics_profile, {"company": "Acme", "title": "x"}, pdf, {}).unknown, said
    llm.said = "No"
    assert answers.plan([f], llm, analytics_profile, {"company": "Acme", "title": "x"}, pdf, {}).items[0].value == "No"
    assert not answers._nothing_picked(f, "Choose not to disclose") and not answers._nothing_picked(f, "")


def test_a_degree_never_brings_another_field_with_it():
    """An employer: stopped by the final check, twice."""
    listed = ["Master of Science in Systems Engineering", "MS", "Bachelor of Science in Nursing"]
    assert best_option("Master of Science", listed) == "MS" and best_option("Master's Degree", listed) == "MS"
    assert best_option("Bachelor of Science", listed) is None
    assert best_option("Master of Science", ["Master's Degree in progress", "PhD"]) == "Master's Degree in progress"
    assert best_option("Master of Science in Systems Engineering", listed) == listed[0]
    assert best_option("Master's Degree", ["Master's in Systems Engineering", "Master of Science (MS) in Engineering", "Master of Science (MS)"]) == "Master of Science (MS)"
    for fine in ("Master's degree in related field", "Master's Degree in Hand"):
        assert best_option("Master's Degree", [fine, "PhD"]) == fine
    from jobagent.apply.resume_fill import _edu_value
    pick = lambda *opts: _edu_value({"kind": "select", "options": list(opts)}, "degree", {"level": "bachelor", "field": "Mathematics and Applied Mathematics"})  # noqa: E731
    assert pick("Bachelor of Science in Nursing", "Bachelor of Science in Mathematics") == "Bachelor of Science in Mathematics"
    from jobagent.apply.forms import names_a_field
    # without an "in"
    assert best_option("Master of Science", ["Master of Science Bioethics", "MS", "MA"]) == "MS" and pick("Bachelor of Science Nursing", "BS") == "BS"
    assert pick("Bachelor of Science Nursing", "Bachelor of Science Mathematics") == "Bachelor of Science Mathematics"
    for fine in ("Master of Science (MASTSCI)", "Master of Science - M.Sc.", "Masters of Science Degree", "Master of Science (Master of Science (M.S))", "Masters of Science or Engineering", "Master of Science Postgraduate", "Bachelor of Science Undergraduate", "Master of Science Diploma"):
        assert not names_a_field(fine), fine
    assert names_a_field("Master of Science - Law") and names_a_field("Master of Science in Systems Engineering")
    assert not pick("Bachelor of Science in Nursing", "Bachelor of Science in Computer Science")


def test_a_wrong_major_the_site_or_a_draft_picked_is_changed(monkeypatch, analytics_profile):
    from pathlib import Path
    from types import SimpleNamespace
    """Excellus's list was read only when empty: the draft kept "Master of Science Bioethics" (2026-12-28)."""
    school = {"school": "Lake University", "level": "master", "degree": "M.S.", "field": "Business Analytics", "end": "2027-12"}
    monkeypatch.setattr(answers, "structured_resume", lambda kind: {"education": [school]})
    monkeypatch.setattr(answers, "_resume_for_llm", lambda path, kind: "")
    monkeypatch.setattr(answers, "resume_text", lambda path: "")
    fields = [{"id": "s", "kind": "text", "label": "Education 1 — School or University", "value": "Lake University", "required": True},
              {"id": "d", "kind": "combobox", "label": "Education 1 — Degree", "value": "Master of Science Bioethics", "options": [], "required": True}]
    row, read = {"resume": "SDE", "company": "Acme", "title": "x"}, []

    def lists(fs):
        read.extend(f["id"] for f in fs)
        for f in fs:
            f["options"] = ["BS", "MS", "Master of Science Bioethics"]
    assert [f["id"] for f in answers._of_another_major(fields, row)] == ["d"]
    llm = SimpleNamespace(json_chat=lambda *a, **k: {"answers": {}})
    out = answers.plan(fields, llm, analytics_profile, row, Path("r.pdf"), {}, None, lists)
    assert read == ["d"] and {it.field["id"]: it.value for it in out.items}["d"] == "MS"
    fields[1].update(value="Master of Science in Business Analytics", options=[])
    assert answers._of_another_major(fields, row) == []


def test_bs_applicant_never_gets_a_beng(analytics_profile):
    from jobagent.apply import answers
    from jobagent.apply.resume_fill import _edu_value
    pick = lambda *opts: _edu_value({"kind": "select", "options": list(opts)}, "degree", {"level": "bachelor"})  # noqa: E731
    assert pick("Bachelor of Engineering", "Bachelor of Science") == "Bachelor of Science"
    assert pick("B.E.", "B.S.", "M.S.") == "B.S."
    assert pick("Associate's", "Bachelor's", "Master's") == "Bachelor's"
    assert best_option("Bachelor of Science", ["B.E.", "B.S."]) == "B.S."
    fit = lambda o: answers._degree_fit(o, "bachelor")  # noqa: E731
    assert fit("Bachelor of Science") > fit("Bachelor's Degree") > fit("Bachelor of Engineering") == 0


PROMPT_PAGE = """<label for="q">How Did You Hear About Us?</label>
<div data-automation-id="multiSelectContainer"><span id="pills"></span><input id="q" data-ja-id="q"></div><div id="list"></div>
<script>
const LEAVES = %s, SEARCH = %s, TOP = ['Networking', 'Online Job Board'], q = document.getElementById('q'), list = document.getElementById('list');
const show = (items, leaf) => { list.innerHTML = ''; items.forEach((t) => { const d = document.createElement('div');
  d.setAttribute('data-automation-id', 'promptOption'); d.innerText = t;
  d.onclick = () => { if (!leaf) return show(LEAVES, true);
    document.getElementById('pills').innerHTML = `<div data-automation-id="selectedItem">${t}</div>`; list.innerHTML = ''; };
  list.appendChild(d); }); };
q.onclick = () => show(TOP, false);
q.onkeydown = (e) => { if (e.key === 'Enter' && SEARCH) show(LEAVES.filter((t) => t.toLowerCase().includes(q.value.toLowerCase())), true);
                       if (e.key === 'Escape') list.innerHTML = ''; };
</script>"""


@pytest.mark.parametrize("search", [True, False])   # some lists ignore typing: its sub-list has to be opened
@pytest.mark.parametrize("leaves, want", [
    (["Some University", "Social Media", "Other"], "Social Media"),
    (["Some University", "Handshake", "Other"], "Other"),
    (["Some University", "Handshake"], None),
])
def test_nested_prompt_takes_only_allowed_sources(analytics_profile, leaves, want, search):
    import json

    from playwright.sync_api import sync_playwright

    from jobagent.apply import forms
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(PROMPT_PAGE % (json.dumps(leaves), json.dumps(search)))
        f = {"id": "q", "kind": "combobox", "prompt": True, "label": "How Did You Hear About Us?"}
        err = forms.fill_field(page, f, "Social Media", lambda v: None)
        pills = forms._pill_texts(page, f)
        browser.close()
    assert (err is None and pills == [want]) if want else (err and not pills)


@pytest.mark.parametrize("offered, home, want", [
    (["Other - Angola", "Other - China", "Other - United States of America"], "United States", "Other - United States of America"),
    (["Other - Angola", "Other - China"], "China", "Other - China"),
    (["Other - Angola", "Other - Not Listed"], "United States", "Other - Not Listed"),
    (["Other - Angola"], "United States", None), (["Other - Angola"], None, None),
    (["Other (Angola)", "Other (China)", "Other (United States)"], "United States", "Other (United States)"),
    (["Angola - Not Listed", "United States - Not Listed"], "China", None), (["Other U.S. School", "Other Foreign School"], "United States", "Other U.S. School"),
    (["Other US School", "Other Us Univ", "Other Foreign School"], "China", "Other Foreign School"), (["Other Us Univ", "Other Foreign School"], None, None),  # An employer
    (["Other Foreign School", "Other - China", "Other"], "China", "Other - China"), (["OTHERS"], "China", "OTHERS"),
])
def test_an_unlisted_school_never_moves_to_another_country(offered, home, want):
    """An employer's list has no Lincoln University: "Other - Angola" was picked, being the first."""
    import json

    from playwright.sync_api import sync_playwright

    from jobagent.apply import forms
    assert forms.unlisted_option({"school_country": home}, offered) == want
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content((PROMPT_PAGE % (json.dumps(offered), "true")).replace("show(TOP, false)", "show(['Aalto University'], true)"))
        f = {"id": "q", "kind": "combobox", "prompt": True, "label": "Education 1 — School or University", "school_country": home}
        err = forms.fill_field(page, f, "Lincoln University in St. Louis", lambda v: None)
        pills = forms._pill_texts(page, f)
        browser.close()
    assert (err is None and pills == [want]) if want else (err and not pills)


def test_apartment_goes_in_line_2_or_else_line_1(monkeypatch):
    import copy

    from jobagent import config
    from jobagent.apply.answers import _county, _own_address, facts_text
    p = copy.deepcopy(config.profile())
    p["contact"]["address"] |= {"line2": "Apt 4B", "county": "Baltimore City"}
    f = lambda i, label, value="": {"id": i, "kind": "text", "label": label, "value": value}  # noqa: E731
    got = lambda *fs: {k: it.value for k, it in _own_address(list(fs), p).items()}  # noqa: E731
    # no apartment box, and a draft already holding the street alone and "… City County"
    assert got(f("1", "Address Line 1", "123 Main St"), f("c", "County", "Baltimore City County")) == \
        {"1": "123 Main St, Apt 4B", "c": "Baltimore City"}
    assert got(f("1", "Address Line 1"), f("2", "Address Line 2")) == {"1": "123 Main St", "2": "Apt 4B"}
    assert got(f("1", "Current Home Address"), f("2", "Address Line 2"), f("3", "Email Address")) == {"1": "123 Main St", "2": "Apt 4B"}  # An employer
    assert got(f("1", "Street Address"), f("2", "Street Address 2")) == {"1": "123 Main St", "2": "Apt 4B"}  # The apartment stood in both
    assert got(f("1", "Street Address"), f("2", "Street Address Line 2")) == got(f("1", "Street Address"), f("2", "Address 2")) == {"1": "123 Main St", "2": "Apt 4B"}
    assert got(f("1", "Current Home Address")) == {}, "one box may want all of it"
    others = [f("4", "Address"), f("5", "Home Address"), f("6", "Mailing Address"), f("7", "Address Line 2")]  # an employer's, a contact's
    assert "4" not in (g := got(f("1", "Current Home Address"), f("2", "Address Line 2"), *others)) and "5" not in g and "6" not in g and g["1"] == "123 Main St"
    assert _own_address([f("1", "Address Line 1")], config.profile()) == {}   # no apartment: as before
    assert "123 Main St, Apt 4B, Ann Arbor" in facts_text(p)   # or the pre-submit check takes the apartment out again
    assert "123 Main St, Ann Arbor" in facts_text(config.profile())
    assert _county({"county": "Washtenaw"}) == "Washtenaw County" and _county({"county": "Baltimore City"}) == "Baltimore City"


def test_workday_skills_box_is_filled_only_when_asked(monkeypatch):
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "resume_skills", lambda kind: ["Python", "SQL", "R", "Excel"])
    f = {"id": "s", "kind": "combobox", "prompt": True, "label": "Type to Add Skills", "value": ""}
    row = {"ats": "workday", "resume": "SDE"}
    assert answers._deterministic(f, config.profile(), row).value == ""
    monkeypatch.setattr(config, "settings", lambda: {"applying": {"workday_skills": True}})
    assert answers._deterministic(f, config.profile(), row).value == "Python, SQL, R, Excel"


@pytest.mark.parametrize("label, right", [
    ("Will you now or in the future require sponsorship to work in the United States?", "Yes"),
    ("Do you now, or will you in the future, require visa sponsorship?", "Yes"),
    ("Do you currently or will you ever need sponsorship?", "Yes"),
    ("Will you require sponsorship?", "Yes"),
    ("Will you require sponsorship for the position you are currently applying for?", "Yes"),
    ("Will you require sponsorship for this internship or a full-time role after it?", "Yes"),
    ("Do you currently require visa sponsorship?", "No"),
    ("Do you require sponsorship at this time?", "No"),
    ("Will you require sponsorship for this summer internship?", "No"),
    ("Are you authorized to work in the U.S. without sponsorship now or in the future?", "No"),
    ("Are you authorized to work in the U.S. without sponsorship for this internship?", "Yes"),
])
def test_sponsorship_now_is_told_apart_from_the_future(label, right):
    import copy

    from jobagent import config
    p = copy.deepcopy(config.profile())
    p["work_authorization"] |= {"requires_sponsorship_now_or_future": True, "requires_sponsorship_now": False}
    wrong = "No" if right == "Yes" else "Yes"
    assert _sensitive_conflict({"label": label}, right, p) is None
    assert _sensitive_conflict({"label": label}, wrong, p) is not None


def test_authorized_without_sponsorship_and_no_time_is_left_to_the_user():
    import copy

    from jobagent import config
    p = copy.deepcopy(config.profile())
    p["work_authorization"] |= {"requires_sponsorship_now_or_future": True, "requires_sponsorship_now": False}
    f = {"label": "Are you legally authorized to work in the United States without sponsorship?"}
    assert _sensitive_conflict(f, "Yes", p) and _sensitive_conflict(f, "No", p)


def test_undated_sponsorship_question_follows_its_own_setting():
    import copy

    from jobagent import config
    p = copy.deepcopy(config.profile())
    p["work_authorization"] |= {"requires_sponsorship_now_or_future": True, "requires_sponsorship_now": False,
                                "requires_sponsorship_undated": False}
    undated, future = {"label": "Will you require visa sponsorship?"}, {"label": "Will you now or in the future require sponsorship?"}
    assert _sensitive_conflict(undated, "No", p) is None and _sensitive_conflict(undated, "Yes", p)
    assert _sensitive_conflict(future, "Yes", p) is None and _sensitive_conflict(future, "No", p)


def test_future_sponsorship_question_can_be_left_to_the_applicant():
    import copy

    from jobagent import config
    p = copy.deepcopy(config.profile())
    p["work_authorization"] |= {"requires_sponsorship_now_or_future": True, "requires_sponsorship_undated": False,
                                "ask_future_sponsorship": True}
    future = {"label": "Will you now or in the future require sponsorship to work in the United States?"}
    assert _sensitive_conflict(future, "Yes, I will require sponsorship now or in the future", p)
    assert _sensitive_conflict(future, "No", p)
    assert _sensitive_conflict({"label": "Will you require visa sponsorship?"}, "No", p) is None


def test_llm_can_be_given_another_model(monkeypatch):
    from jobagent import llm as llm_mod
    _fake_llm(monkeypatch, lambda *a: None)
    assert llm_mod.LLM(model="reviewer").models == ["reviewer", "backup"]
    assert llm_mod.LLM(model="").models == llm_mod.LLM().models == ["primary", "backup"]


def test_parallel_temperature_errors_do_not_disable_the_model(monkeypatch):
    """Several threads send temperature 0 before the first 400 comes back: each switches to 1 and asks again."""
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from openai import BadRequestError
    together = threading.Barrier(4, timeout=5)

    def behaviour(model, key_no, kw):
        if kw["temperature"] != 1.0:
            together.wait()
            raise _api_error(BadRequestError, "'temperature' does not support 0.0 with this model")
    client = _fake_llm(monkeypatch, behaviour)
    client.slots = client.slots[:1]
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: client.json_chat("s", "u")["ok"], range(4))) == ["primary"] * 4


def test_a_posting_offers_sponsorship_only_when_it_says_so_outright():
    from jobagent.apply.answers import sponsorship_offer
    for yes in ("Visa sponsorship offered: yes", "H-1B sponsorship available; OPT welcome.", "We sponsor visas for this role.",
                "Visa sponsorship is available for this position."):
        assert sponsorship_offer("About us.\n" + yes), yes
    for no in ("", "We like sponsors.", "Visa sponsorship offered: no", "Visa sponsorship is not offered for this role.",
               "Lucid may but is not obligated to sponsor foreign national employees.", "We do not offer visa sponsorship.",
               "Sponsorship for work visas are not available for this program", "We offer visa sponsorship. Interns are not eligible for sponsorship.",
               "Must work without the need for visa sponsorship", "Company-sponsored social events are provided"):
        assert not sponsorship_offer(no), no


def test_sponsorship_answer_follows_the_employer():
    import copy
    import json
    from jobagent import config
    from jobagent.apply.answers import _sensitive_conflict, facts_text, job_profile
    p = copy.deepcopy(config.profile())
    p["work_authorization"] |= {"requires_sponsorship_now_or_future": False, "requires_sponsorship_if_offered": True,
                                "cpt_counts_when_named": True}
    row = {"screen_json": json.dumps({"sponsorship_offer": "We sponsor visas"})}
    offers, silent = job_profile(p, row), job_profile(p, {"screen_json": "{}"})
    future, now = {"label": "Will you now or in the future require sponsorship?"}, {"label": "Will you require sponsorship for this summer internship?"}
    assert _sensitive_conflict(future, "Yes", offers) is None and _sensitive_conflict(future, "No", offers)
    assert _sensitive_conflict(future, "No", silent) is None and _sensitive_conflict(future, "Yes", silent)
    assert _sensitive_conflict(now, "No", offers) is None and "now or in the future: Yes" in facts_text(offers)
    named = {"label": "Do you need an employer to sponsor you (for example: H-1B, OPT, CPT)?"}
    assert _sensitive_conflict(named, "Yes", silent) is None and _sensitive_conflict(named, "No", silent)
    f1 = {"label": "Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status, current F-1 visa)?"}
    assert _sensitive_conflict(f1, "No", silent) is None  # only with the setting
    p["work_authorization"]["f1_counts_when_named"] = True
    assert _sensitive_conflict(f1, "Yes", silent) is None and _sensitive_conflict(f1, "No", silent)
    f1_now = {"label": "Do you currently require sponsorship for employment visa status (e.g. H-1B visa, F1 visa)?"}
    assert _sensitive_conflict(f1_now, "Yes", silent) is None and _sensitive_conflict(f1_now, "No", silent)
    assert _sensitive_conflict({"label": "Will you require visa sponsorship, other than F-1?"}, "No", silent) is None
    # An employer: a student visa is the F-1, and the question itself says which answer it wants
    student = {"label": 'Will you now or in the future require employer sponsorship? If you will be working under a student visa for this role, please select "Yes."'}
    assert _sensitive_conflict(student, "Yes", silent) is None and _sensitive_conflict(student, "No", silent)
    assert _sensitive_conflict({"label": "Will you now or in the future require sponsorship? If you hold a student visa, select No."}, "No", silent) is None
    without = {"label": "Are you authorized to work in the U.S. without sponsorship (e.g. H-1B, F-1)?"}
    assert _sensitive_conflict(without, "No", silent) is None and _sensitive_conflict(without, "Yes", silent)
    # Farm Credit: CPT listed as the permit to work, not as the sponsorship
    as_permit = {"label": "Are you authorized to work in the U.S. (OPT, CPT, or other) without employer sponsorship now or in the future?"}
    assert _sensitive_conflict(as_permit, "Yes", silent) is None
    assert _sensitive_conflict(as_permit, "No", offers) is None and _sensitive_conflict(as_permit, "Yes", offers)
    del p["work_authorization"]["f1_counts_when_named"]
    permit = {"label": "Do you require work authorization / sponsorship to work in the required location?"}  # An employer
    assert _sensitive_conflict(permit, "Yes", silent)  # only with the setting
    p["work_authorization"]["work_permit_counts_when_named"] = True
    assert _sensitive_conflict(permit, "Yes", silent) is None and _sensitive_conflict(permit, "No", silent)
    assert _sensitive_conflict({"label": "Do you require sponsorship for work authorization?"}, "No", silent) is None  # sponsorship alone
    del p["work_authorization"]["work_permit_counts_when_named"]
    assert p["work_authorization"]["requires_sponsorship_now_or_future"] is False  # the shared profile is left alone
    del p["work_authorization"]["requires_sponsorship_if_offered"]
    assert job_profile(p, row) is p


def test_bare_dates_go_to_the_section_they_stand_in():
    """An employer: "Start date month" appears in the job entries and again in the school entries."""
    from jobagent.apply.resume_fill import resolve
    data = {"experience": [{"company": "A", "title": "x", "start": "2026-04", "end": "2026-07"}, {"company": "B", "title": "y", "start": "2024-06", "end": "2024-09"}],
            "education": [{"school": "U", "level": "master", "start": "2026-09", "end": "2028-05"}]}
    labels = [*(("Company name", "Title", "Start date month", "Start date year", "End date month", "End date year") * 2),
              "Education 1 — School", "Start date month", "Education 1 — Start date year", "End date month", "Education 1 — End date year"]
    seen: dict = {}
    fields = []
    for i, label in enumerate(labels):
        fields.append({"id": i, "label": label, "kind": "text", "value": "", "nth": seen.setdefault(label, 0)})
        seen[label] += 1
    got = resolve(fields, data)
    assert [got[i] for i in (2, 3, 4, 5)] == ["April", "2026", "July", "2026"]
    assert [got[i] for i in (8, 9, 10, 11)] == ["June", "2024", "September", "2024"]
    assert [got[i] for i in (13, 14, 15, 16)] == ["August", "2026", "December", "2027"]


def test_no_transcript_file_is_no_file():
    from jobagent.apply.runner import resolve_file
    assert resolve_file({"transcript": ""}, None, "transcript", "") is None


def test_a_follow_up_goes_by_the_answer_above(tmp_path, monkeypatch):
    """An employer: the Yes came from the kept answers, the LLM saw only "please provide alternate names" and wrote n/a."""
    import copy
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    monkeypatch.setattr(answers, "_shared_get", lambda k: {"value": "Yes"} if "known by" in k or "ever worked" in k else None)
    p, seen = copy.deepcopy(config.profile()), []
    p["name"]["preferred"] = "Al"

    class LLM:
        def json_chat(self, system, user, **kw):
            seen.append(user)
            return {"answers": {"b": {"value": "n/a"}, "d": {"value": "see above"}}}
    yes = lambda i, label: {"id": i, "kind": "radio", "label": label, "options": ["Yes", "No"], "value": "", "required": True}  # noqa: E731
    text = lambda i, label: {"id": i, "kind": "text", "label": label, "value": "", "required": True}  # noqa: E731
    page = [yes("a", "Have you ever been known by any other name?"), text("b", "If you replied 'Yes' to the question above, please provide alternate names used."),
            yes("c", "Have you ever worked on a farm?"), text("d", "If yes, please explain")]
    row = {"company": "Acme", "title": "Intern", "resume": "SDE", "ats": "workday", "id": "x"}
    got = {it.field["id"]: it.value for it in answers.plan(page, LLM(), p, row, tmp_path / "r.pdf", {}).items}
    assert got == {"a": "Yes", "b": f"Al {p['name']['last']} (preferred name)", "c": "Yes", "d": "see above"}
    assert '"question": "Have you ever worked on a farm?"' in seen[0] and seen[0].count('"answer": "Yes"') == 2
    for label in ("Previous name of company used on W-2", "Reference's other names used", "If yes, previous employer names used", "If yes, list the names of drugs used"):
        assert not answers._NAMES_USED.search(label)


def test_the_kind_of_sponsorship_goes_by_the_answer_above():
    from jobagent.apply import answers
    ask = "Will you now or in the future require sponsorship?"
    kind = lambda options, required=True, k="combobox": {"id": "k", "kind": k, "label": "If yes, what type of sponsorship?", "options": options, "value": "", "required": required}  # noqa: E731

    def run(before, said, options, required=True, k="combobox"):
        page = [{"id": "s", "kind": "radio", "label": ask, "options": ["Yes", "No"], "value": ""}, kind(options, required, k)]
        out = answers.Plan()
        out.items = [answers.Item(f, v, "llm") for f, v in zip(page, (before, said)) if v]
        answers._set_sponsorship_kind(out, page, None)
        return next((it.value for it in out.items if it.field["id"] == "k"), "stop" if out.unknown else None)
    for none in ("N/A", "Not applicable"):
        opts = ["Select One", none, "CPT", "H-1B", "OPT", "STEM OPT"]
        assert [run("No", v, opts) for v in (none, "CPT", "H-1B", "OPT", None)] == [none] * 5
        assert [run("Yes", v, opts) for v in ("CPT", none, "H-1B", "OPT", "STEM OPT", None)] == ["CPT"] + ["stop"] * 5
        assert run(None, "CPT", opts) == "stop"
    assert run("No", "H-1B", ["CPT", "H-1B"]) == "stop"
    assert run("No", "N/A for the internship; H-1B later", [], True, "text") == "N/A"
    assert answers._SPONSOR_KIND.search("Do you require sponsorship? If yes, what type of sponsorship?")
    assert run("No", "H-1B", [], True, "text") == "N/A" and run("No", None, [], False, "text") is None
    assert run("No", "No", ["Yes", "No"]) == "No"
    assert run("I do not require sponsorship", "H-1B", ["N/A", "H-1B"]) == "N/A" and run("I will require sponsorship", "N/A", ["N/A", "H-1B"]) == "stop"
    assert not answers._SPONSOR_KIND.search("Will you require any type of sponsorship now or in the future?")

    def after(*above, said="CPT", label="If yes, what type of sponsorship?", options=("N/A", "CPT", "H-1B")):
        page = [{"id": str(i), "kind": "radio", "label": q, "options": ["Yes", "No"], "value": v} for i, (q, v) in enumerate(above)]
        page.append({**kind(list(options)), "label": label})
        out = answers.Plan()
        out.items = [answers.Item(page[-1], said, "llm")]
        answers._set_sponsorship_kind(out, page, None)
        return next((it.value for it in out.items), "stop" if out.unknown else None)
    now, without = "Do you now require visa sponsorship?", "Can you work legally in the U.S. without sponsorship?"
    assert after((ask, "Yes"), (now, "No")) == "CPT" and after((ask, "Yes"), (without, "No")) == "CPT"
    assert after((ask, "No"), (without, "Yes")) == "N/A" and after((without, "Yes")) == "N/A" and after((without, "No"), said="H-1B") == "stop"
    for other in ("Are you a member of Sponsors for Educational Opportunity (SEO)?", "Were you referred by a sponsor?", "Have you joined a company-sponsored program?"):
        assert after((ask, "No"), (other, "Yes")) == "N/A" and after((ask, "Yes"), (other, "No")) == "CPT"
    kinds = "If yes, what kind? (If you do not require work authorization sponsorship please select Not Applicable)"
    for label in (kinds, "If yes, please specify the visa type", "What visa type would you need?", "Which visa will you require sponsorship for?"):
        first = "Do you require work authorization?"
        assert after((first, "Yes"), label=label) == "CPT" and after((first, "Yes"), label=label, said="H-1B") == "stop"
        assert after((first, "No"), label=label, said="OPT") == "N/A"
    # another question's kind, and the visa held today, are not this one's business
    assert after((ask, "No"), ("Do you have a license?", "Yes"), label="If yes, what kind?", said="Driver", options=("Driver", "CDL")) == "Driver"
    for label in ("What type of employment do you desire?", "What type of driver's license do you have?", "Which type(s) of internship are you applying for?"):
        assert after((ask, "No"), label=label, said="Full time", options=("Full time", "Part time")) == "Full time"
    assert after((ask, "No"), label="What is your current visa type?", said="F-1", options=("F-1", "H-1B")) == "F-1"
    assert after((ask, "Yes"), said="Yes - H-1B", options=("Yes - H-1B", "Yes - CPT", "No")) == "stop"
    out = answers.Plan()
    page = [{"id": "s", "kind": "radio", "label": ask, "options": ["Yes", "No"], "value": "No"}, kind(["CPT", "H-1B"], False)]
    out.items = [answers.Item(page[1], "CPT", "llm")]
    answers._set_sponsorship_kind(out, page, None)
    assert out.items == [] and out.unknown == []  # optional, and no N/A in the list: left empty
    assert answers._SPONSOR_KIND.search("Please select the type of sponsorship you require from the dropdown menu")


def test_the_question_a_follow_up_goes_with():
    from jobagent.apply.answers import _question_before
    q = lambda i, label, value="", kind="radio": {"id": i, "kind": kind, "label": label, "value": value, "options": ["Yes", "No"] if kind == "radio" else []}  # noqa: E731
    sponsor, felony = q("s", "1. Will you require sponsorship?", "Yes"), q("f", "2. Have you been convicted of a felony?", "No")
    phone, last = q("p", "Phone Number", "555", "text"), lambda label: q("z", label, "", "text")  # noqa: E731
    of = lambda label, page, now=(): (_question_before(last(label), [*page, last(label)], {}, set(now)) or {}).get("question", "")[:1]  # noqa: E731
    assert of("If yes, please explain", [sponsor, felony, phone]) == "2"
    assert of("If yes, relationship", [sponsor, q("n", "If yes, name", "N/A", "text")]) == "1"
    assert of("If you answered 'Yes' to requiring sponsorship above, which type?", [sponsor, felony]) == "1"
    assert of("If you answered yes to question 1, explain", [sponsor, felony]) == "1"
    assert of("If you answered yes to question 7, explain", [sponsor, felony]) == ""
    assert of("If yes, please explain", [sponsor, felony], {"f"}) == ""  # asked again right now: the page may show an old answer
    assert of("Favourite colour", [sponsor]) == ""
    # "Please Specify" under "If yes, … your right to work" = Other got the answer for "How did you hear"
    right = q("r", "3. If yes, please choose the option that best describes your right to work", "Other")
    assert of("Please Specify", [sponsor, right]) == "3" and of("Please explain.", [sponsor, felony]) == "2"
    assert of("Please specify your notice period", [sponsor]) == "" and of("If yes, please explain", [sponsor, {**right, "label": "If yes, which?"}]) == "1"


def test_own_school_is_found_when_the_llm_cannot_answer(tmp_path, monkeypatch):
    """An employer: "Which college did you attend?" came back unknown, with the long list read or not."""
    import copy
    from jobagent import config
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "_resume_for_llm", lambda *a: "resume")
    p, pdf = copy.deepcopy(config.profile()), tmp_path / "r.pdf"
    own = p["education"][0]["school"]

    class LLM:
        def json_chat(self, *a, **kw):
            return {"answers": {"q": {"value": "__UNKNOWN__"}}}
    row = {"company": "Acme", "title": "Intern", "resume": "SDE", "ats": "greenhouse", "id": "x"}
    for i, (options, want) in enumerate((([], own), (["Abilene Christian University (TX)", own + " (MO)", "Other"], own + " (MO)"),
                                           (["Abilene Christian University (TX)", "Other"], own))):  # list read only in part
        f = {"id": "q", "kind": "combobox", "label": f"Which college did you attend? ({i})", "required": True, "value": "", "options": options, "nth": 0, "editable": True}
        plan = answers.plan([f], LLM(), p, row, pdf, {})
        assert [it.value for it in plan.items] == [want] and not plan.unknown
    assert answers.plan([{**f, "nth": 1}], LLM(), p, row, pdf, {}).unknown  # a second box is for another school


WORKDAY_FILES = """<main><h2>My Experience</h2><section><h3>Skills</h3><div>Type to Add Skills</div><input></section>
 <section><h3>Resume/CV</h3><div>Upload a file (5MB max)</div><div><input type="file" id="cv"></div></section>
 <section><h3>Supporting Documents</h3><div>Upload a file (5MB max)</div><div><input type="file" id="other"></div></section></main>"""


def test_workday_resume_box_is_named_after_its_section():
    # The box says only "Upload a file (5MB max)", so after the draft's old resume was removed nothing
    # new was uploaded; the Review page then said "Resume/CV — No Response"
    from types import SimpleNamespace
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    from jobagent.apply.adapters import Workday
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content(WORKDAY_FILES)
        cv, other = [f for f in forms.snapshot(page, "main").fields if f["kind"] == "file"]
        assert _deterministic(cv, PROFILE, {"resume": "SDE"}).value == "resume"
        assert _deterministic(other, PROFILE, {"resume": "SDE"}) is None
        ctx = SimpleNamespace(row={"resume": "SDE"})
        page.set_content("<body><h3>Resume/CV</h3><p>No Response</p><h3>Websites</h3><p>No Response</p></body>")
        assert any("简历文件" in x for x in Workday().check_before_submit(page, ctx))
        page.set_content("<body><h3>Resume/CV</h3><p>Resume_A.pdf</p><h3>Websites</h3><p>No Response</p></body>")
        assert not Workday().check_before_submit(page, ctx)
        b.close()


def test_major_past_the_first_hundred_options_is_searched_for():
    # The list loads 100 at a time and stopped at "European Studies"
    from jobagent.apply.forms import broader_majors
    from jobagent.apply.resume_fill import resolve
    data = {"experience": [], "education": [{"school": "A University", "field": "Mathematics and Applied Mathematics", "level": "bachelor"}]}
    fields = [{"id": i, "kind": "combobox", "label": f"Education 1 — {name}", "editable": True, "nth": 0, "options": []}
              for i, name in (("s", "School"), ("d", "Discipline"))]
    fields[1]["options"] = [f"Field {i}" for i in range(100)]
    assert resolve(fields, data)["d"] == "Mathematics and Applied Mathematics"
    fields[1]["options"] = ["Accounting", "History"]  # a complete list without it is still a question for the user
    assert not resolve(fields, data).get("d")
    assert broader_majors("Mathematics and Applied Mathematics")[0] == "Mathematics"


def test_a_campus_event_question_is_not_about_the_school():
    from jobagent.apply.answers import _WHICH_SCHOOL
    assert not _WHICH_SCHOOL.search("Which Celonis campus event or university career fair did you attend? (Select 'Not applicable', if you haven't attended one yet)")
    assert _WHICH_SCHOOL.search("Which university do you currently attend?") and _WHICH_SCHOOL.search("What school are you attending?")


def test_private_mail_never_reaches_the_llm():
    # Bank, shop and travel mail passed the subject filter
    from jobagent.inbox import is_job_mail, triage
    assert triage("HAPPY THANKSGIVING! Feast your eyes on millions of deals.", "store@amazon.com") == "skip"
    for subject, sender, body, bulk in (
            ("You received money with Zelle®", "Chase <no.reply@chase.com>", "Alex sent you $20.00", False),
            ("Offer confirmed: your complimentary consultation", "offers@mcmap.chase.com", "Meet our team about your career goals", True),
            ("We received your request to replace your card", "no.reply@chase.com", "Your new card is on its way", False),
            ("Your health assessment", "clinic@health.example", "Please fill in this form before your visit", False)):
        assert not is_job_mail(subject, sender, body, bulk), subject
    assert is_job_mail("Thank you for applying to Acme", "jobs@acme.com", "Thanks for your interest in the Data Intern position", True)
    assert is_job_mail("Pre-Interview Assessment with BlackRock", "x@mail.modernhire.com", "Complete the assessment for the role", False)
    assert is_job_mail("Quick chat this week?", "Dana <dana@acme.com>", "I'm on the recruiting team at Acme", False)
    assert is_job_mail("Update", "acme@myworkday.com", "", False)


def test_inbox_reads_every_mailbox_and_says_which_it_cannot(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from jobagent import code_access, config, inbox
    from jobagent.apply.mail import Mailbox
    from jobagent.db import DB
    cfg = {"inbox": {"read_job_mail": True, "also_read": ["Old@x.com"]}}
    monkeypatch.setattr(config, "settings", lambda: cfg)
    monkeypatch.setattr(config, "profile", lambda: {"contact": {"email": "new@x.com"}})
    monkeypatch.setattr(inbox.Mailbox, "from_env", staticmethod(lambda a: None))
    saved = {"old@x.com"}
    monkeypatch.setattr(code_access, "mailbox", lambda a: Mailbox(a, "p") if a in saved else None)
    boxes, missing = inbox.job_mailboxes()
    assert [b.address for b in boxes] == ["old@x.com"] and missing == ["new@x.com"]
    starts = {}

    def fetch(box, since):
        starts[box.address] = since
        return [{"msg_id": m, "received": "2026-12-23T10:00:00-06:00", "sender": "x@acme.com", "subject": "Thank you for applying to Acme",
                 "text": "", "links": [], "preset": {"kind": "applied", "company": "Acme", "action": False, "deadline": "", "link": "", "summary": ""}}
                for m in ("same", box.address)]
    monkeypatch.setattr(inbox, "fetch", fetch)
    db = DB(tmp_path / "t.db")
    inbox.scan(db, None)
    saved.add("new@x.com")  # set up later: read from 30 days back, while the old one goes on from its last scan
    inbox.scan(db, None)
    now = datetime.now(timezone.utc)
    assert (now - starts["new@x.com"]).days >= 29 and (now - starts["old@x.com"]).days == 0
    assert {r[0] for r in db.conn.execute("select msg_id from inbox_items")} == {"same", "old@x.com", "new@x.com"}
    cfg["inbox"]["read_job_mail"] = False  # without the applicant's agreement the saved login is for codes only
    assert inbox.job_mailboxes() == ([], ["new@x.com", "old@x.com"])


def test_company_names_in_confirmation_subjects():
    from jobagent.inbox import sender_company
    g = "x@us.greenhouse-mail.io"
    assert sender_company(g, "Thank you for applying to Graham Capital Management, L.P.").startswith("Graham Capital Management, L.P")
    assert sender_company(g, "Thank you for applying to Corcept Therapeutics - Data Science & Engineering Intern - Market") == "Corcept Therapeutics"
    assert sender_company(g, "Thank you for applying to Smartsheet (University)") == "Smartsheet"
    assert sender_company("noreply@campuscareers.bofa.com", "Bank of America Application Update") == "Bank of America"
    assert sender_company("jobs@chicagotrading.com", "Chicago Trading Company - Thank you for your interest") == "Chicago Trading Company"


def test_workday_step_is_read_only_after_the_last_one_has_left():
    # The heading said Application Questions while the resume box of My Experience was still there
    from playwright.sync_api import sync_playwright
    from jobagent.apply import forms
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()
        page.set_content('<div data-automation-id="applyFlowPage"><h2>My Experience</h2><div id="old"><h4>Resume/CV</h4>'
                         '<label for="f">Upload a file (5MB max)*</label><input id="f" type="file"></div></div>')
        snap, sig = forms.snapshot(page, "main, body"), forms.page_signature(page)
        ids = [f["id"] for f in snap.fields]
        assert ids and forms.wait_until_left(page, sig, ids)  # not moved on (an error on the page): no waiting
        page.evaluate("""() => { document.querySelector('h2').textContent = 'Application Questions 1 of 2';
            setTimeout(() => { document.getElementById('old').outerHTML = '<label for="q">Debarred?*</label><input id="q">'; }, 1200); }""")
        assert "file" in [f["kind"] for f in forms.snapshot(page, "main, body").fields]
        assert forms.wait_until_left(page, sig, ids)
        assert [f["label"].strip("* ") for f in forms.snapshot(page, "main, body").fields] == ["Debarred?"]
        b.close()


def test_workday_never_registers_under_another_address_than_the_applications():
    from types import SimpleNamespace
    import pytest
    from jobagent.apply import adapters
    w = adapters.Workday()
    w._auth_page = lambda page: True
    ctx = SimpleNamespace(mode="submit", accounts_in_dry_run=False, credentials=("old@x.com", "pw"), profile={"contact": {"email": "new@x.com"}},
                          workday_auth_attempts=0)
    with pytest.raises(adapters.Blocked, match="credentials.txt"):
        w.handle_auth(None, None, ctx)


def test_workday_activation_link_is_opened_only_with_consent_and_only_on_that_site(monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    import pytest
    from jobagent import code_access, config
    from jobagent.apply import adapters
    from jobagent.apply.mail import Mailbox
    good = "https://acme.wd5.myworkdayjobs.com/en-US/Careers/activate/abc123"
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(Mailbox, "_messages", lambda self, sender, since, naming="": [
        (now, "Verify", "https://evil.example/acme.wd5.myworkdayjobs.com/x/activate/bad https://other.wd5.myworkdayjobs.com/en-US/C/activate/bad " + good)])
    asked, opened, cfg = [], [], {"inbox": {}}
    monkeypatch.setattr(code_access, "mailbox", lambda a: asked.append(a) or Mailbox(a, "p"))
    monkeypatch.setattr(config, "settings", lambda: cfg)
    monkeypatch.setattr(adapters, "settle", lambda *a: None)
    w = adapters.Workday()
    monkeypatch.setattr(w, "_visible", lambda page, auto: None)
    page = SimpleNamespace(url="https://acme.wd5.myworkdayjobs.com/en-US/Careers/login", goto=lambda url, **kw: opened.append(url))
    ctx = SimpleNamespace(mailbox=None, credentials=("me@x.com", "pw"), workday_verified=False)
    with pytest.raises(adapters.Blocked, match="激活"):
        w._verify_via_email(page, ctx, fresh=True, since=now)
    assert not asked and not opened
    cfg["inbox"]["open_activation_links"] = True
    w._verify_via_email(page, ctx, fresh=True, since=now)
    assert asked == ["me@x.com"] and opened == [good] and ctx.workday_verified
    # one address, many employers
    host, now = "https://wd12.myworkdaysite.com", datetime.now(timezone.utc)
    monkeypatch.setattr(Mailbox, "_messages", lambda self, sender, since, naming="": [
        (now, "Verify", f"{host}/recruiting/beta/Jobs/activate/b1 {host}/en-US/recruiting/acme/Jobs/activate/a1")])
    page.url, ctx.mailbox = f"{host}/recruiting/acme/Jobs/login", None
    w._verify_via_email(page, ctx, fresh=True, since=now)
    assert opened[-1] == f"{host}/en-US/recruiting/acme/Jobs/activate/a1"


def test_a_long_question_reaches_the_llm_with_its_end():
    from jobagent.apply.answers import _describe
    q = "We must comply with U.S. export control laws. " * 8 + "Are you a citizen of Iran, Cuba, North Korea or Syria?"
    assert _describe({"id": "a", "kind": "combobox", "label": q})["label"] == q
    long = _describe({"id": "a", "kind": "combobox", "label": "x " * 3000 + "Do you agree?"})["label"]
    assert long.endswith("Do you agree?") and len(long) < 2100


def test_todays_date_is_never_left_to_the_model(monkeypatch):
    """The model's clock is UTC: every evening it signed with tomorrow's date."""
    from datetime import datetime as real, timezone
    from jobagent.apply import answers

    class Evening(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 12, 24, 2, 0, tzinfo=timezone.utc).astimezone(tz)

    class Today(answers.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 23)
    monkeypatch.setattr(answers, "datetime", Evening), monkeypatch.setattr(answers, "date", Today)
    sign = {"label": "I certify that the facts set forth … signature"}
    assert answers._own_day(sign, "Alex Rivera, 12/24/2026") == "Alex Rivera, 12/23/2026"
    assert answers._own_day(sign, "Alex Rivera, December 24, 2026") == "Alex Rivera, December 23, 2026"
    assert answers._own_day({"label": "Earliest start date"}, "12/24/2026") == "12/24/2026"  # not a signature
    assert all(answers._TODAY.search(x) for x in ("date", "today s date", "signature date")) and not answers._TODAY.search("start date")


def test_where_did_you_hear_is_not_the_linkedin_address():
    """Hex: "How did you hear about Hex? (eg LinkedIn, Friend, Product Hunt, etc.)" got the profile's address."""
    from jobagent import config
    from jobagent.apply import answers
    row = {"company": "Hex", "title": "Intern", "resume": "SDE", "ats": "ashby"}
    f = lambda label: {"id": "h", "kind": "text", "label": label, "value": "", "nth": 0}  # noqa: E731
    assert answers._deterministic(f("How did you hear about Hex? (eg LinkedIn, Friend, Product Hunt, etc.)"), config.profile(), row) is None
    assert "linkedin.com" in answers._deterministic(f("LinkedIn Profile"), config.profile(), row).value


def test_confirmations_are_stored_every_few_minutes_without_the_llm(tmp_path, monkeypatch):
    """Today's applications showed no confirmation, as the mailbox was read once a day."""
    from jobagent import inbox
    from jobagent.apply.mail import Mailbox
    from jobagent.db import DB
    bodies = {"1": ("Thank you for applying to Acme", "We received your application for the intern role."), "2": ("Thank you for applying to Globex", "We will not be moving forward with your application for the role."),
              "3": ("Your interview with Initech", "Please schedule your interview."), "4": ("Your weekly deals", "Sale")}
    opened = []

    class Imap:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, *a): pass
        def select(self, *a, **k): assert k["readonly"]
        def search(self, *a): return "OK", [b" ".join(k.encode() for k in bodies)]

        def fetch(self, nums, what):
            text = lambda n: (f"Message-ID: <{n}>\r\nFrom: Jobs <no-reply@greenhouse.io>\r\nSubject: {bodies[n][0]}\r\nDate: {time.strftime('%a, %d %b %Y %H:%M:%S +0000', time.gmtime())}\r\n\r\n" + (bodies[n][1] if what == "(BODY.PEEK[])" else "")).encode()  # noqa: E731
            if what == "(BODY.PEEK[])":
                opened.append(nums.decode())
            return "OK", [(n.encode() + b" (X", text(n)) for n in nums.decode().split(",")]
    import time
    monkeypatch.setattr(inbox.imaplib, "IMAP4_SSL", Imap)
    monkeypatch.setattr(inbox, "job_mailboxes", lambda: ([Mailbox("me@x.com", "p")], []))
    db = DB(tmp_path / "t.db")
    assert inbox.scan_confirmations(db) == 1 and opened == ["1", "2"]  # the interview is left for the daily scan, unread
    assert [tuple(r) for r in db.conn.execute("select company, kind from inbox_items")] == [("Acme", "applied")]
    assert inbox.scan_confirmations(db) == 0 and opened == ["1", "2", "2"]  # what is stored is not read again
    assert db.meta("inbox_last_scan:me@x.com") is None


def test_country_under_a_hometown_question_is_not_the_address(tmp_path, monkeypatch):
    """An employer: hometown, "State/Province/Region:", "Country:" got United States, and the final check stopped it."""
    from jobagent import config
    from jobagent.apply import answers, audit
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "answer_cache.json")   # never touch data/
    seen = []

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            seen.append(user)
            return {"answers": {"t": {"value": "Springfield", "basis": "resume"}, "s": {"value": "Hubei", "basis": "resume"}, "c": {"value": "China", "basis": "resume"}}}

    profile = config.profile()
    mk = lambda i, kind, label, **k: {"id": i, "kind": kind, "label": label, "required": True, "value": "", "nth": 0, "options": [], **k}  # noqa: E731
    lands = ["United States", "China", "Canada"]
    form = [mk("p", "select", "Country", options=lands), mk("t", "text", "We love to know where our applicants are from. Where is your hometown?"),
            mk("s", "text", "State/Province/Region:"), mk("c", "combobox", "Country:", options=lands)]
    p = answers.plan(form, FakeLLM(), profile, {"company": "T", "title": "x"}, config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    assert {i.field["id"]: i.value for i in p.items} == {"p": "United States", "t": "Springfield", "s": "Hubei", "c": "China"}
    assert "hometown asked just above" in seen[0]
    done = [{**f, "value": v} for f, v in zip(form, ("United States", "Springfield", "Hubei", "China"))]
    assert audit.rule_problems(done, profile, {"company": "T", "title": "x", "resume": "SDE"}) == []
    assert [x.item for x in audit.rule_problems([done[1], done[0] | {"value": "China", "label": "Phone Country Code"}], profile, {"company": "T", "title": "x", "resume": "SDE"})] == [1]


@pytest.mark.parametrize("text", [
    "I authorize Acme to conduct a background check and I release Acme and all persons supplying information from all liability arising from it.",
    "I consent to a background check and agree that any dispute will be decided by binding arbitration and waive my right to a jury trial.",
    "I agree to a drug test and shall indemnify and hold harmless Acme from any claims.",
    "I certify that I am at least 18 years of age and hereby waive and release all claims against Acme."])
def test_a_yes_to_a_background_check_is_no_yes_to_the_arbitration_beside_it(text, monkeypatch):
    from jobagent.apply import answers
    monkeypatch.setattr(answers, "extra_answers", lambda: ((r"background check|drug test|at least 18", "Yes"), (r"applicant non-?disclosure agreement", "Yes")))
    box = {"id": "x", "kind": "checkbox_single", "label": text, "note": ""}
    assert answers.binds(box, True, "Acme")
    assert not answers.binds({**box, "label": "I consent to a background check."}, True, "Acme")
    assert not answers.binds({**box, "label": "I agree to the Applicant Non-Disclosure Agreement."}, True, "Acme")


def test_the_small_print_can_count_cpt_as_sponsorship():
    """An employer: only the line under the question says "Includes CPT/OPT", so Yes is the applicant's own rule."""
    import copy

    from jobagent import config
    from jobagent.apply import answers
    p = copy.deepcopy(config.profile())
    p["work_authorization"] |= {"requires_sponsorship_now_or_future": False, "requires_sponsorship_now": False, "requires_sponsorship_undated": False, "cpt_counts_when_named": True, "ask_future_sponsorship": False}
    ask = {"label": "Will you now or in the future require sponsorship for employment visa status in this country?", "note": "Includes CPT/OPT and H1B adjacent work authorization."}
    assert answers._sensitive_conflict(ask, "Yes", p) is None and answers._sensitive_conflict(ask, "No", p)
    assert answers._sensitive_conflict({**ask, "note": ""}, "Yes", p) and answers._sensitive_conflict({**ask, "note": ""}, "No", p) is None


def test_a_subject_in_a_broken_encoding_is_read_all_the_same():
    """An advert's gb2312 subject held a byte gb2312 doesn't have: every reading of the mailbox stopped there."""
    import base64
    from jobagent.inbox import _decode
    bad = "=?gb2312?B?" + base64.b64encode("你好".encode("gb2312") + b"\xa8 \xff").decode() + "?="
    assert _decode(bad).startswith("你好") and _decode("=?nonsense?B?aGk=?= there").startswith("hi")
    assert "Acme" in _decode("=?utf-8?B?SGVsb?= Acme")  # base64 cut off in the middle
    assert _decode("=?utf-8?B?" + base64.b64encode("谢谢 Acme".encode()).decode() + "?=") == "谢谢 Acme" and _decode(None) == ""
    import inspect
    from jobagent.apply import mail
    assert "make_header" not in inspect.getsource(mail.Mailbox) + inspect.getsource(mail._confirmation_headers)  # the code and confirmation readers too


@pytest.mark.parametrize("word", ["", "legally ", "lawfully "])
def test_authorized_to_legally_work_is_the_same_question(word):
    """Linde: "Are you authorized to legally work in the United States? If offered …": "No" would have gone through."""
    from jobagent import config
    from jobagent.apply import answers
    f = {"kind": "radio", "options": ["Yes", "No"], "label": f"Are you authorized to {word}work in the United States? If offered employment, you will be required to present documentation."}
    assert answers._sensitive_conflict(f, "Yes", config.profile()) is None and answers._sensitive_conflict(f, "No", config.profile())
    g = {**f, "label": f"Do you now, or will in the future, require sponsorship from an employer to obtain or maintain your authorization to {word or 'legally '}work in the United States?"}
    p = {**config.profile(), "work_authorization": {**config.profile()["work_authorization"], "requires_sponsorship_now_or_future": False}}
    assert answers._sensitive_conflict(g, "Yes", p) and answers._sensitive_conflict(g, "No", p) is None  # that one is about sponsorship


def test_employer_support_for_a_permit_is_the_sponsorship_question():
    from jobagent import config
    from jobagent.apply import answers
    p = {**config.profile(), "work_authorization": {**config.profile()["work_authorization"], "authorized_to_work_in_us": True, "requires_sponsorship_now_or_future": False}}
    f = {"kind": "radio", "options": ["Yes", "No"], "label": "Will you require employer support to obtain or maintain authorization to work in the United States?"}
    assert answers._sensitive_conflict(f, "No", p) is None and answers._SPONSOR.search(f["label"])
    # The same question in other words
    for w in ("Company assistance", "the Company's help", "employer assistance"):
        g = {**f, "label": f"Will you now or in the future require {w} to obtain authorization to work in the job location?"}
        assert answers._sensitive_conflict(g, "No", p) is None and answers._SPONSOR.search(g["label"]), w
    assert not answers._SPONSOR.search("Do you have company support experience?")
    assert not answers._SPONSOR.search("Did you use company assistance to obtain your degree?")
    # asked the other way round, "No" would say that the applicant can't work there; "Yes" was stopped and "No" went through
    for w in ("Are you able to work in the U.S. without company assistance to obtain work authorization?",
              "Are you authorized to work in the U.S. without the company's help to obtain or maintain a visa?"):
        assert answers._sensitive_conflict({**f, "label": w}, "Yes", p) is None and answers._sensitive_conflict({**f, "label": w}, "No", p), w
    # and these have nothing to do with it
    for w in ("Do you need company assistance to obtain a parking permit?", "Did you receive employer assistance to maintain your forklift operator's permit?",
              "Would you be willing to relocate without company assistance?"):
        assert all(answers._sensitive_conflict({**f, "label": w}, v, p) is None for v in ("Yes", "No")), w


def test_the_facts_name_a_minor_so_the_final_check_knows_it():
    """All five resume PDFs list one; without it here the check called it made up."""
    import copy
    from jobagent import config
    from jobagent.apply.answers import facts_text
    p = copy.deepcopy(config.profile())
    assert "minor:" not in facts_text(p)
    p["education"][0]["minor"] = "Statistics"
    assert "; minor: Statistics" in facts_text(p)


def test_a_question_that_counts_student_visas_as_sponsorship():
    from jobagent.apply.answers import _names_own_status
    q = "Will you now or in the future require sponsorship to obtain a US Work authorization for employment with Bose? This includes student visas and visa extensions."
    assert _names_own_status(q, {"f1_counts_when_named": True}) and not _names_own_status(q, {})
    assert not _names_own_status("Will you require sponsorship? This does not include student visas.", {"f1_counts_when_named": True})
    listed = "Do you need or will you need sponsorship for a work visa ({}) now or in the future?"  # Snohomish PUD
    assert _names_own_status(listed.format("H-1B, H4, TN, student visa, etc…"), {"f1_counts_when_named": True})
    assert not _names_own_status(listed.format("H-1B, H4, TN, student visa, etc…"), {})
    for other in ("H-1B, TN, etc.", "i.e. H-1B visa, expiring student visa, etc."):
        assert not _names_own_status(listed.format(other), {"f1_counts_when_named": True}), other


REPUBLIC = ("Will you now or in the future require employment-based immigration sponsorship to work for our company (for example, H-1B, TN, L-1, E-3, O-1, Adjustment of Status portability, etc.)? "
            "Note: {}")


@pytest.mark.parametrize("label, named", [
    ("Will you require work authorization sponsorship by our company now or in the future? For example, if you are temporarily authorized to work pursuant to an F-1 "
     "student visa, H-1B visa, or similar status, but will require company sponsorship in the future, you should answer \"Yes\".", False),  # An employer
    ("Will you now or in the future require IMEG to commence (\"sponsor\") an immigration case in order to employ you? For example, you may be currently on an F-1 visa or OPT "
     "and, upon the exhaustion of this status, will be seeking sponsorship for an H1-B, or other employment-based immigration case.", False),
    ("Do you now, or will you in the future, require sponsorship to work for Pulte (e.g. H-1B visa status, or F-1 needing conversion to H-1B or TN)?", False),
    ("Will you now or in the future require sponsorship for employment visa status (e.g., H-1B, TN, etc.)? \"Sponsorship\" includes any situation where the company must file a "
     "petition to obtain or maintain your work authorization, including shifting from a student visa (like F-1 OPT or CPT) to an employer-sponsored status (like H-1B)", False),  # Take-Two
    ("Will you require sponsorship? Sponsorship includes a student visa (like F-1 OPT or CPT) and moving to an employer-sponsored status (like H-1B)", True),
    ("Will you now or in the future require sponsorship and/or support for employment visa status (for example, H-1B, L-1, TN visa status)? For purposes of this question, "
     "\"sponsorship and/or support for employment visa status\" means an H-1B visa petition, an O-1 visa petition, an E-3 visa petition, TN status and 'job flexibility benefits'. "
     "\"Will you in the future require sponsorship\" means that even if you currently have U.S. employment authorization (for example, through F-1 Optional Practical Training (OPT) or "
     "Curricular Practical Training (CPT)), you will require sponsorship in the future to continue working when your current work authorization expires.", False),  # An employer
    ("Will you now or in the future require employer sponsorship for employment authorization (for example, H-1B, O-1, TN), including after the expiration of any "
     "student work authorization such as OPT or CPT?", False),  # Lamb Weston
    ("Will you now or in the future require sponsorship for employment visa status? (Note: This also includes circumstances where your current work authorization is temporary or "
     "tied to an educational program-such as F-1 OPT or CPT, and you will eventually require employer sponsorship to continue working. If this applies to you, please answer 'Yes'.)", False),  # Tudor
    ("Will you require sponsorship? This also includes work authorization that is temporary or tied to an educational program such as F-1 OPT or CPT.", True),
    ("Will you require sponsorship? This includes circumstances where your work authorization is tied to an educational program such as F-1 OPT or CPT, or you will eventually require "
     "employer sponsorship.", True),
    ("Will you require sponsorship? It includes cases where your work authorization is tied to an educational program such as F-1 OPT, and you will eventually require employer "
     "sponsorship, and it includes CPT.", True),
    ("Will you now or in the future require \"sponsorship for an immigration-related employment benefit?\" For purposes of this question, it means \u201cthe submission by the Family "
     "Office to U.S. immigration or consular officials of forms requesting approval of: *an H-1B visa petition, *TN status, *any employment-based visa petition on behalf of an individual in "
     "F-1, F-2, J-1, L-1, L-2, or any other nonimmigrant visa status, and *\u2018job flexibility benefits\u2019", False),  # OceanX
    ("Will you require sponsorship, such as a petition on behalf of an individual in H-1B status, or support for F-1 CPT?", True),
    ("2. Will you need Snap to sponsor you for a visa to work legally in the United States, now or in the future (meaning you will need visa sponsorship by an employer in order "
     "to work in the United States)?* * Candidates in F1 OPT/CPT status should answer \"Yes\" to Question 3 when they anticipate they will require sponsorship to continue "
     "employment beyond their OPT/CPT status. Candidates eligible to renew employment authorization without Snap’s sponsorship should answer “No” to Question 2.", False),
    ("Will you require sponsorship? Candidates in F1 OPT/CPT status should answer \"Yes\".", True),
    (REPUBLIC.format("Individuals working pursuant to F-1 OPT/STEM OPT/CPT and planning to ask for employment sponsorship in the future should answer “Yes.”"), False),
    (REPUBLIC.format("Candidates on F-1 OPT or CPT who plan to seek sponsorship later should select 'Yes'."), False),
    (REPUBLIC.format("Those in F-1 status (OPT, CPT) and intending to request company sponsorship in the future must answer Yes"), False),
    # F-1, OPT or CPT itself gets the Yes there
    (REPUBLIC.format("Individuals working pursuant to F-1 OPT/STEM OPT/CPT should answer “Yes.”"), True),
    (REPUBLIC.format("Individuals working pursuant to F-1 OPT/STEM OPT/CPT or planning to ask for employment sponsorship in the future should answer “Yes.”"), True),
    (REPUBLIC.format("Individuals working pursuant to F-1 OPT and planning to ask for CPT sponsorship in the future should answer “Yes.”"), True),
    (REPUBLIC.format("Individuals working pursuant to F-1 OPT and planning to ask for employment sponsorship in the future should answer “Yes.” So should anyone on CPT."), True),
    (REPUBLIC.format("Individuals working pursuant to F-1 OPT and planning to work in the future should answer “Yes.”"), True),
    (REPUBLIC.format("").replace("O-1,", "O-1, F-1 CPT,"), True),
    ("Will you require sponsorship? Candidates in F1 OPT/CPT status should answer \"Yes\" when they apply.", True),
    ("Will you require sponsorship once your OPT or CPT expires?", False),
    ("Will you need employer sponsorship upon the expiration of your F-1 OPT or STEM OPT?", False),
    ("Will you require sponsorship after completion of your Optional Practical Training (OPT)?", False),
    ("Upon completion of your degree, will you require OPT, CPT, or H-1B sponsorship?", True),  # what ends is something else, and OPT is what is asked for
    ("After completion of your studies will you need sponsorship, including OPT or CPT, to work in the United States?", True),
    ("Will you require sponsorship following the end of your internship to continue on CPT or OPT?", True),
    ("Will you require sponsorship when you begin work, for example CPT or OPT, or when your current status expires?", True),
    ("Will you require sponsorship (H-1B, CPT, OPT), also after the expiration of your current status?", True),
    ("Will you need sponsorship, even if you currently have work authorization through F-1 OPT? Sponsorship includes CPT and OPT.", True),
    ("Do you require sponsorship? Answer yes even if you currently have F-1 CPT, since CPT counts as sponsorship and you will require sponsorship in the future", True),
    ("Do you require sponsorship, even if you currently hold a F-1 visa, or if you will need sponsorship in the future", True),
    ("Will you require sponsorship? Even if you currently have work authorization (e.g., F-1 OPT, CPT), you will require employer sponsorship in the future", False),
    ("Do you require sponsorship, for example F-1, or F-1 needing conversion to H-1B?", True),
    ("Do you require sponsorship for employment visa status (e.g., H-1B visa status, current F-1 visa)?", True),  # An employer
    ("Will you need sponsorship (for example: H-1B, OPT, CPT)?", True)])
def test_f1_as_todays_status_of_somebody_who_needs_sponsorship_later(label, named):
    """Such a question is about later, so No for an employer that offers none; one that counts F-1 itself stays Yes."""
    from jobagent.apply.answers import _names_own_status, _needs_sponsorship
    wa = {"requires_sponsorship_now_or_future": False, "f1_counts_when_named": True, "cpt_counts_when_named": True}
    assert _names_own_status(label, wa) is named and _needs_sponsorship(label, wa) is named
    assert _needs_sponsorship(label, {**wa, "requires_sponsorship_now_or_future": True})


def test_republics_question_is_not_stopped():
    """The No the program had written itself was held to go against the profile. An employer that offers sponsorship gets Yes."""
    import copy

    from jobagent import config
    from jobagent.apply.answers import _sensitive_conflict
    prof = copy.deepcopy(config.profile())
    prof["work_authorization"] |= {"requires_sponsorship_now_or_future": False, "requires_sponsorship_now": False, "f1_counts_when_named": True, "cpt_counts_when_named": True}
    f = {"kind": "radio", "options": ["Yes", "No", "Unsure or I need clarification"],
         "label": REPUBLIC.format("Individuals working pursuant to F-1 OPT/STEM OPT/CPT and planning to ask for employment sponsorship in the future should answer “Yes.”")}
    assert not _sensitive_conflict(f, "No", prof) and _sensitive_conflict(f, "Yes", prof)
    prof["work_authorization"]["requires_sponsorship_now_or_future"] = True
    assert _sensitive_conflict(f, "No", prof) and not _sensitive_conflict(f, "Yes", prof)
    named = {**f, "label": REPUBLIC.format("Individuals working pursuant to F-1 OPT/STEM OPT/CPT should answer “Yes.”")}
    prof["work_authorization"]["requires_sponsorship_now_or_future"] = False
    assert _sensitive_conflict(named, "No", prof) and not _sensitive_conflict(named, "Yes", prof)


@pytest.mark.parametrize("label, named", [
    ("Do you require work authorization / sponsorship to work in the United States?", True),  # An employer: the applicant's own Yes
    ("Will you now or at any time in the future require work authorization or visa sponsorship from AECC or AECI?", False),  # Arkansas Electric
    ("Will you require work authorization or sponsorship from our company?", False), ("Will you require work authorization or sponsorship by the employer?", False),
    ("Do you require work authorization or sponsorship from time to time?", True)])
def test_a_permit_from_the_employer_is_none_from_the_school(label, named):
    from jobagent.apply.answers import _names_own_status, _needs_sponsorship
    wa = {"requires_sponsorship_now_or_future": False, "work_permit_counts_when_named": True}
    assert _names_own_status(label, wa) is named and _needs_sponsorship(label, wa) is named
    assert _needs_sponsorship(label, {**wa, "requires_sponsorship_now_or_future": True})  # one that offers it: Yes either way


def test_a_question_whose_yes_means_a_permit_in_hand():
    """Etched, an employer: the plain rule "authorized to work: yes" left no choice for somebody whose CPT comes later."""
    import copy

    from jobagent import config
    from jobagent.apply.answers import _sensitive_conflict
    prof = copy.deepcopy(config.profile())
    prof["work_authorization"] |= {"authorized_to_work_in_us": True, "holds_work_permit": False}
    etched = ["YES: If you currently hold a valid work permit (such as OPT, CPT, or an existing H-1B transfer).",
              "NO: If you do not have any active, legal authorization to work in the country right now."]
    f = {"label": "Are you legally authorized to work in the United States?", "kind": "radio", "options": etched}
    assert _sensitive_conflict(f, etched[0], prof) and not _sensitive_conflict(f, etched[1], prof)
    for options in (["Yes", "No"], ["Yes, I am a citizen", "Yes, I hold a valid work permit", "No"], []):
        assert _sensitive_conflict({**f, "options": options}, "No", prof), options
    status = {"label": "What is your current Right to Work status?", "kind": "combobox", "options": ["US Citizen", "F-1 with OPT", "H-1B Visa Holder", "No Current Work Authorization"]}
    assert not _sensitive_conflict(status, "No Current Work Authorization", prof)
    assert _sensitive_conflict({**f, "options": ["I am authorized to work", "No, I am not authorized to work"]}, "No, I am not authorized to work", prof)
    prof["work_authorization"]["holds_work_permit"] = True
    assert not _sensitive_conflict(f, etched[0], prof) and _sensitive_conflict(f, etched[1], prof)


def test_no_permit_yet_is_no_answer_where_the_students_own_status_stands():
    """The other side of Etched and an employer: a list that has his F-1 or CPT, and a bare "No" beside a "Yes" that says who may pick it."""
    import copy

    from jobagent import config
    from jobagent.apply.answers import _sensitive_conflict
    prof = copy.deepcopy(config.profile())
    prof["work_authorization"] |= {"authorized_to_work_in_us": True, "holds_work_permit": False}
    status = {"label": "What is your current Right to Work status?", "kind": "combobox"}
    for mine in ("F-1 Student", "Student visa (CPT/OPT eligible)", "Authorized through my school (CPT/OPT)", "F1"):
        for none in ("No Current Work Authorization", "No work authorization"):
            assert _sensitive_conflict({**status, "options": ["US Citizen", mine, "H-1B Visa Holder", none]}, none, prof), (mine, none)
    f = {"label": "Are you legally authorized to work in the United States?", "kind": "radio"}
    for yes in ("Yes (US Citizen or Green Card Holder)", "Yes (citizen, green card, work visa, or student with CPT/OPT)",
                "Yes, I have a work permit or can work under CPT/OPT through my school"):
        assert _sensitive_conflict({**f, "options": [yes, "No"]}, "No", prof), yes


def test_paycors_names_count_only_inside_an_entry():
    """Bare, "Qualification Status" may be a certificate's, and "Currently Employed?" ask whether the applicant has a job at all."""
    from jobagent.apply.resume_fill import resolve
    data = {"education": [{"school": "Riverton University", "degree": "Master of Science", "level": "master", "field": "Statistics", "start": "2098-08", "end": "2099-12"}],
            "experience": [{"title": "Data Intern", "company": "Acme", "start": "2021-05", "end": "2021-08"}]}
    box = lambda label, kind="text", *options: {"id": label, "label": label, "kind": kind, "options": list(options)}  # noqa: E731
    page = [box("Job Title"), box("Company"), box("Currently Employed?", "radio", "Yes", "No"), box("School"), box("Qualification Type"), box("Qualification Status", "combobox", "Completed", "In Progress")]
    assert set(resolve(page, data)) == {"Job Title", "Company", "School"}
    named = [box("Work Experience 1 — Currently Employed?", "radio", "Yes", "No") | {"own_row": True}, box("Education 1 — School Name"), box("Education 1 — Qualification Status", "combobox", "Completed", "In Progress")]
    assert resolve(named, data) == {"Work Experience 1 — Currently Employed?": "No", "Education 1 — School Name": "Riverton University", "Education 1 — Qualification Status": "In Progress"}


def test_the_send_button_on_an_employers_own_greenhouse_page():
    """"Submit your application" wasn't known, and the "Next" of a row of pictures was pressed instead."""
    from types import SimpleNamespace
    from jobagent.apply.adapters import Greenhouse
    send = {"id": "b2", "text": "Submit your application"}
    assert Greenhouse().submit_button(SimpleNamespace(buttons=[{"id": "b1", "text": "Next"}, send, {"id": "b3", "text": "Submit feedback"}])) is send


def test_a_question_that_mentions_skills_does_not_ask_for_them():
    """A Yes / No about being enrolled in a "skills program" was given "Python, R, SQL", and five minutes went by."""
    from jobagent.apply.resume_fill import asks_for_skills, resolve
    asked = "Are you currently enrolled in an accredited community college, college, university, technical school, skills program, or apprenticeship program?"
    assert not asks_for_skills(asked) and not asks_for_skills("I am permitted under the rules of my technical school, skills program, or apprenticeship program to accept this?")
    assert not asks_for_skills("Do you have SQL skills?") and all(map(asks_for_skills, ("Type to Add Skills", "Skills*", "Please list your technical skills")))
    data = {"skills": {"Languages": ["Python", "SQL"]}, "education": [], "experience": []}
    box = lambda label, *options: {"id": "s", "label": label, "kind": "combobox", "options": list(options)}  # noqa: E731
    assert resolve([box(asked)], data) == {} and resolve([box("Were you referred by a skills program?", "Yes", "No")], data) == {}
    assert resolve([box("Skills")], data) == {"s": "Python, SQL"}
    # Fluor: how skilled a job was, not at what. The application stopped over a box that may stay empty
    assert resolve([box("Work Experience 1 — Skill Level", "Helper", "Journeyman", "Foreman")], data) == {} and not any(map(asks_for_skills, ("Skills Level *", "Skill Level (optional)", "Skill Level 2")))


def test_workday_says_thank_you_in_a_window_over_the_list_of_jobs():
    """Two applications were in and noted as 没确认."""
    from types import SimpleNamespace
    from jobagent.apply.adapters import Workday
    sent = lambda text, buttons=(), errors=(): Workday().is_success(SimpleNamespace(text=text, buttons=list(buttons), errors=list(errors)))  # noqa: E731
    thanks, foot = "24 JOBS FOUND Congratulations! Thank you for submitting your application. Welcome!", {"id": "b", "auto": "pageFooterNextButton"}
    assert sent(thanks)
    assert not sent(thanks, [{**foot, "text": "Submit"}]) and not sent(thanks, [{**foot, "text": "Save and Continue"}])
    assert not sent(thanks, errors=["Phone is required"])
    interest = "Congratulations! Thank you for your interest. Our team looks forward to reviewing your qualifications."  # An employer
    assert sent(interest) and not sent(interest, [{**foot, "text": "Submit"}]) and not sent("Thank you for your interest in Life Time.") and sent("Congratulations! SEARCH JOBS 406 JOBS FOUND")
    more = [{"id": "p", "auto": None, "text": "next"}]  # the list of jobs behind that window has a next page of its own: Ace Hardware
    assert sent("143 JOBS FOUND Congratulations! Thank you for your interest in Acme! We encourage you to create an account now.", more)
    assert not sent("143 JOBS FOUND Congratulations! Thank you for your interest in Acme!", [*more, {**foot, "text": "Next"}])
    assert sent("Congratulations! Congratulations, you have successfully applied for this job posting. 8 JOBS FOUND")  # An employer
    assert sent("Congratulations!\nYou have successfully applied for this\n position.\xa0Thank\n you.\nPassword Requirements:")  # An employer
    assert sent("Success\nYou have successfully applied for this position")
    assert sent("Congratulations!\nCongratulations! Your application has successfully been submitted.\nPassword Requirements:")  # An employer
    assert not sent("Once you have successfully applied for this position, you will receive an email.", [{**foot, "text": "Submit"}])
    assert not Workday().is_success(SimpleNamespace(text="Thank you for your interest. Submit your application"))


@pytest.mark.parametrize("posting, amount, per", [
    ("Our perks.\nHourly Pay Range\n$27\n—\n$34 USD\nOur Culture", "31", "hour"),
    ("------------\nHiring Range\n------------\n$16.00 - $18.00\n-----", "17", "hour"),
    ("*Salary* *:*\n$45,000.00 - $95,000.00\n*Pay Type:*\nSalaried", "70000", "year"),
    ("The annual salary for this role is USD $21.37 - $28.84 plus any applicable bonus", "26", "hour"),
    ("Hourly Masters Pay\n$70\n—\n$70 USD\nHourly PhD Pay\n$85\n—\n$85 USD", "70", "hour"),
    ("* Full-time salary range (GEOZONE 1): $25.18 - $35.19\n* Full-time salary range (GEOZONE 4): $18.31 - $25.59", "27", "hour"),
    ("Salary Range\n$6,000-$10,000 per month", None, None), ("Monthly Ranges:\nRegion A:\n$124,000\n—\n$171,120 USD", None, None),
    ("Weekly Pay Range\n$40 - $50 USD", None, None),
    ("*Hourly rate range*\nUndergraduate: $23.15-$29.18\nGraduate: $39.07 - $40.22", "40", "hour"),
    ("Pay Range\nBachelor’s: $25 - $30\nMaster’s: $35 - $40\nPhD: $45 - $50", "38", "hour"),
    ("BS Pay Range: $25 - $30\nMS Pay Range: $35 - $41\nPhD Pay Range: $45 - $50", "38", "hour"),
    ("Undergraduate: $16 - $29 per hour; Masters: $27 - $33 per hour; PhD: $40 per hour", "30", "hour"),
    ("We hire graduate students. Undergraduate $25/hour, Graduate $30/hour", "30", "hour"),
    ("$47/hr for Undergrad, $53/hr for Masters, and $70/hr for PhD students*. Comp", "53", "hour"),
    ("• Undergraduate Internships ($26.94/hour - $32.41/hour)\n• Masters Internships ($35.34/hour - $37.73/hour)\n• PhD Internships ($36.83/hour - $39.33/hour)", "37", "hour"),
    ("$15 to $30 per hour for associate and bachelor’s-level positions and from $29 to $49 per hour for master’s and PhD-level positions", "39", "hour"),
    ("The base salary range for this position is $25.00 - $35.00 for\nundergraduates and $30.00 - $40.00 for graduates", "35", "hour"),
    ("Pay: $22.75/hour undergrad; $25/hour grad", "25", "hour"), ("Undergrad: $25/hour/ Graduate: $40/hour\n*Position", "40", "hour"),
    ("$30/hour - Bachelor's\n$40/hour - Master's\n$50/hour - PhD", "40", "hour"),
    ("Pay Range\nBachelor's\n$25 - $30\nMaster's\n$38 - $42", "40", "hour"),
    ("Pay Range\nFreshman: $20 - $22\nJunior: $24 - $26\nGraduate: $39 - $41", "40", "hour")])
def test_a_pay_range_on_the_lines_below_its_heading(posting, amount, per):
    """107 postings write it that way, and "$45,000-$54,999" was picked for $16-$18 an hour."""
    assert answers.posted_pay(posting) == ({"amount": amount, "per": per} if amount else {})


def test_the_planner_is_told_the_pay_by_the_year_as_well():
    assert "asked by the year: $35,360;" in answers._pay_wanted({"posted_pay": {"amount": "17", "per": "hour"}, "defaults": {}})
    pay = answers._pay_wanted({"posted_pay": {"amount": "22.50", "per": "hour"}, "defaults": {}})  # An employer
    assert "drops the decimal point: $23" in pay and "numbers only: 22.50" in pay
    assert "asked by the hour: $34;" in answers._pay_wanted({"posted_pay": {"amount": "70000", "per": "year"}, "defaults": {}})


def test_a_school_with_a_similar_name_is_another_school():
    assert answers.school_named("Lincoln University in St. Louis", "Lincoln University-Saint Louis")
    for other in ("Nanjing Technology University", "The Chinese University of Hong Kong, Nanjing", "Shenyang University"):
        assert not answers.school_named("Nanjing University", other)


def test_the_whole_text_of_binding_terms_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(answers.config, "DATA_DIR", tmp_path)
    text = "First line. Any dispute shall be resolved by binding arbitration. " + "More words. " * 200 + "The very end."
    assert "条款里写着" in answers._asks({"id": "x", "label": "I agree to the terms.", "kind": "checkbox_single", "terms": text})
    assert next((tmp_path / "debug").glob("terms-*.txt")).read_text(encoding="utf-8").rstrip().endswith("The very end.")


def test_a_text_agreed_to_as_a_whole_covers_its_own_sentences_only(tmp_path, monkeypatch):
    whole = r"^\W*I[\W\d]+release[\W\d]+all[\W\d]+persons[\W\d]+supplying[\W\d]+information[\W\d]+about[\W\d]+me[\W\d]+I[\W\d]+waive[\W\d]+notice[\W\d]+of[\W\d]+it\W*$"
    (tmp_path / "answers.yaml").write_text(answers.yaml.safe_dump([{"match": "I agree", "terms": whole, "answer": "Yes (Acme)"},
                                                                   {"match": "I agree", "terms": "I waive my right to a jury trial in any court whatever", "answer": "Yes"}]))
    monkeypatch.setattr(answers.config, "CONFIG_DIR", tmp_path)
    assert answers.in_agreed_terms("I release all persons supplying information about me.")
    assert answers.in_agreed_terms("6) I release all persons (§ 1786, et seq.) supplying information about me.") is False
    assert answers.in_agreed_terms("6) I release all persons (§ 1786) supplying information about me.")
    assert not answers.in_agreed_terms("I release all persons supplying information about me from any claim.") and not answers.in_agreed_terms("I waive notice")
    assert not answers.in_agreed_terms("I waive my right to a jury trial in any court whatever")


def test_an_integrated_masters_is_another_degree():
    from jobagent.apply.resume_fill import degree_options
    school = {"level": "master", "field": "Business Analytics"}
    assert degree_options(["Integrated Master of Science (IMSc.)", "Master's Degree", "Dual Degree"], school) == ["Master's Degree"]
    assert degree_options(["Master's Degree (including integrated)", "Dual Master of Science in Business Analytics"], school) == ["Master's Degree (including integrated)"]


def test_a_school_is_searched_for_by_a_shorter_name_but_never_taken_by_it():
    from jobagent.apply import forms
    wash = "Lincoln University in St. Louis"
    assert forms._search_terms(wash) == [wash, "Lincoln University"]
    listed = ["George Lincoln University", "University of Lincoln", "Lincoln University-St Louis"]
    assert forms.best_option(wash, listed[:2], fuzzy=False) is None and [o for o in listed if forms.school_named(wash, o)] == listed[2:]


def test_a_question_that_counts_the_employers_letter_to_the_school_counts_cpt():
    wa = {"requires_sponsorship_now_or_future": False, "cpt_counts_when_named": True}
    orix = ("Do you now, or will you in the future, require immigration sponsorship for work authorization and/or immigration-related support from the Company to "
            "maintain your work authorization? (Answer yes to this question if any of the following apply: H1B petition, employer offer letter for TN status, Form "
            "I-485 Supplement J for job portability, I-983 training plan for STEM OPT, or any other employer's completion of forms or correspondence to USCIS or any "
            "other U.S. governmental agencies, or Designated School Official, on your behalf for employment authorization or immigration processing purposes.)")
    assert answers._needs_sponsorship(orix, wa)
    assert not answers._needs_sponsorship("Do you now, or will you in the future, require immigration sponsorship? Your Designated School Official can help.", wa)


def test_whether_the_referrer_knows_is_not_the_source_question():
    # Endeavour: "Is the referrer aware that they are being cited as a referral source?" (Yes / No) got "Social Media"
    from jobagent.apply import answers, forms
    asked = "Is the referrer aware that they are being cited as a referral source?"
    for heard in (answers._HEARD, forms._HEARD_LABEL):
        assert not heard.search(asked) and heard.search("Referral Source") and heard.search("How did you hear about us?")


HISPANIC = {"id": "h", "kind": "combobox", "label": "Are you Hispanic or Latino?", "options": ["Select One", "Yes", "No"], "required": True, "value": "", "nth": 0}


def test_a_voluntary_question_without_a_way_to_decline_is_answered_only_where_the_form_insists(monkeypatch, tmp_path):
    """No star, Yes or No; the "No" kept from an employer who insists went in, and the last check stopped the application."""
    from jobagent import config
    profile = config.profile()
    monkeypatch.setattr(answers, "_SHARED_PATH", tmp_path / "shared.json")
    monkeypatch.setattr(answers, "_shared", None)

    class LLM:
        json_chat = lambda self, system, user, **kw: {"answers": {"h": {"value": "No", "basis": "fact"}}}  # noqa: E731

    resume = config.ROOT / profile["resumes"]["SDE"]["pdf"]
    plan = lambda f: answers.plan([f], LLM(), profile, {"company": "A", "title": "x"}, resume, {})  # noqa: E731
    assert [it.value for it in plan(dict(HISPANIC)).items] == ["No"]
    free = plan({**HISPANIC, "required": False})
    assert not free.items and not free.kept and not free.unknown
    draft = plan({**HISPANIC, "required": False, "value": "No"})  # an earlier run of ours said it
    assert [it.value for it in draft.items] == ["Select One"] and not draft.kept


@pytest.mark.parametrize("label, value, unasked", [
    ("Gender", "Male", True), ("What is your sex?", "Man", True), ("Race/Ethnicity", "Asian (Not Hispanic or Latino)", True),
    ("Ethnicity", "Not Hispanic or Latino", True), ("Gender", "I do not wish to answer", False), ("Gender", "Not declared", False),
    ("Hispanic or Latino?", "I decline to identify", False), ("Do you agree that we treat you equally regardless of race and sex?", "Yes", False),
    ("Are you a veteran?", "No", False), ("Are you authorized to work in the U.S.?", "Yes", False)])
def test_what_the_applicant_declines_to_say(label, value, unasked):
    from jobagent import config
    profile = config.profile()
    quiet = {**profile, "eeo": {**profile["eeo"], "gender": "Decline to answer"}}
    f = {"id": "f", "kind": "radio", "label": label, "options": [], "required": False}
    assert answers._told_unasked(f, value, quiet) is unasked
    assert not answers._told_unasked({**f, "required": True}, value, quiet)
    if label == "Gender":
        assert not answers._told_unasked(f, value, profile)  # this applicant says it


@pytest.mark.parametrize("label, value, unasked", [
    ("Race/Ethnicity - Hispanic or Latino?", "No", True), ("Are you Hispanic or Latino?", "No, I am not Hispanic or Latino", True), ("Race", "East Asian", True), ("Gender", "I am a man", True),
    ("Have you been a member of the Society of Hispanic Professional Engineers (SHPE)?", "No", False), ("Did you attend a Hispanic-serving institution?", "No", False)])
def test_other_wordings_of_what_the_applicant_declines_to_say(label, value, unasked):
    from jobagent import config
    profile = config.profile()
    quiet = {**profile, "eeo": {**profile["eeo"], "gender": "Decline to answer"}}
    assert answers._told_unasked({"id": "f", "kind": "radio", "label": label, "options": [], "required": False}, value, quiet) is unasked


def test_a_voluntary_question_that_can_be_declined_keeps_its_answer_between_runs():
    """With or without a star the answer is the same: 483 kept questions would have been asked again."""
    key = lambda **k: answers._shared_part(f := {**HISPANIC, **k}, answers._cache_key(f))  # noqa: E731
    more = ["Select One", "Yes", "No", "I do not wish to answer"]
    assert key(options=more, required=False) == key(options=more) and key(required=False) != key()
    assert answers._cache_key({**HISPANIC, "options": more, "required": False}) != answers._cache_key({**HISPANIC, "options": more}), "within a job it is asked again"


def test_a_list_put_back_to_select_one_is_no_box_the_site_emptied(monkeypatch):
    """It was put back three times, 4 s, and noted as an error."""
    from types import SimpleNamespace

    from jobagent.apply import runner
    now, put = {**HISPANIC, "required": False}, []
    monkeypatch.setattr(runner.forms, "snapshot", lambda *a: SimpleNamespace(fields=[now]))
    monkeypatch.setattr(runner.forms, "fill_field", lambda page, f, value, resolve: put.append(value))
    page, adapter = SimpleNamespace(wait_for_timeout=lambda ms: None), SimpleNamespace(root=None, clear_way=lambda *a: None)
    qa = [{"label": now["label"], "kind": "combobox", "value": "Select One", "basis": "clear", "error": None, "nth": 0}]
    runner._refill_emptied(page, adapter, SimpleNamespace(profile={}), {"h": (answers.Item(dict(now), "Select One", "clear"), 0)}, qa)
    assert not put and qa[0]["error"] is None


@pytest.mark.parametrize("label, right, wrong", [
    # EMC Insurance: stopped as a question about citizenship
    ("Are you legally qualified to work in the United States? (If hired, you will be required to submit proof of U.S. citizenship or visa status.)", "Yes", "No"),
    ("Are you authorized to work in the U.S.? You must provide verification of your United States citizenship or work authorization status.", "Yes", "No"),
    ("Are you a U.S. citizen? (If hired, you will be required to submit proof of U.S. citizenship or visa status.)", "No", "Yes"),
])
def test_proof_of_citizenship_or_visa_status_is_no_question_about_citizenship(label, right, wrong):
    f = {"label": label, "kind": "radio", "options": ["Yes", "No"]}
    assert _sensitive_conflict(f, right) is None and _sensitive_conflict(f, wrong)
