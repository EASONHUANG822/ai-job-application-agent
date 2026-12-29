"""The "submitting" marker: a run that dies between the submit click and recording the outcome must not let the next
run apply to the same job again. All jobs here are fictional and nothing is opened in a browser."""
import csv
import re
import time
from collections import Counter
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from playwright.sync_api import Error as PlaywrightError

from jobagent import config, pipeline, report
from jobagent.apply import forms, runner
from jobagent.apply.adapters import Failed
from jobagent.db import DB
from jobagent.llm import Throttled
from jobagent.models import Posting
from jobagent.rules import job_id

QA = [{"label": "First Name", "kind": "text", "value": "Alex", "basis": "profile", "error": None, "nth": 0}]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    return tmp_path


def _db(path, *companies):
    db = DB(path)
    for name in companies:
        db.upsert(Posting("Simplify", name, "SWE Intern", f"https://jobs.example/{name}", ["Ann Arbor, MI"], "Software",
                          int(time.time())))
        db.update(job_id(f"https://jobs.example/{name}"), stage="eligible")
    db.commit()  # the marker is written on another connection, which would wait on an open transaction
    return db


def _row(db, name):
    return db.get(job_id(f"https://jobs.example/{name}"))


def _csv(home):
    with (home / "applications.csv").open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _fake_run(monkeypatch, outcome="dry_run"):
    """_run_apply with no browser, mailbox or LLM; returns the list of companies apply_job was called for."""
    monkeypatch.setattr(runner, "BrowserSession", lambda *a, **k: nullcontext(object()))
    monkeypatch.setattr(runner, "read_credentials", lambda path: None)
    monkeypatch.setattr(runner.Mailbox, "from_env", staticmethod(lambda email: None))
    monkeypatch.setattr(pipeline, "score_fit", lambda db, llm=None: 0)
    monkeypatch.setattr(pipeline, "screen_pending", lambda db, *a, **k: pipeline.ScreenStats())
    applied = []
    monkeypatch.setattr(runner, "apply_job", lambda session, row, ctx: applied.append(row["company"])
                        or runner.Outcome(outcome, "ok"))
    return applied


def test_interrupted_submit_goes_to_the_manual_list_and_is_not_applied_again(home, monkeypatch):
    path = home / "jobs.db"
    db = _db(path, "Crashed Robotics", "Fresh Analytics")
    runner._mark_submitting(path, _row(db, "Crashed Robotics"), QA, [str(home / "x-before-submit.png")],
                            "https://jobs.example/Crashed Robotics/apply")  # ...and then the process died
    applied = _fake_run(monkeypatch)
    llm = SimpleNamespace(usage=Counter())

    results = runner._run_apply(db, "dry_run", 5, None, True, False, 1, llm, None)  # even a dry run recovers it
    assert applied == ["Fresh Analytics"]
    crashed = [(r, o) for r, o in results if r["company"] == "Crashed Robotics"]
    assert len(crashed) == 1
    o = crashed[0][1]
    assert o.status == "unconfirmed" and o.reason.startswith("点了提交但") and "jobagent brief" in o.reason
    assert o.answers == QA and o.screenshots and o.url.endswith("/apply")  # what the marker saved, for the review
    row = _row(db, "Crashed Robotics")
    assert row["stage"] == "manual" and row["reason"] == o.reason
    rows = _csv(home)
    assert [(r["公司名称"], r["状态"]) for r in rows] == [("Crashed Robotics", "失败")]  # the dry run itself: no row
    assert rows[0]["失败原因"] == o.reason

    manual = report.write_manual_list(db).read_text(encoding="utf-8")
    maybe = manual.split("## 可能已经提交")[1].split("## 待手动投递")[0]
    assert "Crashed Robotics" in maybe and "Crashed Robotics" not in manual.split("## 待手动投递")[1]
    review = runner.write_review(results, "dry_run").read_text(encoding="utf-8")
    assert "❓ 未确认" in review and "First Name" in review

    applied.clear()
    again = runner._run_apply(db, "dry_run", 5, None, True, False, 1, llm, None)  # the marker is closed now
    assert applied == ["Fresh Analytics"] and [r["company"] for r, _ in again] == ["Fresh Analytics"]
    assert len(_csv(home)) == 1


def test_interrupted_job_is_held_back_even_when_named(home, monkeypatch):
    """`jobagent apply --submit <ID>` right after a crash: the inbox has to be checked first."""
    path = home / "jobs.db"
    db = _db(path, "Crashed Robotics")
    runner._mark_submitting(path, _row(db, "Crashed Robotics"), [], [], "")
    applied = _fake_run(monkeypatch, outcome="submitted")
    results = runner._run_apply(db, "submit", None, [_row(db, "Crashed Robotics")["id"]], True, False, 1,
                                SimpleNamespace(usage=Counter()), None)
    assert applied == []
    assert [o.status for _, o in results] == ["unconfirmed"]


def test_recorded_outcome_supersedes_the_marker(home):
    path = home / "jobs.db"
    db = _db(path, "Done Dynamics", "Hand Applied Labs")
    done = _row(db, "Done Dynamics")
    runner._mark_submitting(path, done, QA, [], "")
    assert [a["job_id"] for a in db.latest_attempts(runner.SUBMITTING)] == [done["id"]]
    runner._record(db, done, runner.Outcome("submitted", "提交成功（看到确认页面）"), "submit")
    assert db.latest_attempts(runner.SUBMITTING) == []

    # the user found the confirmation email and ran `jobagent mark <ID> applied` before the next run
    by_hand = _row(db, "Hand Applied Labs")
    runner._mark_submitting(path, by_hand, [], [], "")
    pipeline.mark(db, by_hand["id"], "applied", None)
    assert runner.recover_interrupted(db) == []
    assert _row(db, "Hand Applied Labs")["stage"] == "applied"
    assert db.latest_attempts(runner.SUBMITTING) == []
    assert [r["状态"] for r in _csv(home) if r["公司名称"] == "Hand Applied Labs"] == ["已提交"]


class _Page:
    url = "https://jobs.example/apply"

    def on(self, event, handler):
        pass

    def screenshot(self, path, full_page, mask=()):
        pass

    def route(self, url, handler):
        pass

    def locator(self, selector):
        return SimpleNamespace(inner_text=lambda: "")

    def wait_for_timeout(self, ms):
        pass

    def close(self):
        pass


def _snap(text=""):
    return SimpleNamespace(fields=[], captcha=False, captcha_box="", errors=[], frames=[], url=_Page.url, text=text, buttons=[])


def test_marker_is_written_before_the_click(home, monkeypatch):
    path = home / "jobs.db"
    db = _db(path, "Acme Robotics")
    row = _row(db, "Acme Robotics")
    monkeypatch.setattr(forms, "snapshot", lambda page, root: _snap())
    seen_at_click = []

    def click(page, btn):  # what another process would find if this one died right now
        other = DB(path)
        seen_at_click.append([a["job_id"] for a in other.latest_attempts(runner.SUBMITTING)])
        other.close()
    monkeypatch.setattr(runner, "press_through", click)
    adapter = SimpleNamespace(root=None, is_success=lambda snap: True, email_code_needed=lambda page, snap: False)
    ctx = SimpleNamespace(db_path=path, row=row, headed=False, submit_clicked=False)

    out = runner._submit(_Page(), adapter, {"id": "s"}, ctx, QA, [], lambda tag: None)
    assert out.status == "submitted" and seen_at_click == [[row["id"]]]

    seen_at_click.clear()
    ctx = SimpleNamespace(db_path=home, row=row, headed=False, submit_clicked=False)  # a folder: sqlite can't open it
    with pytest.raises(Failed, match="没有提交"):
        runner._submit(_Page(), adapter, {"id": "s"}, ctx, QA, [], lambda tag: None)
    assert seen_at_click == [] and not ctx.submit_clicked


class _Adapter:
    """One page with a submit button and nothing to fill. After the click the site shows "Something went wrong,
    refresh the page", which recover() would reload."""
    name, root = "greenhouse", None

    def __init__(self):
        self.clicked = False

    def open(self, page, row, ctx, snapshot):
        pass

    def recover(self, page, snap):
        return self.clicked

    def relevant(self, f):
        return True

    def already_applied(self, snap):
        return None

    def is_closed(self, snap):
        return False

    def handle_auth(self, page, snap, ctx):
        return False

    def submit_button(self, snap):
        return {"id": "submit", "text": "Submit application"}

    def next_button(self, snap):
        return None

    def prepare(self, page, ctx):
        return False

    def resume_read(self, page, first=0):
        pass

    def save(self, page, ctx):
        pass

    def check(self, page, snap, ctx):
        return []

    def check_before_submit(self, page, ctx):
        return []

    def page_says_empty(self, page):
        return []

    def is_success(self, snap):
        return False

    def another_page(self, page):
        return False

    def finish_by_mail(self, page, snap, ctx, since):
        return False

    def waits_for_yes(self, page):
        return None

    def turned_away(self):
        return ""

    def email_code_needed(self, page, snap):
        return False

    def kept_back(self, snap, sent):
        return False


@pytest.mark.parametrize("error", [PlaywrightError("Target page, context or browser has been closed"),
                                   Throttled("所有 API key 都被限流，稍后再试")])
def test_error_after_the_click_is_unconfirmed_never_retried_or_refilled(home, monkeypatch, error):
    path = home / "jobs.db"
    db = _db(path, "Acme Robotics")
    row = _row(db, "Acme Robotics")
    adapter = _Adapter()
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": adapter)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_final_audit", lambda page, adapter, ctx, *a: runner._filled(page, adapter, ctx))
    monkeypatch.setattr(forms, "snapshot", lambda page, root: _snap())
    clicks = []

    def click(page, btn):
        clicks.append(btn["id"])
        adapter.clicked = True
        raise error
    monkeypatch.setattr(runner, "press_through", click)
    ctx = runner.ApplyContext(llm=None, profile={}, mode="submit", mailbox=None, credentials=None, shots_dir=home,
                              db_path=path)

    out = runner.apply_job(SimpleNamespace(new_page=_Page), row, ctx)
    assert clicks == ["submit"]  # not reloaded and submitted a second time
    assert out.status == "unconfirmed" and out.reason.startswith("点了提交但")  # not "retry", not "failed"
    assert [a["job_id"] for a in db.latest_attempts(runner.SUBMITTING)] == [row["id"]]
    runner._record(db, row, out, "submit")
    assert _row(db, "Acme Robotics")["stage"] == "manual" and db.latest_attempts(runner.SUBMITTING) == []


def test_failing_on_the_page_after_a_submit_is_unconfirmed(home, monkeypatch):
    """An employer (Avature) has a survey behind its "Submit". When that can't be filled, the application may be in already."""
    path = home / "jobs.db"
    row, adapter = _row(_db(path, "Acme Robotics"), "Acme Robotics"), _Adapter()
    adapter.another_page = lambda page: True
    adapter.submit_button = lambda snap: None if adapter.clicked else {"id": "submit", "text": "Submit"}
    adapter.recover = lambda page, snap: False
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": adapter)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_final_audit", lambda page, adapter, ctx, *a: runner._filled(page, adapter, ctx))
    monkeypatch.setattr(forms, "snapshot", lambda page, root: _snap())
    monkeypatch.setattr(runner, "_until_form", lambda *a: None)
    monkeypatch.setattr(runner, "press_through", lambda page, btn: setattr(adapter, "clicked", True))
    ctx = runner.ApplyContext(llm=None, profile={}, mode="submit", mailbox=None, credentials=None, shots_dir=home, db_path=path)

    out = runner.apply_job(SimpleNamespace(new_page=_Page), row, ctx)
    assert out.status == "unconfirmed" and "查邮箱" in out.reason


@pytest.mark.parametrize("after, error, says", [
    ([], runner.Unconfirmed, "30 秒内没看到成功提示"),
    (["Please accept the acknowledgement"], runner.Unconfirmed, "提交前就有的红字还在：Please accept"),  # Paylocity: under a ticked box
    (["Please accept the acknowledgement", "Zip Code is not valid"], Failed, "提交后页面报错：Zip Code is not valid$")])
def test_red_text_from_before_the_click_is_no_refusal(home, monkeypatch, after, error, says):
    path = home / "jobs.db"
    db = _db(path, "Acme Robotics")
    adapter, clock, shots = _Adapter(), [1000.0], []
    old = SimpleNamespace(**{**vars(_snap()), "errors": ["Please accept the acknowledgement"]})
    monkeypatch.setattr(forms, "snapshot", lambda page, root: SimpleNamespace(**{**vars(_snap()), "errors": after}) if adapter.clicked else old)
    monkeypatch.setattr(runner, "press_through", lambda page, btn: setattr(adapter, "clicked", True))
    monkeypatch.setattr(runner.time, "time", lambda: clock.append(clock[-1] + 1) or clock[-1])
    ctx = SimpleNamespace(db_path=path, row=_row(db, "Acme Robotics"), headed=False, submit_clicked=False)
    with pytest.raises(error, match=says):
        runner._submit(_Page(), adapter, {"id": "s"}, ctx, QA, [], shots.append)
    assert shots == ["before-submit", "after-submit"] and ctx.submit_clicked  # the page as it stood is kept


@pytest.mark.parametrize("sent, click_fails, error, says", [
    ([], False, Failed, "什么也没发出去，申请没有交上（网页自己报错：TypeError: x is null"), ([], True, Failed, "申请没有交上"),
    (["POST https://jobs.example/applyJob.dwr"], False, runner.Unconfirmed, "30 秒内没看到成功提示"),
    (["POST https://jobs.example/applyJob.dwr"], True, PlaywrightError, "Timeout 10000ms")])  # apply_job makes "unconfirmed" of it
def test_an_application_that_never_left_is_not_unconfirmed(home, monkeypatch, sent, click_fails, error, says):
    """SuccessFactors: Apply only ever turned, nothing went out, and five employers were thought to have an application."""
    path = home / "jobs.db"
    adapter, clock, asked = _Adapter(), [1000.0], []
    net = SimpleNamespace(sent=["POST https://jobs.example/before-the-click"], broke=["Error: old"])
    adapter.kept_back = lambda snap, what: asked.append((snap, what)) or not what
    monkeypatch.setattr(forms, "traffic", lambda page: net)
    monkeypatch.setattr(forms, "snapshot", lambda page, root: _snap())

    def click(page, btn):
        net.sent += sent
        net.broke.append("TypeError: x is null")
        if click_fails:
            raise PlaywrightError("Locator.click: Timeout 10000ms exceeded")
    monkeypatch.setattr(runner, "press_through", click)
    monkeypatch.setattr(runner.time, "time", lambda: clock.append(clock[-1] + 1) or clock[-1])
    ctx = SimpleNamespace(db_path=path, row=_row(_db(path, "Acme Robotics"), "Acme Robotics"), headed=False, submit_clicked=False)
    with pytest.raises(error, match=re.escape(says)):
        runner._submit(_Page(), adapter, {"id": "s"}, ctx, QA, [], lambda tag: None)
    assert asked[0][1] == asked[-1][1] == sent and asked[0][0] is not None  # only what came after the click counts
    kept = "".join(p.read_text(encoding="utf-8") for p in (home / "debug").glob(f"unsure-{ctx.row['id']}-*.txt"))
    assert "x is null" in kept and "old" not in kept and "before-the-click" not in kept and all(s in kept for s in sent)


def test_one_that_leaves_at_the_last_moment_may_have_been_sent(home, monkeypatch):
    path, page, adapter, clock = home / "jobs.db", _Page(), _Adapter(), [1000.0]
    net = SimpleNamespace(sent=[], broke=[])
    page.route = lambda url, handler: net.sent.append("POST https://jobs.example/applyJob.dwr")
    adapter.kept_back = lambda snap, what: not what
    monkeypatch.setattr(forms, "traffic", lambda page: net)
    monkeypatch.setattr(forms, "snapshot", lambda page, root: _snap())
    monkeypatch.setattr(runner, "press_through", lambda page, btn: None)
    monkeypatch.setattr(runner.time, "time", lambda: clock.append(clock[-1] + 1) or clock[-1])
    ctx = SimpleNamespace(db_path=path, row=_row(_db(path, "Acme Robotics"), "Acme Robotics"), headed=False, submit_clicked=False)
    with pytest.raises(runner.Unconfirmed):
        runner._submit(page, adapter, {"id": "s"}, ctx, QA, [], lambda tag: None)


def test_the_key_to_the_login_is_not_written_down(home):
    snap = _snap()
    snap.url = "https://career5.successfactors.eu/portalcareer;jsessionid=KEY1?_s.crb=KEY2&who=alex@example.com#KEY3"
    runner._keep_unsure(SimpleNamespace(row={"id": "7"}), [], [], snap)
    kept = "".join(p.read_text(encoding="utf-8") for p in (home / "debug").glob("unsure-7-*.txt"))
    assert "career5.successfactors.eu/portalcareer" in kept and "KEY" not in kept and "alex" not in kept


@pytest.mark.parametrize("found, status, clicked", [([], "submitted", True), (["公司名写错了"], "blocked", False), (ValueError("no JSON"), "failed", False)])
def test_reviewer_decides_before_the_click(home, monkeypatch, found, status, clicked):
    path = home / "jobs.db"
    db = _db(path, "Acme Robotics")
    row = _row(db, "Acme Robotics")
    adapter, clicks, sheets = _Adapter(), [], []
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": adapter)
    monkeypatch.setattr(runner, "resolve_file", lambda *a: None)
    monkeypatch.setattr(runner, "_final_audit", lambda page, adapter, ctx, *a: runner._filled(page, adapter, ctx))
    monkeypatch.setattr(runner, "_sheet", lambda *a: {"fields": []})
    monkeypatch.setattr(forms, "snapshot", lambda page, root: _snap())
    monkeypatch.setattr(runner, "_submit", lambda *a: clicks.append(1) or runner.Outcome("submitted", "", a[4]))

    def reviewer(job, sheet):
        sheets.append((job["id"], sheet))
        if isinstance(found, Exception):
            raise found
        return found
    ctx = runner.ApplyContext(llm=None, profile={}, mode="submit", mailbox=None, credentials=None, shots_dir=home,
                              db_path=path, reviewer=reviewer)
    out = runner.apply_job(SimpleNamespace(new_page=_Page), row, ctx)
    assert out.status == status and bool(clicks) == clicked and sheets == [(row["id"], {"fields": []})]
    if not isinstance(found, Exception):
        assert [a["value"] for a in out.answers if a["label"] == runner.REVIEW_LABEL] == ["；".join(found) or "通过"]
