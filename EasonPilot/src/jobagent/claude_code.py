"""Ask Claude through the Claude Code login on this computer (`claude -p`), no API key.

One short process per question, so nothing of one job can reach another. No tools, no project files, no saved session:
whatever a web page or an e-mail says in the prompt, there is nothing it could make Claude do. The prompts carry personal
data, so the system prompt goes through a private temporary file, not the command line (`ps` shows that to every program).

The process is ready 0.1 to 0.2 s after its start, so keeping some open in advance gains nothing. It
takes 0.5 s to exit after its answer: ask() returns with the answer and doesn't wait for that. The rest is Claude reading
(0.8 s), thinking and writing. The system prompt is cached for an hour, by its exact text: one that differs by a word is
written again at 40 times the price of a cached one, so what changes from job to job belongs in the user message.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import config, shared

TIMEOUT = 240       # seconds for one answer
AT_ONCE = threading.Semaphore(6)  # processes one program runs at the same time
TOGETHER = 12       # and all programs added up: a trial run, a submission and the screening go side by side
MOST = 3_500_000    # bytes of one image; base64 makes it a third bigger, and the API stops at 5 MB
SIDE = 7900         # the API takes images up to 8000 pixels a side; full-page screenshots are taller
FULL = re.compile(r"(?i)(usage|rate|session|weekly|5-hour|opus|sonnet) limit|limit (reached|will reset)|hit your .{0,20}limit|out of (extra )?usage|credit balance")
LOGIN = re.compile(r"(?i)not logged in|/login|authentication|oauth|expired")
QUIET = {"CLAUDE_CODE_DISABLE_TERMINAL_TITLE": "1",         # else every question is sent a second time, to name the session
         "CLAUDE_CODE_MESSAGES_PROMPT_CACHE_TTL": "5m",     # the question itself is asked once: an hour's cache for it costs 60% more
         "CLAUDE_CODE_DISABLE_ENVIRONMENT_INFO": "1"}       # folder, shell, system: nothing here is about them. The last two aren't in
#                                                             the documentation (2.1.357 has them); a version without them ignores them
JSON_ONLY = "\n\nReply with exactly one JSON object and nothing else: no prose before or after it, no code fence."


class Full(RuntimeError):
    """The plan's usage limit is reached, or the login ended: waiting a few seconds doesn't help."""


class Failed(RuntimeError):
    """This one answer didn't come; asking again may work."""


class Silent(Failed):
    """No answer within the time allowed."""


def program() -> str:
    """launchd starts programs with a short PATH, so look where the installer puts it too."""
    found = shutil.which("claude") or next((str(p) for p in (Path.home() / ".local/bin/claude", Path("/opt/homebrew/bin/claude"), Path("/usr/local/bin/claude")) if p.exists()), "")
    if not found:
        raise Full("这台电脑上找不到 Claude Code（claude 命令）")
    return found


def _image(url: str) -> dict:
    kind, _, data = url.partition(";base64,")
    kind = kind.removeprefix("data:")
    raw = base64.b64decode(data)
    if raw[:8] == b"\x89PNG\r\n\x1a\n" and (max(struct.unpack(">II", raw[16:24])) > SIDE or len(raw) > MOST):
        kind, data = _shrink(raw)
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": data}}


def _shrink(png: bytes) -> tuple[str, str]:
    """A smaller JPEG, made by macOS's own `sips`."""
    with tempfile.TemporaryDirectory(prefix="jobagent-") as d:
        a, b = Path(d) / "a.png", Path(d) / "b.jpg"
        a.write_bytes(png)
        size = min(SIDE, max(struct.unpack(">II", png[16:24])))
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "70", "-Z", str(size), str(a), "--out", str(b)], check=True, capture_output=True, timeout=60)
        return "image/jpeg", base64.b64encode(b.read_bytes()).decode()


def content(user) -> list[dict]:
    """The callers write OpenAI-style parts: text, or text and image_url."""
    if isinstance(user, str):
        return [{"type": "text", "text": user}]
    return [_image(p["image_url"]["url"]) if p.get("type") == "image_url" else {"type": "text", "text": p["text"]} for p in user]


@contextlib.contextmanager
def _place():
    """One of the places all programs share."""
    while not (held := next((h for i in range(TOGETHER) if (h := shared.hold(f"claude-{i}"))), None)):
        time.sleep(0.3)
    try:
        yield
    finally:
        held.release()


def _answer(cmd: list[str], message: str, timeout: float, cwd: str, env: dict) -> tuple[dict, str]:
    """The `result` line as soon as it is there, and otherwise {} and why. The process then ends by itself."""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env)
        late = threading.Event()
        clock = threading.Timer(timeout, lambda: (late.set(), p.kill()))
        clock.daemon = True
        clock.start()

        def send() -> None:  # beside the reading: screenshots are bigger than what a pipe holds
            with contextlib.suppress(OSError):  # it ended before reading everything: its last words say why
                with p.stdin:
                    p.stdin.write(message)

        def leave() -> None:
            with contextlib.suppress(OSError, ValueError):
                p.stdout.read()
            p.wait()
            clock.cancel()
        try:
            threading.Thread(target=send, daemon=True).start()
            for line in p.stdout:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(d, dict) and d.get("type") == "result":
                    threading.Thread(target=leave, daemon=True).start()
                    return d, ""
            p.wait()
        except BaseException:
            p.kill()
            raise
        clock.cancel()
        if late.is_set():
            raise Silent(f"Claude {timeout:.0f} 秒没有回答")
        err.seek(0)
        return {}, err.read().strip() or f"没有回答（退出码 {p.returncode}）"


def _note(system: str, model: str, effort: str, got: dict, seconds: float) -> None:
    """One line per question in data/llm_usage.jsonl: which kind (the first words of its instructions) and how many tokens. The
    plan's limit is what ends a day's submissions, and nothing said what used it up.
    Nothing of the question or the answer is kept, and a line that can't be written stops nothing."""
    with contextlib.suppress(Exception):
        used = got.get("usage") or {}
        line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "for": " ".join(system.split()[:9])[:60], "model": model, "effort": effort, "ok": bool(got) and not got.get("is_error"),
                **{k: int(used.get(name) or 0) for k, name in (("new", "input_tokens"), ("written", "cache_creation_input_tokens"), ("cached", "cache_read_input_tokens"), ("out", "output_tokens"))},
                "usd": round(float(got.get("total_cost_usd") or 0), 5), "s": round(seconds, 1)}
        with (config.DATA_DIR / "llm_usage.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")


def ask(system: str, user, model: str, effort: str = "medium", timeout: float = TIMEOUT) -> str:
    """Claude's answer as text."""
    began, message = time.monotonic(), json.dumps({"type": "user", "message": {"role": "user", "content": content(user)}}) + "\n"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE", "LLM_", "GMAIL_"))}  # the login, never some API key that bills elsewhere
    with AT_ONCE, _place(), tempfile.TemporaryDirectory(prefix="jobagent-") as empty:  # an empty folder: no CLAUDE.md to pick up
        prompt = Path(empty) / "system.txt"
        prompt.touch(mode=0o600)
        prompt.write_text(system + JSON_ONLY, encoding="utf-8")
        cmd = [program(), "-p", "--model", model, "--effort", effort, "--tools", "", "--system-prompt-file", str(prompt), "--setting-sources", "", "--strict-mcp-config",
               "--disable-slash-commands", "--no-session-persistence", "--verbose", "--input-format", "stream-json", "--output-format", "stream-json"]
        got, why = _answer(cmd, message, timeout, empty, {**env, **QUIET})
    _note(system, model, effort, got, time.monotonic() - began)
    text = str(got.get("result") or "")
    if got and not got.get("is_error") and text.strip():
        return text
    why = text or why or "没有回答"
    raise (Full if FULL.search(why) or LOGIN.search(why) else Failed)(why[:300])
