import json
import os
import time

import pytest
import team


def line(kind, **what):
    return json.dumps({"type": kind, "timestamp": "2026-12-24T17:55:23.957Z", "message": {"content": [what]}}, ensure_ascii=False, separators=(",", ":")) + "\n"


def used(name, **given):
    return line("assistant", type="tool_use", id="x", name=name, input=given)


@pytest.fixture
def room(tmp_path, monkeypatch):
    folder = tmp_path / "s" / "subagents"
    folder.mkdir(parents=True)
    monkeypatch.setattr(team.flow, "SESSIONS", tmp_path), monkeypatch.setattr(team, "_counted", {})

    def add(i, name, body, ago=0, **meta):
        (folder / f"agent-{i}.meta.json").write_text(json.dumps({"description": name, **meta}), encoding="utf-8")
        p = folder / f"agent-{i}.jsonl"
        p.write_text(body, encoding="utf-8")
        os.utime(p, (time.time() - ago,) * 2)
        return p
    return add


def test_says_who_is_really_working(room):
    """11:55 对话一停，后台的全停了，页面还写着“在跑一条长命令”。"""
    room("a", "情报组：找岗位", used("Bash", command="x", description="看 40 家公司"))
    room("b", "质检部：独立验收", used("Bash", command="secret-command"), stoppedByUser=True)
    room("c", "工程部：修填表", used("Edit", file_path="/a/b/answers.py"), finished=True, ago=900)
    room("d", "注册二组：UKG", used("WebSearch", query="q"), ago=900)
    room("e", "旧的：昨天", "", ago=2 * team.DAY)
    room("f", "提速组：开几个", used("Bash", command="x"), ago=900)
    got = {a["name"]: a for a in team.agents(time.time())}
    assert {n: a["state"] for n, a in got.items()} == {"情报组（找岗位）": "在干活", "检查一组（查改过的填表程序）": "停了", "填表一组（修填错的题）": "做完了", "注册二组": "关掉了", "提速组（打通新网站）": "没动静"}
    assert next(iter(got)) == "情报组（找岗位）"  # 在干活的排最前
    assert [a["did"][0]["text"] for a in got.values()][:1] == ["看 40 家公司"] and got["填表一组（修填错的题）"]["did"][0]["text"] == "改文件 answers.py"
    assert "secret-command" not in json.dumps(list(got.values()), ensure_ascii=False)


def test_steps_are_counted_once_and_keep_up(room):
    p = room("a", "情报组：找岗位", used("Bash", command="1") + line("user", type="tool_result", content='"type":"tool_use"') + used("Bash", command="2"))
    assert team.steps(p) == 2
    with p.open("a", encoding="utf-8") as f:
        f.write(used("Bash", command="3") + used("Bash", command="4")[:-1])  # 最后一行正写到一半
    assert team.steps(p) == 3
    with p.open("a", encoding="utf-8") as f:
        f.write("\n")
    assert team.steps(p) == 4 and len(team.recent(p)) == 4
