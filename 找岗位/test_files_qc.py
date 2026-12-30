"""第 34 批质检：按文件名留着的旧求职信要停；简历那一格照旧只认这次传的。"""
import pytest

import final_check

SENT = {"label": "Resume", "what": "resume", "file": "r.pdf"}


def kept(label, name):
    return {"label": label, "what": name, "file": name}


@pytest.mark.parametrize("files, stops", [
    ([SENT], False), ([SENT, kept("Additional documents:", "Transcript.pdf")], False), ([SENT, kept("Resume / Cover Letter", "r.pdf")], False),
    ([SENT, kept("Cover Letter", "Alex_Rivera_Cover_Letter.pdf")], True), ([SENT, kept("Additional documents:", "Alex_Rivera_Cover_Letter.pdf")], True), ([SENT, kept("Cover letter", "Letter.pdf")], True),
    ([kept("Resume", "Old_Resume.pdf")], True), ([kept("Resume", "resume.pdf")], True)])
def test_what_may_go_out(files, stops):
    assert bool(final_check.check_files(files, "r.pdf")) == stops
