"""Replay a résumé decision with fictional data and the real EasonPilot rules.

Run from the checkout root: uv run --project EasonPilot --locked examples/review.py
No model, browser, application database or applicant files are needed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "EasonPilot" / "src"), str(ROOT / "找岗位")]

import final_check  # noqa: E402
import gate  # noqa: E402
import manager  # noqa: E402
import tag  # noqa: E402
from jobagent import resume_match  # noqa: E402
from jobagent.apply import runner  # noqa: E402

JOB = {
    "id": "demo-01", "company": "Example Co.", "title": "Data Analyst Intern",
    "jd": "Build SQL pipelines, schedule daily loads and investigate missing records.",
    "resume_key": "", "resume_why": "",
}
PROFILES = {
    "BA": {"for": "Business analytics and consulting", "titles": ["analyst"], "default": True},
    "DS": {"for": "Data science and modeling", "titles": ["data scien"]},
    "DE": {"for": "Data engineering and pipelines", "titles": ["data engineer"]},
    "QF": {"for": "Quantitative finance", "titles": ["quant"]},
    "IR": {"for": "Investment banking and research", "titles": ["investment"]},
}


class FixtureModel:
    """Supply a fixed reply at the same boundary as a real model call."""

    def __init__(self, key="DE"):
        self.key = key

    def json_chat(self, system, user, max_tokens=0):
        return {"resume": self.key, "why": "The work centers on scheduled loads and data quality."}


def profile():
    return {"resume_by": "jd", "resumes": {
        key: {**spec, "pdf": f"{key}.pdf", "reviewed": True}
        for key, spec in PROFILES.items()
    }}


def file_issues(expected, uploaded):
    files = [{"what": "resume", "file": uploaded}] if uploaded else []
    return final_check.check_files(files, expected)


def ambiguous_requirement():
    # Separate variant of the listing. The model declares a mismatch without
    # providing evidence that the applicant's major is excluded.
    quote = "Students in computer science or a related field."
    reply = {"complete": True, "problems": [{
        "kind": "major", "verdict": "fail", "quote": quote,
        "why": "Does business analytics count as a related field?",
    }]}
    return gate.judge(JOB["jd"] + " " + quote, JOB["title"], reply, "master")


def main():
    p = profile()
    key, reason = tag.from_web(JOB, p, FixtureModel())
    expected = p["resumes"][key]["pdf"]
    print("EasonPilot | Fictional job and fixed model replies")
    print(f"Role            {JOB['title']}")
    print(f"Duties          {JOB['jd']}")
    print(f"Title rule      {resume_match.by_title(JOB['title'], p)}")
    print(f"JD-first pick   {key} out of {len(p['resumes'])} profiles. {reason}")

    # Same choice, two independent attachment snapshots.
    for uploaded in ("DS.pdf", "DE.pdf"):
        issues = file_issues(expected, uploaded)
        state = "BLOCK" if issues else "FILENAME MATCH"
        print(f"Attachment      Expected {expected}, found {uploaded} -> {state}")

    # Separate examples of who decides. Neither writes a real queue entry.
    held = profile()
    held["resumes"][key]["reviewed"] = False
    wait = runner.unreviewed_resume(held, {"resume": key})
    print(f"Unreviewed PDF  {'HOLD FOR OWNER' if wait else 'NO HOLD'}")

    verdict = ambiguous_requirement()
    row = {**JOB, "hard": json.dumps(verdict), "advice": tag.CHECK}
    print(f"Major check     {verdict['problems'][0]['why']}")
    print(f"Queue decision  {'ELIGIBLE' if manager.worth(row, {}) else 'NEEDS REVIEW'}")
    print("Replay complete. No application created or submitted.")


if __name__ == "__main__":
    main()
