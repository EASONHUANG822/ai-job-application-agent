"""Running out of money isn't a rate limit: it stops at once, and the other programs can see it. No network."""
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from jobagent import claude_code, config, llm
from openai import RateLimitError


def _limit(code, text):
    return RateLimitError(text, response=SimpleNamespace(request=None, status_code=429, headers={}), body={"code": code})


def test_an_empty_account_stops_at_once_and_clears_itself_when_topped_up(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "llm_credentials", lambda: (["k"], "https://x.example/v1", "m"))
    monkeypatch.setattr(config, "settings", lambda: {})
    model, answers = llm.LLM(rps=1000), [_limit("credit_balance_exhausted", "You have no credits remaining.")]

    def create(**_):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    model.slots[0].client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    with pytest.raises(llm.Throttled, match="充值"):
        model.json_chat("s", "u")
    assert llm.no_credit() and not answers  # asked once, not for minutes
    model.slots[0].cool_until = 0
    answers.append(SimpleNamespace(model="m", choices=[SimpleNamespace(message=SimpleNamespace(content="{}"), finish_reason="stop")]))
    assert model.json_chat("s", "u") == {} and llm.no_credit() == ""


FAKE = """#!{python}
import json, os, sys, time
from pathlib import Path
here = Path({here!r})
n = len(list(here.glob("asked-*")))
system = Path(sys.argv[sys.argv.index("--system-prompt-file") + 1])
said = system.read_text(encoding="utf-8")
r = json.loads((here / "results.json").read_text())[n]
if r.get("deaf"):  # ends without reading the question
    sys.exit("the login expired: /login")
asked = sys.stdin.read()
(here / f"asked-{{n}}").write_text(json.dumps([sys.argv, json.loads(asked)["message"]["content"], dict(os.environ), said, str(system)]))
print('{{"type":"system"}}\\nnoise', flush=True)
time.sleep(r.pop("think", 0))
print(json.dumps({{"type": "result", **r}}), flush=True)
time.sleep(r.get("linger", 0))
(here / f"left-{{n}}").touch()
"""


def _claude(monkeypatch, tmp_path, *results):
    """A `claude` that answers these, one per call; the returned function says what it was asked."""
    program = tmp_path / "claude"
    program.write_text(FAKE.format(python=sys.executable, here=str(tmp_path)), encoding="utf-8")
    program.chmod(0o755)
    (tmp_path / "results.json").write_text(json.dumps(results), encoding="utf-8")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "settings", lambda: {"llm": {"provider": "claude_code", "model": "claude-opus-5-6"}})
    monkeypatch.setattr(config, "llm_credentials", lambda: pytest.fail("no key is needed"))
    monkeypatch.setattr(claude_code, "program", lambda: str(program))
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setenv("LLM_API_KEY", "secret"), monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    return lambda: [json.loads(p.read_text()) for p in sorted(tmp_path.glob("asked-*"))]


def test_claude_code_answers_without_a_key(monkeypatch, tmp_path):
    asked = _claude(monkeypatch, tmp_path, {"is_error": True, "result": "API Error: 529 overloaded"}, {"result": '```json\n{"a": 1}\n```'})
    shot = "data:image/png;base64," + "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    model = llm.LLM(rps=0.3, model="gpt-6.3-astra")  # an old name in a setting doesn't break it
    assert model.json_chat("rules about Alex", [{"type": "text", "text": "q"}, {"type": "image_url", "image_url": {"url": shot}}]) == {"a": 1}
    cmd, content, env, system, _ = asked()[1]
    assert cmd[cmd.index("--model") + 1] == "claude-opus-5-6" and cmd[cmd.index("--tools") + 1] == "" and "Alex" not in " ".join(cmd) and system.startswith("rules about Alex")
    assert [c["type"] for c in content] == ["text", "image"] and not [k for k in env if "KEY" in k]


def test_claude_at_its_limit_stops_everybody(monkeypatch, tmp_path):
    asked = _claude(monkeypatch, tmp_path, {"is_error": True, "result": "You've hit your session limit · resets 11pm"}, {"result": "{}"})
    with pytest.raises(llm.Throttled, match="resets 11pm"):
        llm.LLM().json_chat("s", "u")
    assert len(asked()) == 1 and "resets 11pm" in llm.no_credit()
    assert llm.LLM().json_chat("s", "u") == {} and llm.no_credit() == ""


def test_the_answer_is_there_before_the_process_ends(monkeypatch, tmp_path):
    """Every question waited half a second more for Claude Code to exit."""
    asked = _claude(monkeypatch, tmp_path, {"result": "{}", "linger": 3})
    t = time.monotonic()
    assert claude_code.ask("s", "u", "claude-opus-5-6") == "{}" and time.monotonic() - t < 2.5
    assert not (tmp_path / "left-0").exists() and not Path(asked()[0][4]).exists()  # the prompt with the personal data is gone already


def test_each_question_costs_one_request_and_only_its_own_text(monkeypatch, tmp_path):
    asked = _claude(monkeypatch, tmp_path, {"result": "{}"}, {"result": "{}"})
    for job in ("Acme", "Globex"):
        claude_code.ask("s", f"job at {job}", "claude-opus-5-6")
    (_, first, env, _, a), (_, second, _, _, b) = asked()
    assert "Acme" in str(first) and "Acme" not in str(second) and a != b  # a process of its own for each
    assert env["CLAUDE_CODE_DISABLE_TERMINAL_TITLE"] == "1"  # else the question goes out twice, the second time for a title


def test_each_question_leaves_what_it_cost_and_none_of_its_text(monkeypatch, tmp_path):
    """The plan's limit stopped the submissions for three hours, and nothing said which questions had used it up."""
    used = {"input_tokens": 3, "cache_creation_input_tokens": 900, "cache_read_input_tokens": 8000, "output_tokens": 70}
    _claude(monkeypatch, tmp_path, {"result": '{"phone": "555-0100"}', "usage": used, "total_cost_usd": 0.0123456}, {"is_error": True, "result": "overloaded"}, {"result": "{}"})
    rules = "You fill in job application forms for one applicant. Facts: Alex Example, 555-0100"
    claude_code.ask(rules, "job at Acme", "claude-opus-5-6", "low")
    with pytest.raises(claude_code.Failed):
        claude_code.ask(rules, "job at Acme", "claude-opus-5-6")
    text = (tmp_path / "llm_usage.jsonl").read_text()
    first, second = map(json.loads, text.splitlines())
    assert first["for"] == "You fill in job application forms for one applicant." and first["effort"] == "low" and first["ok"] and not second["ok"]
    assert [first[k] for k in ("new", "written", "cached", "out", "usd")] == [3, 900, 8000, 70, 0.01235] and second["out"] == 0
    assert not [w for w in ("Alex", "555", "Acme", "phone") if w in text]
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "not there")  # no line, and the answer all the same
    assert claude_code.ask(rules, "u", "claude-opus-5-6") == "{}"


def test_a_question_bigger_than_the_pipe(monkeypatch, tmp_path):
    asked = _claude(monkeypatch, tmp_path, {"result": "{}"})
    assert claude_code.ask("s", "x" * 3_000_000, "claude-opus-5-6") == "{}" and len(asked()[0][1][0]["text"]) == 3_000_000


def test_no_answer_in_time_ends_the_process(monkeypatch, tmp_path):
    _claude(monkeypatch, tmp_path, {"result": "{}", "think": 30})
    t = time.monotonic()
    with pytest.raises(claude_code.Failed, match="没有回答"):
        claude_code.ask("s", "u", "claude-opus-5-6", timeout=1)
    assert time.monotonic() - t < 5


def test_a_login_that_ended_says_so(monkeypatch, tmp_path):
    _claude(monkeypatch, tmp_path, {"deaf": True})
    with pytest.raises(claude_code.Full, match="/login"):
        claude_code.ask("s", "x" * 3_000_000, "claude-opus-5-6")


def test_quick_thinks_less_and_counts_together(monkeypatch, tmp_path):
    asked = _claude(monkeypatch, tmp_path, *[{"result": "{}"}] * 3)
    model = llm.LLM()
    model.quick.json_chat("s", "u"), model.json_chat("s", "u"), llm.LLM(effort="high").json_chat("s", "u")
    assert [a[0][a[0].index("--effort") + 1] for a in asked()] == ["low", "medium", "high"]
    assert model.usage["claude-opus-5-6"] == 2 and model.quick.model == model.model
