"""The second link put in beside one the program cannot use: once either is sent, the other never is. Made-up companies, no network."""
from test_board import b  # noqa: F401, I001  最先导入：它把资料夹换成临时的

import board
import manager
import more_boards
import pytest

WORK = " ".join(f"duty{n} report{n} model{n} table{n}" for n in range(60))
ONE, TWO = " ".join(f"about{n} our{n} benefit{n}" for n in range(20)), " ".join(f"equal{n} notice{n} privacy{n}" for n in range(20))  # 两个网站各加各的开头和结尾
CFG = {"分类": [{"名称": "数据", "岗位名关键词": ["data"]}]}


def put_in(b, title, place="Boston, MA, US"):  # noqa: F811
    b.add({"id": "a", "company": "Acme", "title": "Data Analyst Intern", "url": "https://careers-acme.icims.com/jobs/12345/job", "ats": "icims", "location": "Boston, MA", "stage": "web", "jd": f"{ONE} {WORK}"})
    new = {"ats": "successfactors", "company": "Acme", "title": title, "url": "https://jobs.acme.example/job/Boston-X-MA/1234567801/?ats=successfactors", "location": place, "jd": f"{WORK} {TWO}", "us": True}
    assert more_boards.other_door(b, [new], CFG) == 1
    return next(r["id"] for r in b.rows() if r["id"] != "a")


@pytest.mark.parametrize("title", ["Data Analyst Intern", "Data Analyst Intern - Summer 2027", "Intern, Data Analyst"])
@pytest.mark.parametrize("now", [board.DONE, board.UNSURE, board.BY_HAND, board.APPLYING])
def test_one_sent_stops_the_other(b, title, now):  # noqa: F811
    second = put_in(b, title)
    b.move("a", now, "测试")
    assert manager.sent_twin(b, second)["id"] == "a"
    b.move("a", board.MANUAL, "测试"), b.move(second, now, "测试")
    assert manager.sent_twin(b, "a")["id"] == second


def test_another_city_is_another_job(b):  # noqa: F811
    second = put_in(b, "Data Analyst Intern - Summer 2027", "Dallas, TX, US")
    b.move("a", board.DONE, "测试")
    assert manager.sent_twin(b, second) is None


@pytest.mark.parametrize("end", ["Acme provides equal employment opportunity to all applicants", "Acme is an equal-opportunity employer", "Equal Opportunity Employer and we welcome everyone"])
def test_the_employers_own_statement_says_nothing_about_the_language(end):
    import gate
    assert gate.must_speak(f"Be here. Fluent in written and spoken Spanish required {end} regardless of age.").startswith("Fluent in written")


@pytest.mark.parametrize("line", ["Bilingual Spanish and English employment opportunities are open in Miami", "Acme is an equal opportunity employer Fluency in Spanish preferred", "Fluent in Spanish is a plus Acme is an equal opportunity employer"])
def test_a_wish_beside_that_statement_stays_a_wish(line):
    import gate
    assert gate.must_speak(f"Be here. {line}. Pay is $25.") == ""
