"""独立质检 sp45：外壳页面上还有别的岗位、网站坏了、正文没拿到。网站都是假的，不联网。"""
import json
import time

import fronts as f
import more_boards as m
import pytest
import requests
from test_board import b  # noqa: F401
from test_line import home  # noqa: F401
from test_more_boards import wants  # noqa: F401

W = "https://acme.wd5.myworkdayjobs.com/Careers/job/"
U = "https://careers.acme.example/us/en/job/ACMEUSR1234EXTERNALENUS/Data-Intern"
MINE, OTHER = W + "Boston-MA/Data-Intern_R1234", W + "Boston-MA/Senior-Accountant_R9999"


@pytest.fixture(autouse=True)
def quick(monkeypatch, tmp_path):
    monkeypatch.setattr(f, "NAP", 0), monkeypatch.setattr(f, "SEEN", tmp_path / "看过.json"), monkeypatch.setattr(m, "NAP", dict.fromkeys(m.NAP, 0))
    monkeypatch.setattr(f, "ready", lambda: {"workday", "successfactors", "taleo", "phenom", "greenhouse"})


@pytest.mark.parametrize("body, want", [
    (f'{{"similarJobs":[{{"applyUrl":"{OTHER}/apply"}}],"job":{{"applyUrl":"{MINE}/apply"}}}}', MINE),  # 别的岗位排在前面
    (f'<h1>This job is no longer available</h1>{{"similarJobs":[{{"applyUrl":"{OTHER}/apply"}}]}}', ""),  # 只剩别的岗位
    (f'<a class="job-apply" href="https://x.icims.com/jobs/1234/login">Apply</a><a href="{OTHER}">Senior Accountant</a>', "https://x.icims.com/jobs/1234/login"),  # 自己的投不了，不拿别人的顶
    ('<a href="https://acme.wd5.myworkdayjobs.com/Careers/login">Sign in</a><script src="https://cdn.avature.net/widget.js"></script>', ""),
    ('<a class="apply" href="https://[acme/apply">Apply</a>', ""),
    ('{"job":{"externalApply":true},"similarJobs":[{"externalApply":false}]}', ""), ('{"job":{"externalApply":false},"similarJobs":[{"externalApply":false}]}', U + "?ats=phenom"),
    (f'{{"a":"{W}Austin-TX/Data-Intern_R7777","b":"{W}Boston-MA/Data-Intern_R8888"}}', W + "Boston-MA/Data-Intern_R8888")])  # 同名的看城市
def test_only_the_link_of_this_job(body, want):
    assert f.behind(*(body, U, "Data Intern", "Boston, MA")[:f.behind.__code__.co_argcount])[0] == want


def test_a_year_is_no_number_of_a_job():
    assert f.behind(f'<a class="apply" href="{W}Boston-MA/2027-Accounting-Intern_R9999/apply">', "https://jobs.acme.example/job/data-intern-2027/7")[0] == ""


def test_a_name_is_read_as_it_is_written():
    assert f.behind('{"hiringOrganization":{"@type":"Organization","name":"Johnson \\u0026 Johnson"}}', U)[1] == "Johnson & Johnson"


class Answer:
    def __init__(self, code=200, text="", url="", history=()):
        self.status_code, self.text, self.url, self.history, self.headers = code, text, url, history, {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


def job(i, host="a.example"):
    return {"ats": "phenom", "company": "Acme", "title": "Data Intern", "url": f"https://{host}/job/{i}/data-intern", "slug": f"{host}{i}", "location": "Boston, MA", "us": True, "posted": "", "from": "freehire.me 公开职位搜索"}


@pytest.fixture
def round_(monkeypatch):
    def _(jobs, answer):
        asked, state = [], {"seen": {}, "no": {}}
        monkeypatch.setattr(f.requests, "get", lambda url, **k: (asked.append(url), answer(url))[1])
        found, n = f.open_all(jobs, state, time.time() + 60, lambda u: u)
        return [j["url"] for j in found], n, asked, state
    return _


def test_a_site_that_is_down_is_not_asked_for_every_job(round_):
    found, n, asked, state = round_([job(1000 + i) for i in range(8)], lambda u: Answer(500, url=u))
    assert len(asked) == 3 and n["连不上"] == 8 and not state["seen"]


def test_a_check_written_as_a_page_is_a_refusal(round_):
    _, n, asked, state = round_([job(1), job(2)], lambda u: Answer(200, "<title>Just a moment...</title>", u))
    assert len(asked) == 1 and "a.example" in state["no"] and not state["seen"]


@pytest.mark.parametrize("to, want", [("https://a.example/search-jobs", []), ("https://a.example/en/job/1234/data-intern", [MINE])])
def test_led_away_to_the_search_page(round_, to, want):
    assert round_([job(1234)], lambda u: Answer(200, f'<a class="job-apply" href="{MINE}/apply">', to, [1]))[0] == want


def test_one_broken_page_does_not_end_the_round(round_):
    found, *_ = round_([job(1), job(1234, "b.example")], lambda u: Answer(200, '<a class="apply" href="https://[x/apply">' if "a.example" in u else f'<a class="apply" href="{MINE}/apply">', u))
    assert found == [MINE]


def test_what_cannot_be_applied_to_now_is_looked_at_again_in_two_weeks(round_):
    *_, state = round_([job(1)], lambda u: Answer(200, '<a class="apply" href="https://x.icims.com/jobs/1/login">', u))
    f.save({**state, "seen": {k: t - 15 * 86400 for k, t in state["seen"].items()}})
    assert json.loads(f.SEEN.read_text())["seen"] == {}


def test_a_posting_whose_text_did_not_come_is_not_called_seen(wants, monkeypatch):  # noqa: F811
    """copied() 连不上也回 None：原来记成“已经关了”，120 天不再看。"""
    monkeypatch.setattr(f.boards, "Wants", lambda b: wants), monkeypatch.setattr(f, "listed", lambda days, w, seen: [job(1)])
    monkeypatch.setattr(f, "open_all", lambda jobs, state, end: (state["seen"].update({jobs[0]["slug"]: int(time.time())}), state["no"].update({"b.example": time.time() + 9999}),
                                                                 ([{**jobs[0], "url": "https://boards.greenhouse.io/acme/jobs/1234567", "ats": "greenhouse"}], f.Counter()))[2])
    monkeypatch.setattr(m, "copied", lambda j: None), monkeypatch.setattr(m, "add", lambda new: None), monkeypatch.setattr(m, "grow", lambda pages, source: 0)
    f.run(False, 60)
    kept = json.loads(f.SEEN.read_text())
    assert kept["seen"] == {} and "b.example" in kept["no"]
