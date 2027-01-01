"""第 70 批质检：学校“开设 graduate and undergraduate programs”不等于收研究生。虚构的句子。"""
import pytest

import gate


@pytest.mark.parametrize("line", [
    "Must be an undergraduate currently enrolled at a university offering graduate and undergraduate programs.",
    "Must be an undergraduate student enrolled at a college that has graduate and undergraduate programs.",
    "Must be an undergraduate enrolled in a school with graduate and undergraduate programs."])
def test_what_the_school_offers_is_not_who_may_apply(line):
    assert gate.undergrad_line(line)


@pytest.mark.parametrize("line", ["Open to those enrolled in graduate and undergraduate programs; undergraduate students from all majors may apply.",
                                  "Must be currently enrolled in an accredited graduate or undergraduate program."])
def test_both_may_apply(line):
    assert not gate.undergrad_line(line)
