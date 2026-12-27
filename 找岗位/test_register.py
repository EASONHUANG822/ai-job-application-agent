"""register.py：只注册，不填表、不提交、不改总表。不开浏览器，不联网。"""
import os
import shutil
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
AUTOAPPLY = HERE.parent / "EasonPilot"
if "JOBAGENT_HOME" not in os.environ:
    HOME = Path(tempfile.mkdtemp())
    (HOME / "config").mkdir()
    for n in ("settings", "profile", "answers"):
        shutil.copy(AUTOAPPLY / f"config/{n}.example.yaml", HOME / f"config/{n}.yaml")
    os.environ["JOBAGENT_HOME"] = str(HOME)
sys.path[:0] = [str(HERE), str(AUTOAPPLY / "src")]

import register  # noqa: E402


class Fake:
    root = None

    def __init__(self, auth, fields=(1,)):
        self.auth, self.fields = list(auth), fields

    def open(self, page, row, ctx, snapshot):
        pass

    def handle_auth(self, page, snap, ctx):
        step = self.auth.pop(0) if self.auth else False
        if isinstance(step, Exception):
            raise step
        return step

    def relevant(self, f):
        return True


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(register.forms, "snapshot", lambda page, root=None: SimpleNamespace(fields=[1], captcha=go.captcha, captcha_box="open"))

    def go(adapter):
        monkeypatch.setattr(register, "adapter_for", lambda ats, url="": adapter)
        return register.register(SimpleNamespace(url="https://acme.example/", wait_for_timeout=lambda ms: None), {"id": "1", "url": "https://acme.example/"}, SimpleNamespace())
    go.captcha = False
    return go


def test_stops_at_the_first_page_of_the_form(run):
    assert run(Fake([True, True, False])) == register.OK


def test_says_so_when_the_first_page_has_a_human_check(run):
    run.captcha = True
    assert run(Fake([])).startswith(register.OK) and "本人" in run(Fake([]))


def test_says_why_it_stopped(run):
    assert run(Fake([register.Blocked("要人机验证")])) == "停下：要人机验证"


def test_a_browser_error_never_quotes_what_was_typed(run):
    assert "my-password" not in run(Fake([register.PlaywrightError('fill("my-password")')]))


def test_a_company_applied_to_elsewhere_or_a_paused_system_is_not_opened(monkeypatch, capsys):
    monkeypatch.setattr(register.config, "settings", lambda: {"applying": {"hold_companies": ["Acme"]}})
    monkeypatch.setattr(register.config, "profile", lambda: {"contact": {"email": "a@example.com"}})
    monkeypatch.setattr(register, "BrowserSession", lambda *a, **k: nullcontext(SimpleNamespace(new_page=lambda: pytest.fail("opened a page"))))
    monkeypatch.setattr(register.board, "Board", lambda: SimpleNamespace(get=lambda i: {"company": "Acme Corp"} if i == "1" else {"company": "Globex"} if i == "3" else None, close=lambda: None))
    monkeypatch.setattr(register.pause, "why", lambda row: "这个系统先停一会儿")
    monkeypatch.setattr(sys, "argv", ["register.py", "1", "2", "3"])
    assert register.main() == 1
    said = capsys.readouterr().out
    assert "没有注册" in said and "总表里没有" in said and "先停一会儿" in said
