import json

from test_board import b, job  # noqa: F401
import ask_ahead as a
import pytest
from jobagent import config
from jobagent.apply import answers
from test_ask_ahead import field


@pytest.fixture
def one_rule(tmp_path, monkeypatch):
    (tmp_path / "answers.yaml").write_text('- match: "shift work"\n  company: Acme Fabrics\n  answer: "No, not there"\n')
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    answers.extra_answers.cache_clear()
    yield
    answers.extra_answers.cache_clear()


def test_an_answer_given_by_one_employers_rule_is_not_reused(one_rule):
    q, before = field("Can you do shift work?"), {"can you do shift work": ["No"]}  # sent to Acme Fabrics under its own rule
    assert before.keys() == {answers.norm(q["label"])}
    for company in ("Acme Fabrics", "Colonial Example"):
        assert a.without_asking(q, {"company": company}, before) is None
    other = field("Do you have a car?")
    assert a.without_asking(other, {"company": "Colonial Example"}, {answers.norm(other["label"]): ["Yes"]})["value"] == "Yes"
