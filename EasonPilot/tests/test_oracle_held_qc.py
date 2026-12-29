import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

import test_oracle_held

from jobagent.apply import ats_oracle, forms, runner
from jobagent.apply.adapters import Blocked, Unconfirmed
from jobagent.apply.ats_oracle import Oracle
from test_oracle_held import (CHECKED, CODE, HELD, JOB, PROFILE, REDRAWN, TODAY, browser, confirm, context, held, job, opened, page,  # noqa: F401
                              press, sent_before, submit_page)

HEADING = "<h1>You already applied for this job.</h1>"


def later(first, ms, then):
    """What a click does: `first` at once, `then` after some time (both as page content)."""
    return f"document.body.innerHTML = {json.dumps(first)}; setTimeout(() => {{ document.body.innerHTML = {json.dumps(then)} }}, {ms})".replace('"', "&quot;")


def test_a_second_visit_after_a_yes_that_came_to_nothing(page, job, tmp_path, monkeypatch):
    old = TODAY - timedelta(days=4)
    held(page, old)
    sent_before(job, old)
    db, row = job
    db.add_attempt(row["id"], "submit", runner.SUBMITTING, "", CHECKED, [], JOB)  # the yes of today, interrupted
    db.add_attempt(row["id"], "submit", "unconfirmed", "", CHECKED, [], JOB)
    db.commit()
    assert confirm(page, context(job, tmp_path, monkeypatch)[0])[0].status == "submitted"


def test_the_application_named_has_to_be_the_checked_one(page, job, tmp_path, monkeypatch):
    """Two of ours: the one of the page's day never passed the check, the later one did."""
    old = TODAY - timedelta(days=4)
    held(page, old, after="window.pressed = 1")
    sent_before(job, old, CHECKED[:1])
    db, row = job
    db.add_attempt(row["id"], "submit", runner.SUBMITTING, "", CHECKED, [], JOB)
    db.commit()
    with pytest.raises(Blocked, match="总核对"):
        confirm(page, context(job, tmp_path, monkeypatch)[0])
    assert page.evaluate("window.pressed") is None


@pytest.mark.parametrize("then", ["<p>Something went wrong. Try again later.</p>", "<p>Do you want to try again?</p><button>REMOVE</button><button>CONFIRM</button>"])
def test_the_question_gone_for_a_moment_is_no_success(page, job, tmp_path, monkeypatch, then):
    held(page, after=later(HEADING + "<div class=spinner></div>", 3000, HEADING + then))
    sent_before(job, TODAY)
    monkeypatch.setattr(runner, "LATE_SECONDS", 1)
    try:
        out = confirm(page, context(job, tmp_path, monkeypatch)[0])[0].status
    except Exception as e:
        out = type(e).__name__
    assert out in ("Unconfirmed", "Failed")


@pytest.mark.parametrize("address", ["/apply/section/1", "/apply/email"])
def test_a_question_drawn_late(page, monkeypatch, address):
    monkeypatch.setattr(test_oracle_held, "APPLY", test_oracle_held.APPLY.replace("/apply/section/1", address))
    q = HELD.format(day="12/25/2026", after="")
    page.add_init_script(f"window.q = {json.dumps(q)}; const t = setInterval(() => {{ if (document.body && /already applied/.test(document.body.innerText)) {{ clearInterval(t); setTimeout(() => {{ document.body.innerHTML = window.q }}, 2500) }} }}, 50)")
    a = opened(page, HEADING)
    assert a.waits_for_yes(page)[1] == "12/25/2026"


def test_a_question_worded_otherwise_goes_to_the_person(page):
    with pytest.raises(Blocked):
        opened(page, HEADING + "<p>You previously applied for job requisition Intern on December 25, 2026. Do you want to confirm your job application?</p><button>REMOVE</button><button>CONFIRM</button>")


def test_a_long_list_of_places(page):
    t = "Summer 2027 Internship, " + "; ".join(f"Some City {n}, NY, United States" for n in range(8))
    a = opened(page, HEADING + f"<p>You previously applied for job requisition {t} on 12/25/2026. Do you want to confirm your job application?</p><button>REMOVE</button><button>CONFIRM</button>")
    assert a.waits_for_yes(page)


@pytest.mark.parametrize("after", ["location.href = '/thanks-not-yet'", "setTimeout(() => location.reload(), 900)"])
def test_a_page_that_loads_anew_with_the_code(page, job, tmp_path, monkeypatch, after):
    submit_page(page, after)
    try:
        out = press(page, context(job, tmp_path, monkeypatch)[0]).status
    except Exception as e:
        out = f"{type(e).__name__}: {e}"
    print("OUT", out)
    assert "没有交上" not in out


def test_a_wrong_code_and_a_refusal(page, job, tmp_path, monkeypatch):
    submit_page(page, "window.no = 1")  # the boxes stay
    with pytest.raises(Blocked, match="没有交上"):
        press(page, context(job, tmp_path, monkeypatch)[0])


def test_ids_stay_when_the_address_is_looked_at_again(page):
    page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=REDRAWN))
    page.goto(JOB)
    ctx = SimpleNamespace(profile=PROFILE, qa=[], row={"url": JOB})
    a = Oracle()
    a._fill_address(page, ctx)
    one = [(f["id"], f["label"], f["value"]) for f in forms.snapshot(page, None).fields]
    assert not a._fill_address(page, ctx)  # nothing to do the second time
    two = [(f["id"], f["label"], f["value"]) for f in forms.snapshot(page, None).fields]
    assert one == two and len({i for i, *_ in two}) == len(two)


def test_the_page_dies_with_the_code_typed(page, job, tmp_path, monkeypatch):
    submit_page(page, "")
    count, typed = ats_oracle.click_through, []

    def dies(p, *a):
        count(p, *a)
        typed.append(1)
        p.close()
    monkeypatch.setattr(ats_oracle, "click_through", dies)
    with pytest.raises(Unconfirmed, match="不确定"):
        press(page, context(job, tmp_path, monkeypatch)[0])
    assert typed


def test_a_thank_you_over_the_code_boxes_is_no_success(page):
    page.set_content("<p>Thank you for your application.</p>" + CODE)
    assert not Oracle().is_success(forms.snapshot(page, None))
