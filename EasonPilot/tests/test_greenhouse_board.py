"""A Greenhouse job known only by the employer's own address opens on Greenhouse's form. No network."""
import json

import pytest
import requests

from jobagent import jd
from jobagent.apply import adapters

URL = "https://www.acme.example/careers/positions/8175447?gh_jid=8175447"
FORM = "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=8175447"


@pytest.fixture
def ask(monkeypatch):
    """What Greenhouse's public interface answers; `calls` are the addresses asked."""
    calls = []

    def answering(reply):
        def get_json(url, **kw):
            calls.append(url)
            if isinstance(reply, Exception):
                raise reply
            return reply
        monkeypatch.setattr(jd.http, "get_json", get_json)
        return calls
    monkeypatch.setattr(jd, "_gh_board_by_host", {})
    adapters._public_posting.cache_clear()
    yield answering
    adapters._public_posting.cache_clear()


def start(url=URL, title="Payment Risk, Intern", via="given"):
    row = {"url": url, "company": "Acme", "title": title, "screen_json": json.dumps({"jd_via": via})}
    return adapters.Greenhouse().start_url(row)


def gone(code):
    r = requests.Response()
    r.status_code = code
    return requests.HTTPError(response=r)


@pytest.mark.parametrize("via", ["given", "page", ""])
def test_the_board_is_looked_up_by_the_posting_number(ask, via):
    calls = ask({"title": "Payment Risk Intern", "company_name": "Acme", "content": ""})
    assert start(via=via) == FORM and start(via=via) == FORM
    assert calls == ["https://boards-api.greenhouse.io/v1/boards/acme/jobs/8175447?questions=true"]  # asked once


@pytest.mark.parametrize("reply", [gone(404), gone(403), requests.ConnectionError(), {"title": "Software Engineer", "content": ""}, {"content": ""}])
def test_no_answer_or_another_posting_leaves_the_address_alone(ask, reply):
    ask(reply)
    assert start() == URL


def test_nothing_is_asked_when_the_board_is_known_or_there_is_no_number(ask):
    calls = ask({"title": "Payment Risk Intern", "content": ""})
    assert start(via="greenhouse:acmehq") == FORM.replace("for=acme", "for=acmehq")
    assert start("https://job-boards.greenhouse.io/acme/jobs/8175447") == FORM
    assert start("https://www.acme.example/careers/8175447") == "https://www.acme.example/careers/8175447"
    embed = "https://boards.greenhouse.io/embed/job_app?token=8175447"
    assert start(embed) == embed
    assert calls == []
