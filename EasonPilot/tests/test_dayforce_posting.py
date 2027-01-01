"""Dayforce went back to the posting from its last page, before Submit was pressed. Its text thanks everybody who reads it, and that was taken
for "your application is in": the job counted as unconfirmed, and with three of those every lane stops."""
from types import SimpleNamespace

import pytest
from jobagent.apply import adapters, forms, runner
from playwright.sync_api import sync_playwright

JOB = "https://jobs.dayforcehcm.com/en-US/acme/CANDIDATEPORTAL/jobs/595"
POSTING = """<h1>Insurance Intern (Summer 2027)</h1><button>Apply</button><button>Share</button>
  <p>Thank you for your interest in Acme. We invite you to apply, and a member of our team will review your application.</p>"""
THANKS = "<h1>Thank you for your application!</h1><button>Search Jobs</button>"
QUESTIONS = "<p>Questionnaire 3 of 3</p><label for=a>Are you related to an employee?</label><input id=a><button>Cancel</button><button>Previous</button><button>Next</button>"


@pytest.fixture
def show():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND"])
        page = browser.new_page()
        now = {"body": ""}
        page.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=f"<title>t</title><body>{now['body']}</body>"))

        def go(url, body):
            now["body"] = body
            page.goto(url)
            return page
        yield go
        browser.close()


def snap(page):
    return forms.snapshot(page, None)


def test_the_posting_is_no_receipt(show):
    a = adapters.Dayforce()
    for url in (JOB, JOB + "/", JOB + "?source=x", "https://jobs.dayforcehcm.com/acme/candidateportal/jobs/595"):
        assert not a.is_success(snap(show(url, POSTING))) and not runner._thanks(a, snap(show(url, POSTING)))
        assert not a.is_success(snap(show(url, THANKS)))  # whatever it says: nothing was ever taken there


def test_the_page_after_submit_still_is(show):
    a = adapters.Dayforce()
    for end in ("/apply/success?canUpdateProfile=no&withAcc=false", "/apply/manualApplication?step=2"):
        assert a.is_success(snap(show(JOB + end, THANKS)))


@pytest.mark.parametrize("turned, clicked, url, body, back", [
    ("sig", False, JOB, POSTING, True),
    ("", False, JOB, POSTING, False),  # the way in: nothing was filled yet
    ("sig", True, JOB, POSTING, False),  # after Submit nobody may say that it isn't in
    ("sig", False, JOB + "/apply/manualApplication?step=1", QUESTIONS, False),
])
def test_led_back_to_the_posting_means_not_sent(show, turned, clicked, url, body, back):
    page = show(url, body)
    wait = page.wait_for_timeout
    page.wait_for_timeout = lambda ms: wait(min(ms, 50))
    ctx = SimpleNamespace(turned=turned, submit_clicked=clicked, credentials=("alex.rivera@example.com", "x"), mode="dry_run", headed=False, profile={},
                          accounts_in_dry_run=False, row={"id": "j1", "company": "Acme", "url": JOB}, qa=[], guest_tried=False)
    if back:
        with pytest.raises(adapters.Failed, match="没有交上去"):
            adapters.Dayforce().handle_auth(page, snap(page), ctx)
    else:
        adapters.Dayforce().handle_auth(page, snap(page), ctx)
