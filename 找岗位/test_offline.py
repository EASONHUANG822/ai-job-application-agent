"""家里断网的时候：不领新岗位，手上那份原样放回。"""
import pytest
import requests
from test_board import apply_jobs, b, board, fake, job  # noqa: F401  先导入它：它把资料夹换成临时的

from jobagent.apply import runner

GOTO = "浏览器操作出错：Page.goto: net::ERR_CERT_AUTHORITY_INVALID at https://x.example"


def told(monkeypatch, status, reason, *before):
    """每一份都是这个结果；before：在它之前先记下的投递记录。"""
    seen = []

    def run_apply(db, mode, ids=None, **kw):
        row = db.get(ids[0])
        seen.append(row["company"])
        for s in before:
            db.add_attempt(row["id"], "submit", s, "", [], [], "")
        out = runner.Outcome(status, reason, [], [], "u")
        runner._record(db, row, out, mode)
        return [(row, out)]
    monkeypatch.setattr(runner, "run_apply", run_apply)
    return seen


def go():
    return apply_jobs.run("submit", 99)


@pytest.mark.parametrize("status, reason, up", [
    ("failed", GOTO, True),  # 断网刚过去，网站的报错说得清楚
    ("failed", "「提交前核对」这一步 7 分钟没有进展，先放下", False),
    ("blocked", "Workday 登录/注册多次没有成功（密码可能不符合该公司要求），请手动投", False),
    ("retry", "浏览器操作出错：Page.goto: net::ERR_NAME_NOT_RESOLVED at https://x.example", False)])
def test_a_job_the_outage_stopped_waits_as_it_was(b, monkeypatch, status, reason, up):  # noqa: F811
    jid = job(b, "acme")
    told(monkeypatch, status, reason)
    monkeypatch.setattr(apply_jobs, "online", lambda: up)
    monkeypatch.setattr(apply_jobs, "wait_online", lambda *a: None)
    assert go() == 1
    now = b.get(jid)
    assert now["status"] == board.QUEUED and not now["trial"] and now["reason"].startswith(apply_jobs.OFFLINE)


def test_a_site_that_is_gone_is_given_up_after_two_more_tries(b, monkeypatch):  # noqa: F811
    jid = job(b, "acme")
    told(monkeypatch, "failed", GOTO)
    states = [(go(), b.get(jid)["status"])[1] for _ in range(3)]
    assert states == [board.QUEUED, board.QUEUED, board.NEW]


@pytest.mark.parametrize("status, reason, before, want", [
    ("failed", "提交后网页没有反应：" + GOTO, (), board.FAILED),
    ("failed", GOTO, (runner.SUBMITTING,), board.NEW),  # 点过提交：照原来的规矩，绝不自己再投一次
    ("unconfirmed", GOTO, (), board.UNSURE), ("submitted", "", (), board.DONE)])
def test_what_was_sent_or_may_have_been_never_goes_back(b, monkeypatch, status, reason, before, want):  # noqa: F811
    jid = job(b, "acme")
    told(monkeypatch, status, reason, *before)
    monkeypatch.setattr(apply_jobs, "wait_online", lambda *a: None)
    monkeypatch.setattr(apply_jobs, "online", lambda: False)
    go()
    assert b.get(jid)["status"] == want


def test_an_ordinary_stop_with_the_net_up_is_what_it_was(b, monkeypatch):  # noqa: F811
    jid = job(b, "acme")
    told(monkeypatch, "blocked", "有必填题答不了：Shoe size")
    go()
    assert b.get(jid)["status"] == board.NEW and "Shoe size" in b.get(jid)["trial"]


def test_no_job_is_taken_until_the_net_is_back(b, monkeypatch):  # noqa: F811
    job(b, "acme")
    seen, waits = told(monkeypatch, "submitted", ""), []
    monkeypatch.setattr(apply_jobs, "online", lambda: len(waits) >= 3)
    monkeypatch.setattr(apply_jobs.time, "sleep", lambda s: (waits.append(s), seen or waits)[0])
    assert go() == 1 and waits == [15, 15, 15] and seen == ["acme"]


def test_it_does_not_wait_for_ever(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(apply_jobs, "online", lambda: False)
    monkeypatch.setattr(apply_jobs.time, "time", lambda: clock[0])
    monkeypatch.setattr(apply_jobs.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    apply_jobs.wait_online()
    assert 1800 <= clock[0] <= 1830


@pytest.mark.parametrize("answer, up", [(None, True), (requests.exceptions.SSLError("self-signed"), False), (requests.ConnectionError("no route"), False), (requests.Timeout(), False)])
def test_online_asks_and_checks_the_certificate(monkeypatch, answer, up):
    asked = []

    def head(url, **kw):
        asked.append((url, kw))
        if answer:
            raise answer
    monkeypatch.undo()  # conftest 把它换成了一直通
    monkeypatch.setattr(apply_jobs.requests, "head", head)
    assert apply_jobs.online() is up
    assert asked and "verify" not in asked[0][1]
