"""第 47 批的独立质检。放进 找岗位/ 跑：pytest 找岗位/test_board.py 找岗位/test_sp54_qc.py。不联网，不碰真实数据。"""
from collections import Counter

import pytest
from test_board import b  # noqa: F401
from test_line import home  # noqa: F401
from test_more_boards import JD, PLAN, wants  # noqa: F401

import dataset
import gate
import more_boards as m
import twins

FILL = " You will help the team and learn from great people." * 8


@pytest.mark.parametrize("line", [
    "Currently attending an accredited college or university at a Junior level in attempts to receive a Bachelor's degree in Business.",
    "Applicants must be enrolled at least at a junior level.",
    "Exceptional Junior level undergraduate.",
    "Upper-classman designation, senior level preferred.",
    "Must have senior-level academic standing.",
    "Rising sophomore in college or beyond; studying marketing.",
    "Be currently enrolled in the third year or beyond of a bachelor's program in Marketing.",
    "Graduating in 2028 or beyond. Pursuing a Bachelor's degree in Business.",
    "Pursuing a Bachelor's degree in Finance. Undergrad: $38-44/hour. Grad Students: $48-64/hour.",
    "Must have completed sophomore year. Pay: $22/hr undergrad students, $24/hr grad students.",
    "Open to under-grad students pursuing a Bachelor's degree.",
    "Currently pursuing a Bachelor's degree in Finance. CPA, MBA or advanced degree a plus.".replace("MBA or", "or"),
])
def test_only_undergraduates_is_still_seen(line):
    assert gate.undergrad_line(line + FILL)


@pytest.mark.parametrize("line", [
    "You will present reports to senior level managers and professors.",
    "May provide guidance to or train junior level support personnel.",
    "Work closely with senior-level biostatisticians and senior level brokerage professionals.",
    "You will be paired with a mid-to-senior level employee who is your mentor.",
    "Must be pursuing a bachelor's or advanced degree from an accredited college.",
    "Pursuing a Bachelor's degree in Insurance, any relevant degree, or advanced degree at an accredited college.",
    "Sophomores, juniors, seniors, and grad students are all welcome.",
])
def test_postings_that_take_him_are_not_held_up(line):
    assert not gate.undergrad_line(line + FILL)


SAME = [
    ("https://careers.robot.com/jobs/619654-robot-analyst-intern?ats=teamtailor", "teamtailor", "careers.robot.com:619654"),
    ("https://acme.isolvedhire.com/jobs/1914020", "applicantpro", "acme:1914020"),
    ("https://acme.csod.com/ux/ats/careersite/1/requisition/87484/application?c=acme", "cornerstone", "acme:87484"),
    ("https://acme.avature.net/en_US/careers/JobDetail/Data-Intern/195465", "avature", "acme.avature.net:195465"),
    ("https://acme.taleo.net/careersection/2/jobdetail.ftl?job=071620", "taleo", "acme.taleo.net/ex:071620"),
    ("https://acme.clearcompany.com/careers/jobs/0994e5db-cab2-724b-a02c-2889e340abf6/apply", "hrmdirect", "acme:0994e5db-cab2-724b-a02c-2889e340abf6"),
    ("https://recruitingbypaycor.com/career/JobIntroduction.action?clientId=AB&id=8a78&source=x", "paycor", "AB:8a78"),
]
KNOWN = {("cornerstone", "acme"): "4", ("avature", "acme.avature.net"): "careers/"}


@pytest.mark.parametrize("old, system, number", SAME)
def test_a_job_already_sent_is_known_by_its_number(wants, old, system, number):  # noqa: F811
    """总表里投过的是另一种写法，公司名也不一样：不能当成新的再进来，投递前的那道关也要认得出。"""
    url = m.link(system, number, KNOWN)
    assert url and twins.by_number(old) == twins.by_number(url) is not None
    wants.rows.append({"id": "sent", "company": "Acme Holdings of Ohio", "title": "Something Else Intern", "url": old, "status": "投递成功"})
    j = {"ats": m.OURS.get(system, system), "company": "Acme", "title": "Data Analyst Intern", "url": url, "location": "Boston, MA", "us": True, "from": "x", "posted": "", "slug": "s"}
    new, _, why = m.sift([j], wants, PLAN, reader=lambda j, get: {**j, "jd": JD})
    assert not new and why == Counter({"已经有了": 1})


def test_two_different_numbers_stay_two_jobs():
    for system, a, z in (("taleo", "acme.taleo.net/ex:071620", "acme.taleo.net/ex:071621"), ("avature", "acme.avature.net:1", "acme.avature.net:2"), ("paycor", "AB:1", "AB:2")):
        assert twins.by_number(m.link(system, a, KNOWN)) != twins.by_number(m.link(system, z, KNOWN))


def test_an_american_firm_also_has_jobs_abroad():
    assert dataset.american("Multiple Locations", "", "Data Intern", "https://x/1", at_home=True)
    assert not dataset.american("Toronto, Ontario, Canada", "", "Data Intern", "https://x/1", at_home=True)
    assert not dataset.american("London, United Kingdom", "", "Data Intern", "https://x/1", at_home=True)
