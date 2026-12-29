"""An entry of answers.yaml with `company` is about that employer: another one's form never hears of it as if it were general.
The box of the same name stayed open at HTS and Colonial. Fictional applicant and employers."""
import json
import shutil
from pathlib import Path

import pytest

from jobagent import config
from jobagent.apply import answers, audit, reuse

BOX = "I agree to the Candidate Acknowledgement"
ENTRIES = """- match: "^I agree to the Candidate Acknowledgement$"
  company: Acme Fabrics
  answer: "Yes (the applicant agreed)"
- match: "^I agree to the Candidate Acknowledgement$"
  terms: "Bolt Works.*no more than six months"
  answer: "Yes (Bolt Works only; the applicant agreed)"
- match: "have a car"
  answer: "Yes"
- match: "^languages?$"
  company: Acme Fabrics
  answer: "French"
- match: "^languages?$"
  answer: "English"
- match: "shift work"
  company: Acme Fabrics
  answer: "No"
"""


@pytest.fixture
def rules(tmp_path, monkeypatch):
    shutil.copytree(config.CONFIG_DIR, tmp_path, dirs_exist_ok=True)
    (tmp_path / "answers.yaml").write_text(ENTRIES)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    answers.extra_answers.cache_clear()
    yield
    answers.extra_answers.cache_clear()


def field(label, kind="combobox", **more):
    return {"id": label[:9], "label": label, "kind": kind, "required": True, "options": ["Yes", "No"] if kind == "combobox" else [], "value": "", **more}


class LLM:
    def __init__(self, said=None):
        self.said, self.system, self.asked = said or {}, "", []

    def json_chat(self, system, user, max_tokens):
        self.system, self.asked = system, json.loads(user.split("Form fields:\n", 1)[1]) if "Form fields:\n" in user else []
        return {"answers": {f["id"]: {"value": self.said.get(f["label"], True), "basis": "consent"} for f in self.asked}, "ok": True, "problems": []}


def plan(monkeypatch, fields, company, llm):
    monkeypatch.setattr(answers, "_shareable", lambda f: False)
    monkeypatch.setattr(answers, "resume_text", lambda path: "Python, SQL")
    row = {"id": "j", "company": company, "title": "Intern", "url": "https://jobs.example/1", "ats": "dayforce", "resume": "SDE", "screen_json": "{}"}
    return answers.plan(fields, llm, config.profile(), row, Path("resume.pdf"))


def test_the_list_says_whose_an_entry_is(rules):
    said = answers.rules_text().splitlines()
    assert said[0].startswith("- only at Acme Fabrics: question matching /^I agree to the Candidate")
    assert "- question matching /have a car/ → Yes" in said and not any("Bolt" in x for x in said)
    checks = answers.rules_text(agreed=True)
    assert "only over the text the applicant agreed to → Yes (Bolt Works only" in checks and "six months" not in checks


def test_no_entries_at_all(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    answers.extra_answers.cache_clear()
    assert answers.rules_text() == answers.rules_text(agreed=True) == "(none)"
    answers.extra_answers.cache_clear()


def test_the_planner_and_the_check_hear_whose_it_is(rules, monkeypatch):
    llm = LLM()
    plan(monkeypatch, [field(BOX, "checkbox_single")], "Colonial Example", llm)
    assert "- only at Acme Fabrics: question matching /^I agree" in llm.system and "known_answers" not in llm.asked[0]
    plan(monkeypatch, [field(BOX, "checkbox_single")], "Acme Fabrics", llm)
    assert llm.asked[0]["known_answers"] == ["Yes (the applicant agreed)"]
    judge = LLM()
    audit.judge(judge, config.profile(), None, [], "Review", [{"label": BOX, "kind": "checkbox_single", "value": "checked"}])
    assert "only at Acme Fabrics" in judge.system and "Bolt Works only" in judge.system


def test_a_language_list_takes_its_own_employers_rule(rules, monkeypatch):
    for company, pick in (("Acme Fabrics", "French"), ("Colonial Example", "English")):
        out = plan(monkeypatch, [field("Language", options=["French", "English", "Spanish"])], company, LLM({"Language": "Spanish"}))
        assert [it.value for it in out.items] == [pick]


def test_a_draft_is_judged_by_its_own_employers_rule(rules):
    shift = field("Can you do shift work?", value="Yes")
    assert answers._draft_agrees(shift, config.profile(), "Acme Fabrics") is False
    assert answers._draft_agrees(shift, config.profile(), "Colonial Example") is None
    assert answers._plain_rule(shift["label"], "Acme Fabrics") == "no" and answers._plain_rule(shift["label"], "Colonial Example") == ""


def test_another_employers_new_entry_reopens_nothing(rules, tmp_path):
    f, p = field(BOX, "checkbox_single"), config.profile()
    before = {c: reuse._rules(f, p, c) for c in ("Acme Fabrics", "Colonial Example")}
    (tmp_path / "answers.yaml").write_text(ENTRIES.replace("Yes (the applicant agreed)", "No"))
    answers.extra_answers.cache_clear()
    assert reuse._rules(f, p, "Colonial Example") == before["Colonial Example"]
    assert reuse._rules(f, p, "Acme Fabrics") != before["Acme Fabrics"]


STATUS = ["I am a U.S. citizen", "I am authorized to work under CPT"]


def test_an_entry_changed_in_the_middle_of_a_run_is_still_its_employers(rules, tmp_path):
    assert "only at Acme Fabrics" in answers.rules_text() and answers.rules_for(BOX, "Colonial Example") == []
    (tmp_path / "answers.yaml").write_text(ENTRIES.replace("Yes (the applicant agreed)", "Yes (agreed again)"))
    assert not [x for x in answers.rules_text().splitlines() if "Candidate Acknowledgement" in x and "only at" not in x]
    assert answers.rules_for(BOX, "Colonial Example") == [] and answers.rules_for(BOX, "Acme Fabrics") == ["Yes (agreed again)"]


def test_one_employers_status_says_nothing_of_another(rules, tmp_path):
    (tmp_path / "answers.yaml").write_text('- match: "require sponsorship"\n  company: Acme Fabrics\n  answer: "I am authorized to work under CPT"\n')
    answers.extra_answers.cache_clear()
    f = field("Do you require sponsorship?", options=STATUS)
    assert not answers._own_status_only(f, STATUS[1], "Acme Fabrics") and answers._own_status_only(f, STATUS[1], "Colonial Example")


def test_the_checks_are_told_what_an_agreement_covers(rules):
    lines = answers.rules_text(agreed=True).splitlines()
    head = next(n for n, x in enumerate(lines) if "covers no other text" in x)
    assert "Bolt Works only" in lines[head + 1] and "covers no other" not in answers.rules_text()
