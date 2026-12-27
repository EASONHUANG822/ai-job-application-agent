"""Choosing between several resumes (profile.yaml `resumes` with `titles`)."""
import copy
import json

import pytest

from jobagent import config, pipeline, resume, resume_match
from jobagent.apply import runner
from jobagent.db import DB
from jobagent.models import Posting

FILE = "materials/Resume_Alex_Rivera_SDE.docx"


@pytest.fixture
def profile(monkeypatch):
    p = copy.deepcopy(config.profile())
    p["resumes"] = {
        "QUANT": {"name": "Quant", "pdf": FILE, "titles": [r"\bquant", "trading"], "for": "quant research", "reviewed": False},
        "DS": {"name": "Data science", "pdf": FILE, "titles": ["data scien", r"\bml\b"], "for": "machine learning"},
        "BA": {"name": "Business", "pdf": FILE, "titles": ["analy(st|tics)"], "for": "analytics", "default": True},
    }
    monkeypatch.setattr(config, "profile", lambda: p)
    return p


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    def json_chat(self, system, user, max_tokens=0):
        self.asked.append((system, user))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _row(title, jid="j1", screen=None, resume_key=None):
    return {"id": jid, "title": title, "category": "Quant", "resume": resume_key,
            "screen_json": json.dumps(screen) if screen else None}


def test_title_decides_in_profile_order(profile):
    pick = lambda t: resume_match.choose(_row(t), profile)  # noqa: E731
    assert pick("Quantitative Research Intern") == "QUANT" and pick("Data Science Intern") == "DS"
    assert pick("Data Science & Analytics Intern") == "DS"         # DS is listed before BA
    assert pick("Quant Trading Analyst Intern") == "QUANT"
    assert pick("Summer Intern") == "BA"                             # nothing matches: the default


def test_own_choice_beats_title_and_jd_only_fills_the_gap(profile):
    asked = {"resume_pick": {"key": "DS", "why": "x"}}
    assert resume_match.choose(_row("Summer Intern", screen=asked), profile) == "DS"
    assert resume_match.choose(_row("Quant Intern", screen=asked), profile) == "QUANT"
    assert resume_match.choose(_row("Quant Intern"), profile, {"j1": "BA"}) == "BA"
    assert resume_match.choose(_row("Quant Intern"), profile, {"j1": "GONE"}) == "QUANT"   # a resume since removed
    assert not resume_match.needs_jd(_row("Quant Intern"), profile)
    assert resume_match.needs_jd(_row("Summer Intern"), profile)
    assert not resume_match.needs_jd(_row("Summer Intern", screen=asked), profile)
    assert not resume_match.needs_jd(_row("Summer Intern"), profile, {"j1": "BA"})


def test_llm_pick_must_be_one_of_ours(profile):
    good = FakeLLM({"resume": "DS", "why": "要做模型"})
    assert resume_match.by_jd("A", "Summer Intern", "Build models.", good, profile) == {"key": "DS", "why": "要做模型"}
    assert "machine learning" in good.asked[0][0] and "Build models." in good.asked[0][1]
    assert resume_match.by_jd("A", "x", "t", FakeLLM({"resume": "CFO"}), profile) is None
    assert resume_match.by_jd("A", "x", "t", FakeLLM(RuntimeError("down")), profile) is None


def test_two_resume_profiles_keep_the_old_rule():
    p = config.profile()
    assert not resume_match.enabled(p) and resume.default_kind(p) == "SDE" and resume.kinds(p) == ["AIE", "SDE"]
    assert resume_match.choose(_row("Data Analyst Intern"), p) == "AIE"
    assert resume_match.choose({**_row("Software Engineer Intern"), "category": "Software"}, p) == "SDE"


def test_refilter_and_mark_keep_the_queue_matched(profile, tmp_path):
    db = DB(tmp_path / "t.db")
    for n, title in enumerate(["Quantitative Research Intern", "Data Science Intern", "Summer Intern"]):
        db.upsert(Posting("Simplify", f"Co{n}", title, f"https://job-boards.greenhouse.io/co{n}/jobs/{n}"))
    db.commit()
    ids = {r["title"]: r["id"] for r in db.rows()}
    for jid in ids.values():
        db.update(jid, stage="eligible", resume="AIE")               # screened under the old two-resume rule
    pipeline.refilter(db)
    assert {r["title"]: r["resume"] for r in db.rows()} == {
        "Quantitative Research Intern": "QUANT", "Data Science Intern": "DS", "Summer Intern": "BA"}
    pipeline.mark(db, ids["Data Science Intern"], "apply", None, "BA")
    pipeline.refilter(db)
    assert db.get(ids["Data Science Intern"])["resume"] == "BA"     # survives the next run
    with pytest.raises(SystemExit):
        pipeline.mark(db, ids["Summer Intern"], "apply", None, "NOPE")
    db.close()


def test_matching_queued_jobs_reads_the_description(profile, tmp_path, monkeypatch):
    from jobagent import http
    db = DB(tmp_path / "t.db")
    for n in range(3):
        db.upsert(Posting("Simplify", f"Co{n}", "Summer Intern", f"https://job-boards.greenhouse.io/co{n}/jobs/{n}"))
    db.commit()
    for r in db.rows():
        db.update(r["id"], stage="eligible")

    def detail(url, ats, company):
        if company == "Co1":
            raise http.RateLimited("wait")
        return type("D", (), {"text": "Train models."})()
    monkeypatch.setattr(pipeline, "fetch_detail", detail)
    llm = FakeLLM({"resume": "DS", "why": "x"})
    n = pipeline.match_resumes(db, llm)
    assert n == len(llm.asked) <= 2 and sum(r["resume"] == "DS" for r in db.rows()) == n    # stops at the limit
    db.close()


def test_unreviewed_resume_is_never_submitted(profile):
    row = {**_row("Quant Intern", resume_key="QUANT"), "ats": "greenhouse"}
    ctx = type("Ctx", (), {"mode": "submit", "profile": profile})()
    out = runner.apply_job(None, row, ctx)                             # no browser: it stops before opening a page
    assert out.status == "blocked" and "reviewed" in out.reason
    assert runner.unreviewed_resume(profile, {**row, "resume": "DS"}) is None
    assert runner.resolve_file(profile, row, "resume", "").name == "Resume_Alex_Rivera_SDE.docx"


def test_the_reason_for_a_resume_is_told(profile):
    asked = {"resume_pick": {"key": "DS", "why": "要做模型"}}
    assert resume_match.explain(_row("Data Science Intern"), profile) == ("DS", "岗位名称里有“Data Science”")
    assert resume_match.explain(_row("Summer Intern", screen=asked), profile) == ("DS", "要做模型")
    assert resume_match.explain(_row("Summer Intern"), profile, {"j1": "QUANT"}) == ("QUANT", "你指定的")
    assert resume_match.explain(_row("Summer Intern"), profile)[0] == "BA"


def test_a_description_read_elsewhere_screens_an_unread_job(profile, tmp_path, monkeypatch):
    from jobagent.screen import JD_UNREAD
    csv = tmp_path / "applications.csv"
    monkeypatch.setattr(config, "APPLICATIONS_CSV", csv)
    db = DB(tmp_path / "t.db")
    for n in range(2):
        db.upsert(Posting("Simplify", f"Co{n}", "Summer Intern", f"https://job-boards.greenhouse.io/co{n}/jobs/{n}"))
    db.commit()
    unread, settled = (r["id"] for r in db.rows())
    db.update(unread, stage="eligible", reason=JD_UNREAD, screen_json=json.dumps({"jd_missing": True}))
    db.update(settled, stage="eligible", reason="ok")
    llm = FakeLLM({"decision": "skip", "reason": "只收本科生", "fit": 40, "resume": "DS", "why": "x"})
    pipeline.screen_pending(db, llm=llm, texts={unread: "Undergraduates only.", settled: "other"})
    r = db.get(unread)
    assert (r["stage"], r["reason"], r["resume"], r["fit"]) == ("skip", "只收本科生", "DS", 40)
    assert db.get(settled)["reason"] == "ok" and "Undergraduates only." in llm.asked[0][1]
    assert not csv.exists() or "只收本科生" not in csv.read_text(encoding="utf-8")   # the applicant may still apply
    db.close()


def test_description_first_when_asked_for(profile, tmp_path, monkeypatch):
    profile["resume_by"] = "jd"
    asked = {"resume_pick": {"key": "DS", "why": "要做模型"}}
    assert resume_match.explain(_row("Quant Analyst", screen=asked), profile) == ("DS", "要做模型")
    assert resume_match.explain(_row("Quant Analyst", screen=asked), profile, {"j1": "BA"})[0] == "BA"
    assert resume_match.choose(_row("Quant Analyst"), profile) == "QUANT"                # no description: the title
    assert resume_match.needs_jd(_row("Quant Analyst"), profile) and not resume_match.needs_jd(_row("Quant", screen=asked), profile)

    monkeypatch.setattr(pipeline, "fetch_detail", lambda *a: pytest.fail("the text is already here"))
    db = DB(tmp_path / "t.db")
    for n in range(3):
        db.upsert(Posting("Simplify", f"Co{n}", "Quant Intern", f"https://job-boards.greenhouse.io/co{n}/jobs/{n}"))
    db.commit()
    ids = [r["id"] for r in db.rows()]
    db.update(ids[0], stage="skip", resume="QUANT")
    llm = FakeLLM({"resume": "DS", "why": "x"})
    assert pipeline.match_resumes(db, llm, texts={ids[0]: "Train models.", ids[1]: "Models.", "gone": "?"}) == 2
    assert [db.get(i)["resume"] == "DS" for i in ids] == [True, True, False]
    assert pipeline.match_resumes(db, llm, texts={ids[0]: "Train models."}) == 0 and len(llm.asked) == 2   # asked once
    db.close()
