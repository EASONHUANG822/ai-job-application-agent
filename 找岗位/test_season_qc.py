"""第 34 批质检：网址里的 2028 是哪年毕业、哪个学年、岗位号的，不拿掉。"""
import pytest

import season

AT = "https://x.wd3.myworkdayjobs.com/Site/job/NY/"


@pytest.mark.parametrize("end, jd, later", [
    ("Class-of-2028-Summer-Intern_R1", "", False), ("Summer-Internship-Class-of-2028_R1", "", False), ("Summer-Internship-Graduating-2028_R1", "", False), ("2027-2028-Summer-Intern_R1", "", False),
    ("Summer-Intern_2028", "", False), ("2028-Summer-Intern_R1", "This internship runs June to August 2027.", False), ("Summer-Internship-2028_R1", "Summer Internship Program (2027)", False),
    ("Quant-Summer-Internship-Program-2028-New-York_JR-1", "", True), ("M-A-Internship---Summer-2028-_R2-2", "Application Deadline: 01/03/2027. Graduating in Dec. 2028.", True), ("2028-Summer-Analyst_JR-1", "", True)])
def test_which_2028_it_is(end, jd, later):
    assert bool(season.later_summer({"url": AT + end, "title": "Intern", "jd": jd})) == later
