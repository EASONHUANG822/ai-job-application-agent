"""QC: a small Dayforce of our own (posting -> details -> questions -> Submit -> success), run by the real apply_job from the posting to the end.
LWCC was on its last page, "I agree to the Candidate Acknowledgement" ticked, when the site went back to the posting. Fictional applicant; nothing goes online."""
import json
import time
from types import SimpleNamespace

import pytest
from jobagent import config
from jobagent.apply import adapters, forms, runner
from playwright.sync_api import Page, sync_playwright
from test_he_submits import site  # noqa: F401
from test_reuse import LLM, _own_cache  # noqa: F401

JOB = "https://jobs.dayforcehcm.com/en-US/acme/CANDIDATEPORTAL/jobs/595"
ACK = "I agree to the Candidate Acknowledgement"
WAIT = Page.wait_for_timeout  # the real one: _own_cache shortens every wait
ROW = {"id": "day1", "company": "Acme", "title": "Insurance Intern", "url": JOB, "ats": "dayforce", "resume": "SDE", "screen_json": "{}"}
SITE = """<!doctype html><title>Careers</title><body><main></main><script>
const how = %s, job = '/en-US/acme/CANDIDATEPORTAL/jobs/595', main = document.querySelector('main');
const box = (id, t) => `<div><label for=${id}>${t}</label><input id=${id} aria-required=true required></div>`;
const bar = (last) => `<button type=button onclick="go(job)">Cancel</button><button type=button onclick="step(${last})">Previous</button>`;
function draw() {
  const at = location.pathname, n = new URLSearchParams(location.search).get('step');
  if (at.endsWith('/success')) main.innerHTML = '<h1>Thank you for your application!</h1><button>Search Jobs</button>';
  else if (at === job) main.innerHTML = `<h1>Insurance Intern (Summer 2027)</h1><button onclick="step(1)">Apply</button><button>Share</button>
    <p>Thank you for your interest in Acme. We invite you to apply, and a member of our team will review your application.</p>`;
  else if (n === '1') main.innerHTML = '<h2>Candidate Info</h2><form onsubmit="return false">' + box('fn', 'First Name') + box('ln', 'Last Name') + '</form><button onclick="go(job)">Cancel</button><button id=n1 onclick="next(1)">Next</button>';
  else if (n === '2') main.innerHTML = '<h2>Questionnaire 1 of 1</h2><form onsubmit="return false">' + box('ci', 'City') + '</form>' + bar(1) + '<button id=n2 onclick="next(2)">Next</button>';
  else main.innerHTML = '<h2>Submit</h2><form onsubmit="return false"><label><input type=checkbox id=ack required onchange="ticked()">I agree to the Candidate Acknowledgement</label></form>' + bar(2) + '<button id=send onclick="send()">Submit</button>';
}
function go(to) { history.pushState(null, '', to); draw(); }
function step(n) { go(job + '/apply/manualApplication?step=' + n); }
function next(n) {
  if (how === 'next' && n === 2) return go(job);
  if (how === 'flash' && n === 2) { go(job); return setTimeout(() => step(3), 1500); }
  step(n + 1);
}
function ticked() { if (how === 'ack') setTimeout(() => go(job), 30); }
function send() { fetch('/sent', {method: 'POST', body: '1'}); if (how === 'after') return go(job); setTimeout(() => go(job + '/apply/success?withAcc=false'), 50); }
draw();
</script></body>"""


@pytest.fixture(scope="module")
def browser_():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        yield b
        b.close()


@pytest.fixture
def fast(monkeypatch):
    """The half minute after Submit passes twenty times as fast."""
    began = time.time()
    monkeypatch.setattr(runner, "time", SimpleNamespace(time=lambda: began + 20 * (time.time() - began), monotonic=time.monotonic, sleep=time.sleep))


@pytest.fixture
def run(browser_, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "adapter_for", lambda ats, url="": adapters.Dayforce())
    monkeypatch.setattr(runner, "resolve_file", lambda *a: config.ROOT / "materials/Resume_Alex_Rivera_SDE.docx")
    ctx = runner.ApplyContext(llm=LLM(**{"City": "Springfield", ACK: True, "Submit — " + ACK: True}), profile=config.profile(), mode="submit", mailbox=None, credentials=None,
                              shots_dir=tmp_path, db_path=tmp_path / "jobs.db")

    def go(how, **row):
        sent, context = [], browser_.new_context()

        def serve(route):
            if route.request.url.endswith("/sent"):
                sent.append(1)
            route.fulfill(content_type="text/html; charset=utf-8", body=SITE % json.dumps(how))
        context.route("**/*", serve)
        try:
            out = runner.apply_job(context, ROW | row, ctx)
        finally:
            context.close()
        return out, len(sent)
    return go


def test_the_whole_way(run):
    out, sent = run("ok")
    assert (out.status, sent) == ("submitted", 1), out.reason


@pytest.mark.parametrize("how", ["next", "ack"])
def test_led_back_before_submit_is_said_to_be_not_sent(run, how):
    out, sent = run(how)
    assert (out.status, sent) == ("failed", 0), out.reason
    assert "没有交上去" in out.reason and "手动投" not in out.reason


def test_led_back_after_submit_stays_unconfirmed(run, fast):
    out, sent = run("after")
    assert (out.status, sent) == ("unconfirmed", 1), out.reason


def test_the_next_job_of_the_same_worker_starts_clean(run):
    assert run("ack")[0].status == "failed"
    out, sent = run("ok", id="day2")
    assert (out.status, sent) == ("submitted", 1), out.reason


@pytest.mark.parametrize("qa, begun", [([], False), ([{"label": "terms", "basis": "account"}], False), ([{"label": "First Name", "basis": "fact"}], True)])
def test_the_way_in_past_an_account_is_no_way_back(browser_, qa, begun):
    """The terms of a Dayforce account are ticked before the form is ever seen, and the way back from there may cross the posting."""
    page = browser_.new_page()
    page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=SITE % '"ok"'))
    page.goto(JOB)
    ctx = SimpleNamespace(turned="", submit_clicked=False, credentials=("alex.rivera@example.com", "x"), mode="submit", headed=False, profile={}, accounts_in_dry_run=False,
                          row=ROW, qa=qa, guest_tried=False)
    try:
        if begun:
            with pytest.raises(adapters.Failed, match="没有交上去"):
                adapters.Dayforce().handle_auth(page, forms.snapshot(page, None), ctx)
        else:
            assert adapters.Dayforce().handle_auth(page, forms.snapshot(page, None), ctx) is False
    finally:
        page.close()


HIS = """<body><form><label>First name <input value=Alex></label><label>Last name <input value=Rivera></label><button type=button id=no onclick="away('')">Cancel</button>
<button type=button id=go onclick="fetch('/apply', {method: 'POST', body: '1'}).then(() => away('%s'))">Submit</button></form><script>
function away(end) { history.pushState(null, '', '/en-US/acme/CANDIDATEPORTAL/jobs/595' + end); document.body.innerHTML = end ? '<h1>Thank you for your application!</h1>'
  : '<h1>Insurance Intern</h1><button>Apply</button><p>Thank you for your interest in Acme. A member of our team will review your application.</p>'; }</script></body>"""


@pytest.mark.parametrize("button, end, status", [("#go", "/apply/success", "submitted"), ("#go", "", "unconfirmed"), ("#no", "", "blocked")])
def test_in_his_window(site, request, button, end, status):  # noqa: F811
    """He presses Submit himself: the posting behind it is neither "sent" nor "not sent". Behind Cancel it was taken for a receipt, too."""
    if status == "unconfirmed":
        request.getfixturevalue("fast")
    site.page.unroute("**/*")
    site.page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=HIS % end))
    site.page.goto(JOB + "/apply/manualApplication?step=3")
    forms.traffic(site.page)
    site.do, a = [lambda page: page.locator(button).click()], adapters.Dayforce()
    try:
        got = runner._submit(site.page, a, a.submit_button(forms.snapshot(site.page, None)), site.ctx, site.qa, [], lambda tag: None).status
    except adapters.Unconfirmed:
        got = "unconfirmed"
    except adapters.Blocked as e:
        got = "blocked" if "没有提交" in str(e) else str(e)
    assert got == status


def test_the_posting_shown_for_a_moment_between_two_steps(run, monkeypatch):
    monkeypatch.setattr(Page, "wait_for_timeout", lambda self, ms: WAIT(self, ms if ms == 3000 else min(ms, 50)))
    out, sent = run("flash")
    assert (out.status, sent) == ("submitted", 1), out.reason
