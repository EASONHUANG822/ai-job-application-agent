"""Trial runs and submissions are two programs going at the same time. Where it matters the other one is a real process."""
import contextlib
import os
import subprocess
import sys
from collections import Counter
from contextlib import closing, nullcontext
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from jobagent import config, shared, site_pace
from jobagent.apply import runner
from jobagent.db import DB
from jobagent.models import Posting
from jobagent.rules import job_id

SRC = str(Path(__file__).resolve().parent.parent / "src")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "APPLICATIONS_CSV", tmp_path / "applications.csv")
    monkeypatch.setattr(runner, "BrowserSession", lambda *a, **k: nullcontext(object()))
    monkeypatch.setattr(runner, "read_credentials", lambda path: None)
    monkeypatch.setattr(runner.Mailbox, "from_env", staticmethod(lambda email: None))
    return tmp_path


class Other:
    """Another program: runs `code` with the same data folder, then waits there until it is told to end."""

    def __init__(self, folder, code):
        setup = f"""
import sys
from pathlib import Path
from jobagent import config, shared, site_pace
from jobagent.apply import runner
config.DATA_DIR = Path({str(folder)!r})
site_pace._folder = lambda: Path({str(folder)!r}) / "site_visits"
{code}
print("ready", flush=True)
sys.stdin.read()
"""
        self.p = subprocess.Popen([sys.executable, "-c", setup], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": SRC})
        assert self.p.stdout.readline() == "ready\n"

    def end(self):
        self.p.stdin.close()
        self.p.wait(10)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait(10)


def _jobs(home, *names, system="job-boards.greenhouse.io"):
    ids = []
    with closing(DB(home / "jobs.db")) as db:
        for name in names:
            url = f"https://{system}/{name.lower().replace(' ', '')}/jobs/1{len(ids)}"
            db.upsert(Posting("Simplify", name, "Data Intern", url, ["Ann Arbor, MI"], "Data", int(datetime.now().timestamp())))
            ids.append(job_id(url))
            db.update(ids[-1], stage="eligible", ats="greenhouse")
        db.commit()
    return ids


def _go(home, ids, mode="dry_run", workers=1, **kw):
    with closing(DB(home / "jobs.db")) as db:
        return runner.run_apply(db, mode, ids=ids, target=len(ids), workers=workers, headless=True, llm=SimpleNamespace(usage=Counter()), **kw)


def _fake(monkeypatch, status="dry_run", also=lambda row: None):
    done = []

    def apply_job(session, row, ctx):
        also(row)
        done.append(row["company"])
        return runner.Outcome(status, "ok", [{"label": "x", "value": "y"}])
    monkeypatch.setattr(runner, "apply_job", apply_job)
    return done


def test_a_trial_run_does_not_hold_up_a_submission_nor_the_other_way_round(home, monkeypatch):
    done = _fake(monkeypatch, "submitted")
    (a, b) = _jobs(home, "Alpha", "Beta")
    with Other(home, "x = runner._apply_lock('trial'); x.__enter__()"):
        with pytest.raises(runner.AlreadyRunning, match="试填"):
            _go(home, [a])
        assert _go(home, [a], "submit") and done == ["Alpha"]
    done = _fake(monkeypatch)
    with Other(home, "x = runner._apply_lock('submit'); x.__enter__()"):
        assert _go(home, [b]) and done == ["Beta"]
        with contextlib.ExitStack() as held, pytest.raises(runner.AlreadyRunning, match="投递"):  # four at a time, six windows for him, two with nobody at the window, no thirteenth
            for _ in range(11):
                held.enter_context(runner._apply_lock("submit"))
            _go(home, [b], "submit")


def test_each_lane_has_its_own_browser_folders(home):
    with runner._browser_folder("trial") as one, runner._browser_folder("trial") as two, runner._browser_folder("submit") as three:
        assert len({one, two, three}) == 3
    with Other(home, "x = runner._browser_folder('submit'); x.__enter__()"), runner._browser_folder("submit") as mine:
        assert mine.name == "browser-profile-1"


def test_of_many_programs_only_one_gets_a_job(home):
    code = """
import json, time
row = lambda i: {"id": f"j{i}", "company": f"Co {i}", "url": ""}
kept = [h for i in range(60) if (h := runner.claim(row(i))) and (print(i, flush=True) or True)]
"""
    env = {**os.environ, "PYTHONPATH": SRC}
    setup = f"from pathlib import Path\nfrom jobagent import config\nfrom jobagent.apply import runner\nconfig.DATA_DIR = Path({str(home)!r})\n{code}\nprint('all', flush=True)\nimport sys; sys.stdin.read()"
    ps = [subprocess.Popen([sys.executable, "-c", setup], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env) for _ in range(4)]
    got = [list(iter(p.stdout.readline, "all\n")) for p in ps]  # nobody lets go before everyone has tried
    [p.stdin.close() for p in ps], [p.wait(10) for p in ps]
    assert sorted(int(x) for g in got for x in g) == list(range(60))


def test_what_the_other_program_works_on_waits_and_the_rest_goes_first(home, monkeypatch):
    done = _fake(monkeypatch)
    ids = _jobs(home, "Alpha", "Beta", "Gamma")
    with Other(home, f"held = runner.claim({{'id': 'other', 'company': 'ALPHA', 'url': ''}})") as other:
        done = _fake(monkeypatch, also=lambda row: other.end() if row["company"] == "Gamma" else None)
        out = _go(home, ids)
    assert done == ["Beta", "Gamma", "Alpha"] and [o.status for _, o in out] == ["dry_run"] * 3  # another posting at Alpha was being submitted


def test_a_crashed_program_keeps_nothing(home):
    row = {"id": "j", "company": "Alpha", "url": ""}
    with Other(home, "held = runner.claim({'id': 'j', 'company': 'Alpha', 'url': ''})") as other:
        assert runner.claim(row) is None
        other.p.kill(), other.p.wait(10)
        assert runner.claim(row)


def test_one_workday_site_under_two_company_names(home):
    a = runner.claim({"id": "1", "company": "Arch", "url": "https://archgroup.wd1.myworkdayjobs.com/Careers/job/1"})
    assert a and runner.claim({"id": "2", "company": "Arch Capital", "url": "https://archgroup.wd1.myworkdayjobs.com/en-US/Other/job/2"}) is None
    a.release()
    assert runner._workday_site("https://wd5.myworkdaysite.com/recruiting/rli/Careers/job/3") == "rli" and not runner._workday_site("https://x.example/recruiting/a/b")


def test_a_submission_going_on_elsewhere_is_not_taken_for_a_crashed_one(home, monkeypatch):
    """A trial run that starts while the other program has just clicked submit must leave that job alone."""
    _fake(monkeypatch)
    live, mine = _jobs(home, "Alpha", "Beta")
    with closing(DB(home / "jobs.db")) as db:
        db.add_attempt(live, "submit", runner.SUBMITTING, "", [], [], "")
        db.commit()
        with Other(home, f"held = runner.claim({{'id': {live!r}, 'company': 'Alpha', 'url': ''}})"):
            assert [r["company"] for r, _ in _go(home, [mine])] == ["Beta"]
            assert db.latest_attempts(runner.SUBMITTING) and db.get(live)["stage"] == "eligible"
        out = runner.recover_interrupted(db)  # that program is gone, and left no result: now it counts
        assert [(r["company"], o.status) for r, o in out] == [("Alpha", "unconfirmed")] and not db.latest_attempts(runner.SUBMITTING)


def test_a_job_that_was_submitted_meanwhile_is_not_tried(home, monkeypatch):
    done = _fake(monkeypatch)
    ids = _jobs(home, "Alpha", "Beta")
    assert [r["company"] for r, _ in _go(home, ids, still=lambda row: row["company"] != "Alpha")] == ["Beta"] and done == ["Beta"]


def test_each_result_is_heard_as_soon_as_it_is_there(home, monkeypatch):
    heard, before = [], []
    _fake(monkeypatch, also=lambda row: before.append(list(heard)))
    import time
    slow = runner.apply_job
    monkeypatch.setattr(runner, "apply_job", lambda s, row, ctx: (time.sleep(0.3), slow(s, row, ctx))[1])
    _go(home, _jobs(home, "Alpha", "Beta", "Gamma"), on_result=lambda row, out: heard.append(row["company"]))
    assert heard == ["Alpha", "Beta", "Gamma"] and before[2][:1] == ["Alpha"]


def test_a_retried_job_stays_claimed(home, monkeypatch):
    outcomes, claimed = ["retry", "dry_run"], []

    def apply_job(session, row, ctx):
        claimed.append(shared.hold("job-" + row["id"]) is None)
        return runner.Outcome(outcomes.pop(0), "")
    monkeypatch.setattr(runner, "apply_job", apply_job)
    (a,) = _jobs(home, "Alpha")
    assert [o.status for _, o in _go(home, [a])] == ["dry_run"] and claimed == [True, True]
    assert shared.hold("job-" + a)  # and is given back afterwards


class _Page:
    def __init__(self):
        self.waits, self.then = 0, None

    def wait_for_timeout(self, ms):
        self.waits += 1
        if self.then:
            self.then()


def test_greenhouse_submissions_take_turns_so_that_codes_cannot_be_mixed_up(home):
    """From the click until the result: a code sent right after a click is then that application's. Ashby doesn't wait."""
    from jobagent.apply.adapters import ADAPTERS
    page, ctx = _Page(), SimpleNamespace(db_path=home / "jobs.db", row={"id": "b"})
    _jobs(home, "Alpha")
    green, ashby = ADAPTERS["greenhouse"], ADAPTERS["ashby"]
    with Other(home, "held = shared.hold('greenhouse-submit')") as other:
        with runner._code_turn(page, ashby, ctx):
            assert page.waits == 0
        page.then = lambda: other.end() if other.p.poll() is None else None
        with runner._code_turn(page, green, ctx):
            assert page.waits >= 1 and shared.hold("greenhouse-submit") is None
    assert shared.hold("greenhouse-submit")


def test_an_ashby_submission_at_the_same_time_does_not_make_the_code_doubtful(home):
    from datetime import timezone
    from jobagent.apply.adapters import ADAPTERS
    a, b = _jobs(home, "Alpha", "Beta")
    ctx, now = SimpleNamespace(db_path=home / "jobs.db", row={"id": a}), datetime.now(timezone.utc)
    with closing(DB(home / "jobs.db")) as db:
        db.add_attempt(b, "submit", runner.SUBMITTING, "", [], [], "https://jobs.ashbyhq.com/beta/1/application"), db.commit()
        assert ADAPTERS["greenhouse"]._alone(ctx, now)
        db.add_attempt(b, "submit", runner.SUBMITTING, "", [], [], "https://careers.beta.example/apply?gh_jid=1"), db.commit()
        assert not ADAPTERS["greenhouse"]._alone(ctx, now)


def test_a_window_with_nobody_at_it_counts_as_no_window(home, monkeypatch):
    seen = []
    monkeypatch.setattr(runner, "apply_job", lambda s, row, ctx: (seen.append((ctx.headed, ctx.unwatched)), runner.Outcome("blocked", ""))[1])
    ids = _jobs(home, "Alpha", "Beta")
    with closing(DB(home / "jobs.db")) as db:
        for jid, attended in zip(ids, (True, False)):
            runner.run_apply(db, "submit", ids=[jid], workers=1, headless=False, llm=SimpleNamespace(usage=Counter()), attended=attended)
    assert seen == [(True, False), (False, True)]


def test_a_system_is_shared_by_all_programs(home, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(site_pace, "time", SimpleNamespace(time=lambda: now[0]))
    monkeypatch.setattr(site_pace, "LIMITS", {"myworkdayjobs.com": site_pace.Limit(1, 120, 7200), "": site_pace.Limit(2, 5, 3600)})
    wd = "https://{}.wd1.myworkdayjobs.com/x/job/1".format
    with Other(home, "site_pace.LIMITS = {'': site_pace.Limit(1, 0, 60)}\nheld = site_pace.enter('https://a.wd1.myworkdayjobs.com/x')\nsite_pace._limit = None") as other:
        now[0] = __import__("time").time() + 999
        assert site_pace.enter(wd("b")) is None  # somebody else is there, however long ago they came
        assert site_pace.enter("https://job-boards.greenhouse.io/x/1")
        other.end()
    visit = site_pace.enter(wd("b"))
    assert visit and site_pace.enter(wd("b")) is None
    visit.release()
    now[0] += 119
    assert site_pace.enter(wd("c")) is None  # too soon after the last one left
    now[0] += 2
    site_pace.enter(wd("c")).release()
    now[0] += 500
    site_pace.rest(wd("c"), "Security Check")
    assert site_pace.enter(wd("d")) is None and site_pace.resting(wd("d")) and not site_pace.resting("https://job-boards.greenhouse.io/x")
    now[0] += 7201
    assert site_pace.enter(wd("d")) and not site_pace.resting(wd("d"))


def test_two_side_by_side_are_spaced_by_their_starts(monkeypatch, tmp_path):
    """60 s between two employers, counted from every start and every end, kept each of the two lanes waiting 95 s."""
    monkeypatch.setattr(site_pace, "_folder", lambda: tmp_path)
    monkeypatch.setattr(site_pace, "LIMITS", {"myworkdayjobs.com": site_pace.Limit(2, 60, 7200, 1800), "": site_pace.Limit(1, 60, 3600)})
    now, wd = [2_000_000.0], "https://{}.wd1.myworkdayjobs.com/x".format
    monkeypatch.setattr(site_pace.time, "time", lambda: now[0])
    first = site_pace.enter(wd("a"))
    now[0] += 59
    assert first and site_pace.enter(wd("b")) is None
    now[0] += 1
    second = site_pace.enter(wd("b"))
    now[0] += 90
    assert second and site_pace.enter(wd("c")) is None    # two are there already
    first.release()
    third = site_pace.enter(wd("c"))                      # the second one's start is long enough ago
    assert third and not second.release() and site_pace.enter(wd("d")) is None
    third.release(), site_pace.rest_after_check(wd("c"), "check")
    now[0] += 1800
    after = site_pace.enter(wd("d"))
    now[0] += 90
    after.release()
    assert site_pace.enter(wd("e")) is None               # the day after a check: a pause after the end too
    now[0] += 60 + site_pace.CALM
    assert site_pace.enter(wd("e"))
    alone = site_pace.enter("https://a.oraclecloud.com/x")
    now[0] += 90
    alone.release()
    assert site_pace.enter("https://b.oraclecloud.com/x") is None  # one at a time: the end counts, as before


def test_claude_is_asked_by_twelve_at_most_in_all_programs(home):
    from jobagent import claude_code
    with Other(home, f"held = [shared.hold(f'claude-{{i}}') for i in range({claude_code.TOGETHER - 1})]"):
        with claude_code._place():
            assert shared.hold(f"claude-{claude_code.TOGETHER - 1}") is None
        assert shared.hold(f"claude-{claude_code.TOGETHER - 1}")


def test_a_lone_check_rests_briefly_and_the_next_one_long(monkeypatch, tmp_path):
    # 30 minutes for a check that comes alone, two hours when one comes within an hour of going back
    monkeypatch.setattr(site_pace, "_folder", lambda: tmp_path)
    monkeypatch.setattr(site_pace, "LIMITS", {"myworkdayjobs.com": site_pace.Limit(1, 0, 7200, 1800), "": site_pace.Limit(2, 5, 3600)})
    now, url = [1_000_000.0], "https://a.wd1.myworkdayjobs.com/x"
    monkeypatch.setattr(site_pace.time, "time", lambda: now[0])
    def left(u=url):
        with site_pace._notes(site_pace.system(u)) as n:
            return n["rest_until"] - now[0]
    site_pace.rest_after_check(url, "check")
    assert left() == 1800 and site_pace.enter(url) is None
    now[0] += 1800 + 3000
    site_pace.rest_after_check(url, "check")
    assert left() == 7200
    now[0] += 7200 + 3700
    site_pace.rest_after_check(url, "check")
    assert left() == 1800
    site_pace.rest(url, "maintenance", 9000)
    site_pace.rest_after_check(url, "check")
    assert left() == 9000  # never shortens a rest
    site_pace.rest_after_check("https://x.example.com/1", "check")
    assert left("https://x.example.com/1") == 3600  # no short rest set for that system
