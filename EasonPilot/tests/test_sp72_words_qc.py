"""QC: the words of a page kept for him never cost him the fuller ones, nor the plain reason why it stopped. Goes into EasonPilot/tests/."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError

from jobagent import config
from jobagent.apply import runner

ASKS = ["Do you agree to these terms?"]


def keep(words, job="j1"):
    def printed(page):
        if isinstance(words, Exception):
            raise words
        return words
    runner._keep_words(None, SimpleNamespace(row={"id": job}), SimpleNamespace(printed=printed), ASKS)


def test_what_the_last_check_kept_stays(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    (tmp_path / "debug").mkdir()
    full = tmp_path / "debug" / "terms-j1.txt"
    full.write_text("Acme — Intern\n\n停下来的句子：\n\nI waive.\n\n——印着它们的那几页：\n\nall of it", encoding="utf-8")
    keep("only this page")
    assert full.read_text(encoding="utf-8").endswith("all of it")
    assert (tmp_path / "debug" / "terms-j1-page.txt").read_text(encoding="utf-8").endswith("only this page")


def test_its_own_is_written_anew(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    keep("first"), keep("second")
    assert [p.name for p in (tmp_path / "debug").iterdir()] == ["terms-j1.txt"] and "second" in (tmp_path / "debug" / "terms-j1.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("words", [PlaywrightError("gone"), "a letter no file takes \ud800"])
def test_nothing_raised(tmp_path, monkeypatch, words):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    keep(words)


def test_no_folder_to_write_in(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("x")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "file")
    keep("words")
