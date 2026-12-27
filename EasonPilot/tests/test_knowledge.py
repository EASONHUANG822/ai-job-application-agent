"""The applicant's own notes (knowledge_base) and the longer role descriptions in config/resumes/details.yaml."""
import copy

import pytest

from jobagent import config, onboard, resume
from jobagent.apply import answers

NOTES = """# About
Short summary.

# Grades
Overall average 3.00.

## Fall term
Algebra: C

```
# About this code block, not a heading
```

# Internships
## Acme Cloud
Wrote {braces} and 7 dashboards. The mobile app was never launched.
### Scores by week
Private numbers.
## Globex
Reviewed 12 vendors.
"""


@pytest.fixture
def notes():
    path = config.ROOT / "materials/Notes.md"
    path.write_text(NOTES, encoding="utf-8")
    profile = copy.deepcopy(config.profile())
    profile["knowledge_base"] = {"file": "materials/Notes.md", "skip": ["Grades", "Scores"]}
    yield profile
    path.unlink(missing_ok=True)


@pytest.fixture
def details():
    path = resume.DIR / resume.DETAILS

    def write(text: str) -> dict:
        path.write_text(text, encoding="utf-8")
        resume._cache.clear()
        return resume.structured("SDE")
    yield write
    path.unlink(missing_ok=True)
    resume._cache.clear()


def test_skipped_sections_never_leave_the_file(notes):
    text = resume.knowledge(notes)
    assert "7 dashboards" in text and "12 vendors" in text and "Short summary" in text
    for private in ("3.00", "Algebra", "Fall term", "code block", "Private numbers"):
        assert private not in text


def test_no_knowledge_base_changes_nothing():
    assert resume.knowledge(config.profile()) == "" and answers._knowledge_block(config.profile()) == ""


def test_missing_file_falls_back_to_the_resume(notes):
    (config.ROOT / "materials/Notes.md").unlink()
    assert resume.knowledge(notes) == ""
    assert any(r[0] == "❌" and "Notes.md" in r[1] for r in onboard._profile_checks(notes))


def test_llm_gets_the_notes_but_not_the_grades(notes):
    seen = []

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            seen.append(system)
            return {"answers": {"q": {"value": "I built dashboards.", "basis": "notes"}}}

    q = {"id": "q", "kind": "textarea", "label": "Describe a project you are proud of (notes test)", "required": True,
         "value": "", "nth": 0}
    pdf = config.ROOT / notes["resumes"]["SDE"]["pdf"]
    got = answers.plan([q], FakeLLM(), notes, {"company": "A", "title": "x"}, pdf, {})
    assert got.items[0].value == "I built dashboards."
    assert "{braces} and 7 dashboards" in seen[0] and "Algebra" not in seen[0]


def test_details_replace_bullets_and_keep_the_resume_facts(details):
    before = {j["company"]: j for j in resume.structured("SDE")["experience"]}
    data = details("experience:\n- {company: Acme Cloud, title: CEO, start: 2001-01, bullets: [Long one., Long two.]}\n"
                   "skills: {Tools: [Tableau]}\n")
    jobs = {j["company"]: j for j in data["experience"]}
    assert jobs["Acme Cloud"]["bullets"] == ["Long one.", "Long two."]
    assert jobs["Acme Cloud"]["title"] == before["Acme Cloud"]["title"]    # titles and dates stay the resume's
    assert jobs["Acme Cloud"]["start"] == before["Acme Cloud"]["start"]
    assert jobs["Initech"] == before["Initech"] and data["skills"] == {"Tools": ["Tableau"]}


def test_a_job_missing_from_the_resume_needs_title_and_dates(details):
    assert len(details("experience:\n- {company: Hooli, bullets: [x]}\n")["experience"]) == 3
    data = details("experience:\n- {company: Hooli, title: Intern, start: 2025-10, end: 2025-12, bullets: [x]}\n")
    assert [j["company"] for j in data["experience"]][2:] == ["Hooli", "Initech"]      # placed by date


def test_llm_is_told_about_an_added_job(details):
    pdf = str(config.ROOT / config.profile()["resumes"]["SDE"]["pdf"])
    assert answers._resume_for_llm(pdf, "SDE") == answers.resume_text(pdf)
    details("experience:\n- {company: Hooli, title: Intern, start: 2025-10, end: 2025-12, bullets: [Did x.]}\n")
    text = answers._resume_for_llm(pdf, "SDE")
    assert "Hooli | Intern |  | 2025-10 to 2025-12" in text and "Hooli:\n• Did x." in text and text.startswith(answers.resume_text(pdf))


def test_empty_entry_gets_the_whole_description_not_the_llm_summary(monkeypatch):
    job = next(j for j in resume.structured("SDE")["experience"] if j["company"] == "Initech")
    f = lambda i, what, value="", kind="text": {"id": i, "kind": kind, "label": f"Work Experience {what}",  # noqa: E731
                                                "required": True, "value": value, "nth": 0}
    fields = [f("c1", "1 — Company", "Acme Cloud"), f("c3", "3 — Company"), f("t3", "3 — Job Title"),
              f("d3", "3 — Role Description", kind="textarea")]

    class FakeLLM:
        def json_chat(self, system, user, max_tokens):
            return {"answers": {"c1": {"value": "Acme Cloud"}, "c3": {"value": "Initech"}, "t3": {"value": "SWE"},
                                "d3": {"value": "A short summary."}}}

    profile = config.profile()
    monkeypatch.setattr(answers, "_shared_get", lambda key: None)
    monkeypatch.setattr(answers, "_shared_put", lambda key, answer: None)
    got = answers.plan(fields, FakeLLM(), profile, {"company": "A", "title": "x", "resume": "SDE"},
                       config.ROOT / profile["resumes"]["SDE"]["pdf"], {})
    values = {it.field["id"]: it.value for it in got.items}
    assert values["d3"] == resume.description(job) and values["t3"] == job["title"] and values["c3"] == "Initech"


def test_long_description_is_cut_between_bullets():
    job = {"bullets": ["First point here.", "Second point here.", "Third."]}
    assert resume.description(job) == "• First point here.\n• Second point here.\n• Third."
    assert resume.description(job, 45) == "• First point here.\n• Second point here."
    assert resume.description(job, 14) == "• First point"
    assert resume.description({}, 10) == ""


def test_check_notices_that_the_notes_changed(notes, details):
    path = config.ROOT / "materials/Notes.md"
    details(f"knowledge_sha1: {resume._sha1(path)}\n")
    assert not resume.details_outdated(notes)
    path.write_text(NOTES + "\nNew job.", encoding="utf-8")
    assert resume.details_outdated(notes)
