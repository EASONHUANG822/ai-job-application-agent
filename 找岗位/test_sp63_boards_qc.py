"""第 54 批质检：同一个 Teamtailor 岗位，带不带 ?ats=teamtailor 都是同一个。放在 找岗位/。"""
import pytest

import dataset
import twins
from jobagent import rules
from test_board import b  # noqa: F401 - 换成临时文件夹
from test_dataset import row

MARK = "?ats=teamtailor"


@pytest.mark.parametrize("path", ["/jobs/619654-data-intern", "/jobs/619654-2027-summer-data-intern", "/jobs/10619654-data-intern", "/en/jobs/619654-2027-data-intern"])
def test_two_spellings_are_one_job(path):
    url = "https://careers.acme.example" + path
    one = {"id": "a", "url": url, "company": "Acme", "title": "Data Intern, Summer 2027", "location": "Boston, MA", "jd": ""}
    two = {"id": "b", "url": url + MARK, "company": "Acme Robotics", "title": "2027 Data Internship", "location": "Boston, MA", "jd": ""}
    assert rules.detect_ats(url) == rules.detect_ats(url + MARK) == "teamtailor"
    same = twins.groups([one, two])
    assert same(one) == same(two)


def test_a_number_without_a_title_is_as_before():
    assert twins.by_number("https://acme.isolvedhire.com/jobs/1234567-98765.html") is None and twins.by_number("https://acme.com/jobs/2027-summer-intern") is None


def test_the_mark_stays_so_the_number_stays():
    """总表里存的都带记号；不带就换了编号，投过的会当成新的再进来。"""
    d = dataset
    for url, want in (("https://careers.acme.example/jobs/619654-data-intern", MARK), ("https://careers.acme.example/en/jobs/619654-2027-data-intern", MARK), ("https://acme.na.teamtailor.com/jobs/619654-data-intern", ""),
                      ("https://careers.acme.example/jobs/619654-data-intern" + MARK, "")):
        assert d.posting("teamtailor", row(url=url), "2026-12-23")["url"] == url + want
